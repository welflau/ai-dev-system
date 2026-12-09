import { API } from '../app.js';
import { closeModal, openModal, showToast } from './agents.js';
import { api, requestRaw } from './api.js';
import { createListControls, createRenderActions, uiNode } from './dom/list-controls.js';
import { escHtml, escapeHtml } from './dom/text.js';
import { switchTab } from './navigation.js';
import { previewHref } from './preview-url.js';
import { deployEnv, launchUEEditor, stopEnv } from './project-settings.js';
import { refreshBoard } from './projects.js';
import { loadRequirements } from './requirements.js';
import { _htmlEsc } from './roadmap.js';
import { adsShell } from './shell.js';
import { projectFeed } from './sse.js';
import { projectState, ticketState } from './state.js';
import { patchActionState, toggleTicketFullscreen } from './ticket-artifacts.js';
import { openTicketDrawer } from './ticket-drawer.js';
import { formatTime } from './workspace-files.js';

// ==================== CI/CD Pipeline ====================

const CI_STAGE_META = {
    develop_build: { name: 'Develop 构建测试', icon: '🔨', desc: '构建 develop 分支，测试通过后合入 master' },
    master_build:  { name: 'Master 构建测试',  icon: '🧪', desc: '构建 master 分支，集成测试通过后触发部署' },
    deploy:        { name: '部署上线',         icon: '🚀', desc: 'master 构建通过后自动部署到生产环境' },
};

/** v0.19.x Phase B：「交付 & 环境」统一加载
 *
 * 拉三份数据：
 *   1. /ci/pipeline-definition —— strategy + stages + environments + build_types
 *   2. /ci/status              —— 每个构建类型的最新状态（用于给 pipeline stage 染色）
 *   3. /ci/builds              —— 构建历史表
 *   4. /ci/environments        —— 环境实时状态（strategy 驱动版本）
 *
 * 策略定义决定 pipeline 的 stage 数量 & 环境数量，Web / UE 项目会自动变形。
 */
async function loadDeliveryPage() {
    if (!projectState.currentProjectId) return;
    try {
        const [defRes, statusRes, buildsRes, envsRes] = await Promise.all([
            requestRaw(`${API}/projects/${projectState.currentProjectId}/ci/pipeline-definition`),
            requestRaw(`${API}/projects/${projectState.currentProjectId}/ci/status`),
            requestRaw(`${API}/projects/${projectState.currentProjectId}/ci/builds?limit=30`),
            requestRaw(`${API}/projects/${projectState.currentProjectId}/ci/environments`),
        ]);
        const def = defRes.ok ? await defRes.json() : {strategy: '?', stages: [], environments: [], build_types: []};
        const status = statusRes.ok ? await statusRes.json() : {stages: {}};
        const buildsData = buildsRes.ok ? await buildsRes.json() : {builds: []};
        const envsData = envsRes.ok ? await envsRes.json() : {environments: []};

        renderDeliveryStrategyHeader(def);
        renderDeliveryPipeline(def, status);
        const environments = envsData.environments || [];
        renderDeliveryEnvironments(def.environments?.length
            ? environments.filter(env => def.environments.some(spec => spec.name === (env.name || env.env_type)))
            : environments);
        renderCICDBuildHistory(buildsData.builds || []);
    } catch (e) {
        console.error('loadDeliveryPage error:', e);
        const pf = document.getElementById('cicdPipelineFlow');
        if (pf) pf.innerHTML = '<div class="empty-state"><p>加载交付数据失败</p></div>';
    }
}

/** 向后兼容：loadCICD 别名（其他地方还可能调） */
const loadCICD = loadDeliveryPage;

/** 向后兼容：loadEnvironments 别名 */
const loadEnvironments = loadDeliveryPage;

/** 渲染顶部 strategy 徽章 + build_types 触发按钮 */
function renderDeliveryStrategyHeader(def) {
    const controls = createRenderActions();
    const badge = document.getElementById('deliveryStrategyBadge');
    const desc = document.getElementById('deliveryStrategyDesc');
    const triggers = document.getElementById('deliveryBuildTriggers');
    if (!badge || !triggers) return;

    const strategy = def.strategy || '?';
    badge.textContent = `策略: ${strategy}`;
    badge.title = `匹配规则: ${JSON.stringify(def.required_traits || {})} · priority=${def.priority || 0}`;

    const desc_parts = [];
    if (def.stages?.length) desc_parts.push(`${def.stages.length} 个 Pipeline 阶段`);
    if (def.environments?.length) desc_parts.push(`${def.environments.length} 个环境`);
    if (def.build_types?.length) desc_parts.push(`${def.build_types.length} 种手动构建`);
    if (desc) desc.textContent = desc_parts.join(' · ') || '';

    // build_types 按钮（按 strategy 定义动态生成）
    if (def.build_types?.length) {
        controls.mount(triggers, def.build_types.map(bt => {
            const cls = bt.id === 'deploy' ? 'btn-accent' : 'btn-secondary';
            return `<button class="btn btn-sm ${cls}"
                            ${controls.click(() => triggerCIBuild(bt.id))}
                            title="${escapeHtml(bt.description || '')}">${escapeHtml(bt.icon || '▶')} ${escapeHtml(bt.display_name || bt.id)}</button>`;
        }).join(''));
    } else {
        triggers.innerHTML = '<span style="font-size:11px; color:var(--text-muted);">本策略无手动构建入口</span>';
    }
}

/** 按 strategy 定义渲染 pipeline 进度条 */
function renderDeliveryPipeline(def, status) {
    const container = document.getElementById('cicdPipelineFlow');
    if (!container) return;

    const stages = def.stages || [];
    if (!stages.length) {
        container.innerHTML = '<div class="empty-state"><p>本策略未声明 pipeline 阶段</p></div>';
        return;
    }

    // status.stages 是按 build_type 存的，用一个 stage → status 对应表：
    // 约定 pipeline stage.id 跟 build_type 相关的取 status.stages[build_type]
    // stage.id → build_type 映射：Web 固定名 + UE/其他 strategy 的 stage id 直接等于 build_type
    const buildTypeByStageId = {
        // Web strategy
        syntax_check: 'develop_build',
        smoke_test: 'develop_build',
        merge_to_main: 'develop_build',
        deploy_test: 'deploy',
        deploy_prod: 'master_build',
        // UE strategy（stage.id == build_type，直接 passthrough）
        ubt_compile: 'ubt_compile',
        playtest: 'playtest',
        package_client: 'package_client',
        package_server: 'package_server',
    };

    const statusLabels = {pending: '排队中', running: '构建中', success: '成功', failed: '失败', cancelled: '已取消'};

    let html = '<div class="cicd-stages-row">';
    stages.forEach((stage, idx) => {
        const bt = buildTypeByStageId[stage.id];
        const latest = bt ? (status.stages?.[bt]?.latest) : null;
        let statusClass = 'pending';
        let statusText = '待运行';
        let commit = '-';
        let timeText = '-';
        let durText = '-';
        if (latest) {
            statusClass = latest.status;
            statusText = statusLabels[latest.status] || latest.status;
            commit = latest.commit_hash ? latest.commit_hash.substring(0, 8) : '-';
            if (latest.created_at) {
                try { timeText = new Date(latest.created_at).toLocaleString('zh-CN', {month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit'}); } catch {}
            }
            if (latest.started_at && latest.completed_at) {
                try {
                    const dur = Math.round((new Date(latest.completed_at) - new Date(latest.started_at)) / 1000);
                    durText = dur >= 60 ? `${Math.floor(dur/60)}m ${dur%60}s` : `${dur}s`;
                } catch {}
            }
        }

        html += `
        <div class="cicd-stage cicd-stage-${statusClass}" title="${escapeHtml(stage.description || '')}">
            <div class="cicd-stage-header">
                <span class="cicd-stage-icon">${escapeHtml(stage.icon || '●')}</span>
                <span class="cicd-stage-name">${escapeHtml(stage.name)}</span>
            </div>
            <div class="cicd-stage-status">
                <span class="cicd-status-dot cicd-dot-${statusClass}"></span>
                <span class="cicd-status-text">${statusText}</span>
            </div>
            <div class="cicd-stage-details">
                <div class="cicd-detail-row"><span class="cicd-detail-label">Commit</span><span class="cicd-detail-value">${commit}</span></div>
                <div class="cicd-detail-row"><span class="cicd-detail-label">时间</span><span class="cicd-detail-value">${timeText}</span></div>
                <div class="cicd-detail-row"><span class="cicd-detail-label">耗时</span><span class="cicd-detail-value">${durText}</span></div>
            </div>
            ${latest && latest.error_message ? `<div class="cicd-stage-error">${_htmlEsc(latest.error_message)}</div>` : ''}
            <div class="cicd-stage-desc">${escapeHtml(stage.description || '')}</div>
        </div>
        ${idx < stages.length - 1 ? '<div class="cicd-connector"><span>→</span></div>' : ''}`;
    });
    html += '</div>';
    container.innerHTML = html;
}

/** 按 strategy 返回的 environments 渲染环境卡片 */
function renderDeliveryEnvironments(envs) {
    const controls = createRenderActions();
    const container = document.getElementById('envCards');
    if (!container) return;

    if (!envs.length) {
        container.innerHTML = '<div class="env-card">本策略未声明环境</div>';
        return;
    }

    controls.mount(container, envs.map(env => {
        const running = env.status === 'running';
        const icon = env.icon || '🌍';
        const label = env.display_name || env.name || env.env_type || '-';
        const desc = env.description || '';
        const canDeploy = env.can_deploy !== false;
        const canStop = env.can_stop !== false;
        const envName = env.name || env.env_type;
        const url = previewHref(env.url);

        // 分支显示 + 一致性告警（继承自 loadEnvironments 的逻辑）
        const shown = env.branch || '';
        const actual = env.current_branch || '';
        const stillMismatch = shown && actual && shown !== actual;
        const note = env.branch_sync_note || '';
        let title = '';
        if (stillMismatch) {
            title = `目录当前: ${actual}\n应为: ${shown}\n${note || '自动对齐失败，请手动处理'}`;
        } else if (note) {
            title = note;
        }
        const branchIcon = stillMismatch ? '⚠️ ' : (shown ? '🌿 ' : '');
        const branchDisplay = shown || actual || (env.branch_binding || '-');

        return `
        <div class="env-card ${running ? 'env-running' : ''}">
            <div class="env-card-header">
                <span class="env-icon">${escapeHtml(icon)}</span>
                <span class="env-label">${escapeHtml(label)}</span>
                <span class="env-status-dot" style="background:${running ? 'var(--success)' : 'var(--text-muted)'}"></span>
                <span class="env-status-text">${running ? '运行中' : '未启动'}</span>
            </div>
            <div class="env-card-body">
                <div class="env-info-row">
                    <span class="env-info-label">分支</span>
                    <span class="env-info-value" title="${escapeHtml(title)}">${branchIcon}${escapeHtml(branchDisplay)}</span>
                </div>
                ${env.deploy_path ? `<div class="env-info-row"><span class="env-info-label">路径</span><span class="env-info-value env-path-value" title="${escapeHtml(env.deploy_path)}">📁 ${escapeHtml(env.deploy_path)}</span></div>` : ''}
                ${env.port ? `<div class="env-info-row"><span class="env-info-label">端口</span><span class="env-info-value">${env.port}</span></div>` : ''}
                ${env.last_commit ? `<div class="env-info-row"><span class="env-info-label">Commit</span><span class="env-info-value" style="font-family:monospace;">${escapeHtml(env.last_commit)}</span></div>` : ''}
                ${env.last_deployed_at ? `<div class="env-info-row"><span class="env-info-label">部署时间</span><span class="env-info-value">${formatTime(env.last_deployed_at)}</span></div>` : ''}
                ${running && url ? `<div class="env-info-row"><span class="env-info-label">预览</span><a class="env-preview-link" href="${escapeHtml(url)}" target="_blank" rel="noopener">${escapeHtml(url)}</a></div>` : ''}
            </div>
            <div class="env-card-actions">
                ${envName === 'editor_live'
                    ? (env.connected
                        ? `<span style="font-size:11px;color:var(--success);">● 已连接（UCP 9876）</span>`
                        : `<div style="display:flex;gap:6px;flex-wrap:wrap;">
                             <button class="btn btn-sm" ${controls.click(() => triggerCIBuild('ubt_compile'))} title="编译项目（UBT）">🔨 编译</button>
                             <button class="btn btn-sm btn-primary" ${controls.click(() => launchUEEditor())}
                               ${env.dll_exists ? '' : 'disabled title="请先编译项目"'}
                               style="${env.dll_exists ? '' : 'opacity:0.5;cursor:not-allowed;'}">▶ 启动 Editor</button>
                           </div>`)
                    : (running && canStop
                        ? `<button class="btn btn-sm btn-danger" ${controls.click(() => stopEnv(envName))}>停止</button>
                           ${url ? `<a class="btn btn-sm btn-primary" href="${escapeHtml(url)}" target="_blank" rel="noopener">打开预览</a>` : ''}`
                        : (canDeploy
                            ? `<button class="btn btn-sm btn-primary" ${controls.click(() => deployEnv(envName))}>部署</button>`
                            : '<span style="font-size:11px; color:var(--text-muted);">本环境不支持手动部署</span>'))
                }
            </div>
            <div class="env-desc">${escapeHtml(desc)}</div>
        </div>`;
    }).join(''));
}

function renderCICDPipeline(status) {
    const container = document.getElementById('cicdPipelineFlow');
    if (!container) return;

    const stages = status.stages || {};
    let html = '<div class="cicd-stages-row">';

    const stageOrder = ['develop_build', 'master_build', 'deploy'];
    stageOrder.forEach((type, idx) => {
        const meta = CI_STAGE_META[type];
        const stage = stages[type] || {};
        const latest = stage.latest;

        let stageStatus = 'pending';
        let statusText = '未构建';
        let statusClass = 'pending';
        let commitText = '-';
        let timeText = '-';
        let durationText = '-';

        if (latest) {
            stageStatus = latest.status;
            const statusLabels = { pending: '排队中', running: '构建中', success: '成功', failed: '失败', cancelled: '已取消' };
            statusText = statusLabels[latest.status] || latest.status;
            statusClass = latest.status;
            commitText = latest.commit_hash ? latest.commit_hash.substring(0, 8) : '-';
            if (latest.created_at) {
                try { timeText = new Date(latest.created_at).toLocaleString('zh-CN', {month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit'}); } catch {}
            }
            if (latest.started_at && latest.completed_at) {
                try {
                    const dur = Math.round((new Date(latest.completed_at) - new Date(latest.started_at)) / 1000);
                    durationText = dur >= 60 ? `${Math.floor(dur/60)}m ${dur%60}s` : `${dur}s`;
                } catch {}
            }
        }

        html += `
        <div class="cicd-stage cicd-stage-${statusClass}">
            <div class="cicd-stage-header">
                <span class="cicd-stage-icon">${meta.icon}</span>
                <span class="cicd-stage-name">${meta.name}</span>
            </div>
            <div class="cicd-stage-status">
                <span class="cicd-status-dot cicd-dot-${statusClass}"></span>
                <span class="cicd-status-text">${statusText}</span>
            </div>
            <div class="cicd-stage-details">
                <div class="cicd-detail-row"><span class="cicd-detail-label">Commit</span><span class="cicd-detail-value">${commitText}</span></div>
                <div class="cicd-detail-row"><span class="cicd-detail-label">时间</span><span class="cicd-detail-value">${timeText}</span></div>
                <div class="cicd-detail-row"><span class="cicd-detail-label">耗时</span><span class="cicd-detail-value">${durationText}</span></div>
            </div>
            ${latest && latest.error_message ? `<div class="cicd-stage-error">${_htmlEsc(latest.error_message)}</div>` : ''}
            <div class="cicd-stage-desc">${meta.desc}</div>
        </div>
        ${idx < stageOrder.length - 1 ? '<div class="cicd-connector"><span>→</span></div>' : ''}`;
    });

    html += '</div>';
    container.innerHTML = html;
}

function renderCICDBuildHistory(builds) {
    const controls = createRenderActions();
    const container = document.getElementById('cicdBuildHistory');
    if (!container) return;

    if (!builds.length) {
        container.innerHTML = '<div class="empty-state" style="padding:24px;"><p>暂无构建记录</p><p style="font-size:12px;color:var(--text-muted);">点击上方按钮手动触发构建，或等待系统自动调度</p></div>';
        return;
    }

    const typeLabels = { develop_build: 'Develop', master_build: 'Master', deploy: '部署' };
    const statusIcons = { pending: '⏳', running: '🔄', success: '✅', failed: '❌', cancelled: '⚪' };

    let html = '<table class="cicd-table"><thead><tr>';
    html += '<th>状态</th><th>类型</th><th>分支</th><th>Commit</th><th>触发</th><th>时间</th><th>耗时</th><th>操作</th>';
    html += '</tr></thead><tbody>';

    builds.forEach(b => {
        const statusIcon = statusIcons[b.status] || '❓';
        const typeLabel = typeLabels[b.build_type] || b.build_type;
        const triggerLabel = b.trigger === 'auto' ? '自动' : '手动';
        let timeStr = '-';
        let durStr = '-';

        if (b.created_at) {
            try { timeStr = new Date(b.created_at).toLocaleString('zh-CN', {month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit',second:'2-digit'}); } catch {}
        }
        if (b.started_at && b.completed_at) {
            try {
                const dur = Math.round((new Date(b.completed_at) - new Date(b.started_at)) / 1000);
                durStr = dur >= 60 ? `${Math.floor(dur/60)}m ${dur%60}s` : `${dur}s`;
            } catch {}
        }

        const cancelBtn = (b.status === 'pending' || b.status === 'running')
            ? `<button class="btn btn-sm" ${controls.click(() => cancelCIBuild(b.id))}>取消</button>`
            : '';
        // v0.19.x：详情按钮
        const detailBtn = `<button class="btn btn-sm" ${controls.click(() => openCIBuildDetail(b.id, b.build_type, b.status))} title="查看完整输出">详情</button>`;

        html += `<tr class="cicd-row-${escapeHtml(b.status)}" style="cursor:pointer" ${controls.click(() => openCIBuildDetail(b.id, b.build_type, b.status))}>`;
        html += `<td>${statusIcon} ${escapeHtml(b.status)}</td>`;
        html += `<td><span class="cicd-type-badge cicd-type-${escapeHtml(b.build_type)}">${escapeHtml(typeLabel)}</span></td>`;
        html += `<td>${escapeHtml(b.branch || '-')}</td>`;
        html += `<td><code>${b.commit_hash ? escapeHtml(b.commit_hash.substring(0, 8)) : '-'}</code></td>`;
        html += `<td>${triggerLabel}</td>`;
        html += `<td>${timeStr}</td>`;
        html += `<td>${durStr}</td>`;
        html += `<td ${controls.click(event => event.stopPropagation())}>${cancelBtn} ${detailBtn}</td>`;
        html += '</tr>';
    });

    html += '</tbody></table>';
    controls.mount(container, html);
}

async function triggerCIBuild(buildType) {
    if (!projectState.currentProjectId) return;
    if (!confirm(`确定要手动触发 ${buildType} 吗？`)) return;

    try {
        const res = await requestRaw(`${API}/projects/${projectState.currentProjectId}/ci/builds/trigger`, {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({ build_type: buildType }),
        });
        if (res.ok) {
            showToast(`${buildType} 已触发`, 'success');
            setTimeout(() => loadDeliveryPage(), 1000);
        } else {
            const err = await res.json();
            showToast(`触发失败: ${err.detail || '未知错误'}`, 'error');
        }
    } catch (e) {
        showToast(`触发失败: ${e.message}`, 'error');
    }
}

/** v0.19.x 构建详情右侧抽屉 */
let activeBuildDetail = null;

function stopBuildDetailUpdates(view) {
    if (view.timer) clearTimeout(view.timer);
    if (view.source && view.listener) view.source.removeEventListener(view.topic, view.listener);
    view.timer = null;
    view.listener = null;
}

function closeCIBuildDetail() {
    const view = activeBuildDetail;
    if (!view) return;
    activeBuildDetail = null;
    stopBuildDetailUpdates(view);
    document.removeEventListener('click', view.outside);
    document.getElementById('ciBuildDetailDrawer')?.classList.remove('active');
}

async function openCIBuildDetail(buildId, buildType, buildStatus) {
    const controls = createRenderActions();
    if (!projectState.currentProjectId) return;
    closeCIBuildDetail();  // 先关掉旧的

    // 创建抽屉（首次）
    let drawer = document.getElementById('ciBuildDetailDrawer');
    if (!drawer) {
        drawer = document.createElement('div');
        drawer.id = 'ciBuildDetailDrawer';
        drawer.className = 'ci-build-detail-drawer';
        controls.mount(drawer, `
        <div class="ci-detail-header">
            <div>
                <div id="ciDetailTitle" style="font-weight:600; font-size:14px;"></div>
                <div id="ciDetailMeta" style="font-size:11px; color:var(--text-muted); margin-top:2px;"></div>
            </div>
            <button class="btn-icon" ${controls.click(() => closeCIBuildDetail())}>&times;</button>
        </div>
        <div id="ciDetailBody" class="ci-detail-body"></div>`);
        document.body.appendChild(drawer);
    }

    drawer.classList.add('active');

    const view = {projectId: projectState.currentProjectId, buildId};
    activeBuildDetail = view;
    const isCurrent = () => activeBuildDetail === view && projectState.currentProjectId === view.projectId;
    const buildUrl = '/projects/' + encodeURIComponent(view.projectId) + '/ci/builds/' + encodeURIComponent(buildId);
    view.outside = e => { if (!drawer.contains(e.target)) closeCIBuildDetail(); };
    // 等本次打开抽屉的点击冒泡结束，再接收外部点击。
    setTimeout(() => { if (isCurrent()) document.addEventListener('click', view.outside); }, 0);
    document.getElementById('ciBuildFullLogBtn')?.remove();

    const titleEl = document.getElementById('ciDetailTitle');
    const metaEl = document.getElementById('ciDetailMeta');
    const body = document.getElementById('ciDetailBody');

    titleEl.textContent = `📋 ${buildType}`;
    metaEl.textContent = buildId.slice(0, 20) + '…';
    body.textContent = '加载中…';

    const isRunning = status => status === 'pending' || status === 'running';

    const renderBuild = (d) => {
        const lines = [];
        // meta
        const dur = d.started_at && d.completed_at
            ? Math.round((new Date(d.completed_at)-new Date(d.started_at))/1000)+'s' : '-';
        metaEl.textContent = `${d.status} · ${d.build_type} · 耗时 ${dur} · ${d.trigger||''} · ${(d.created_at||'').replace('T',' ').slice(0,19)}`;

        // steps
        if (d.build_log) {
            try {
                const steps = JSON.parse(d.build_log);
                lines.push('─── Build Steps ───');
                steps.forEach(s => {
                    lines.push(`${s.passed !== false ? '✅' : '❌'} ${s.step}  ${s.msg||''}`);
                    if (s.errors) s.errors.slice(0,5).forEach(e => lines.push(`   │ ${(e.file||'?').split(/[\\/]/).pop()}:${e.line||'?'} ${e.code||''} ${(e.msg||'').slice(0,120)}`));
                });
            } catch {}
        }
        if (d.error_message) { lines.push(''); lines.push('─── Error ───'); lines.push(d.error_message); }
        if (d.raw_output_tail) { lines.push(''); lines.push('─── Stdout (最后 8KB，完整日志见下方链接) ───'); lines.push(d.raw_output_tail); }
        if (!lines.length) lines.push('(无输出记录)');
        body.textContent = lines.join('\n');
        body.scrollTop = body.scrollHeight;

        // 完整日志链接（若有 log_file_path 则显示）
        const logLinkId = 'ciBuildFullLogBtn';
        document.getElementById(logLinkId)?.remove();
        if (d.log_file_path || d.status === 'success' || d.status === 'failed') {
            const logBtn = document.createElement('a');
            logBtn.id = logLinkId;
            logBtn.href = API + buildUrl + '/log';
            logBtn.target = '_blank';
            logBtn.textContent = '📄 完整日志';
            logBtn.style.cssText = 'display:block;margin:6px 0 2px;font-size:12px;color:var(--primary-light);';
            body.parentElement?.appendChild(logBtn);
        }
    };

    async function refresh() {
        if (!isCurrent()) return;
        let status = buildStatus;
        try {
            const data = await api(buildUrl);
            if (!isCurrent()) return;
            renderBuild(data);
            status = data.status || buildStatus;
        } catch (e) {
            if (!isCurrent()) return;
            body.textContent = '加载失败: ' + e.message;
        }
        if (isRunning(status)) view.timer = setTimeout(refresh, 5000);
        else stopBuildDetailUpdates(view);
    }

    const topics = {ubt_compile:'ue_compile_log', playtest:'ue_playtest_log',
        package_client:'ue_package_log', package_server:'ue_package_log', take_screenshot:'ue_screenshot_log'};
    view.topic = topics[buildType];
    if (isRunning(buildStatus) && view.topic && projectFeed.source) {
        view.source = projectFeed.source;
        view.listener = e => {
            if (!isCurrent()) return;
            let data;
            try { data = JSON.parse(e.data); } catch { return; }
            if (data?.build_id !== buildId) return;
            const line = data.line || data.message;
            if (line) { body.append(document.createTextNode(line + '\n')); body.scrollTop = body.scrollHeight; }
        };
        view.source.addEventListener(view.topic, view.listener);
    }
    await refresh();
}

async function cancelCIBuild(buildId) {
    if (!projectState.currentProjectId) return;
    try {
        const res = await requestRaw(`${API}/projects/${projectState.currentProjectId}/ci/builds/${buildId}/cancel`, { method: 'POST' });
        if (res.ok) {
            showToast('构建已取消', 'info');
            loadDeliveryPage();
        } else {
            showToast('取消失败', 'error');
        }
    } catch (e) {
        showToast(`取消失败: ${e.message}`, 'error');
    }
}

// ==================== 直接创建独立工单 ====================

/** 显示直接创建工单弹窗 */
function showCreateDirectTicketModal() {
    const controls = createRenderActions();
    if (!projectState.currentProjectId) { showToast('请先进入一个项目', 'warning'); return; }
    document.getElementById('directTicketModal')?.remove();
    controls.append(document.body, `
        <div class="modal-overlay" id="directTicketModal" ${controls.click((event, node) => { if(event.target===node)closeDirectTicketModal(); })} style="z-index:2000;">
            <div class="modal" style="max-width:540px;width:95%;">
                <div class="modal-header">
                    <h3>✚ 直接创建工单</h3>
                    <button class="btn-icon" ${controls.click(() => closeDirectTicketModal())}>✕</button>
                </div>
                <div class="modal-body">
                    <div class="form-group">
                        <label class="form-label">标题 <span style="color:var(--danger)">*</span></label>
                        <input id="dtTitle" class="form-input" placeholder="简短描述要做什么" autofocus>
                    </div>
                    <div class="form-group">
                        <label class="form-label">描述</label>
                        <textarea id="dtDesc" class="form-input" rows="3" placeholder="详细说明（可选）"></textarea>
                    </div>
                    <div style="display:grid;grid-template-columns:1fr 1fr 1fr;gap:12px;">
                        <div class="form-group">
                            <label class="form-label">类型</label>
                            <select id="dtType" class="form-input">
                                <option value="feature">功能</option>
                                <option value="bugfix">修复</option>
                                <option value="refactor">重构</option>
                                <option value="test">测试</option>
                                <option value="doc">文档</option>
                            </select>
                        </div>
                        <div class="form-group">
                            <label class="form-label">模块</label>
                            <select id="dtModule" class="form-input">
                                <option value="other">其他</option>
                                <option value="frontend">前端</option>
                                <option value="backend">后端</option>
                                <option value="database">数据库</option>
                                <option value="api">API</option>
                                <option value="testing">测试</option>
                                <option value="deploy">部署</option>
                            </select>
                        </div>
                        <div class="form-group">
                            <label class="form-label">优先级</label>
                            <select id="dtPriority" class="form-input">
                                <option value="1">P1 紧急</option>
                                <option value="2">P2 高</option>
                                <option value="3" selected>P3 中</option>
                                <option value="4">P4 低</option>
                            </select>
                        </div>
                    </div>
                    <div class="form-group">
                        <label class="form-label">执行起点</label>
                        <div style="display:flex;flex-direction:column;gap:6px;margin-top:4px;">
                            <label style="display:flex;align-items:flex-start;gap:8px;cursor:pointer;">
                                <input type="radio" name="dtStartFrom" value="pending" checked style="margin-top:3px;">
                                <span><strong>完整流程</strong> <span style="color:var(--text-muted);font-size:12px;">规划 → 架构 → 开发 → 测试</span></span>
                            </label>
                            <label style="display:flex;align-items:flex-start;gap:8px;cursor:pointer;">
                                <input type="radio" name="dtStartFrom" value="architecture_done" style="margin-top:3px;">
                                <span><strong>跳过规划架构</strong> <span style="color:var(--text-muted);font-size:12px;">直接进入开发阶段</span></span>
                            </label>
                            <label style="display:flex;align-items:flex-start;gap:8px;cursor:pointer;">
                                <input type="radio" name="dtStartFrom" value="development_in_progress" style="margin-top:3px;">
                                <span><strong>立即开始开发</strong> <span style="color:var(--text-muted);font-size:12px;">跳过所有前置步骤</span></span>
                            </label>
                        </div>
                    </div>
                    <div class="form-group" style="margin-bottom:0;">
                        <label style="display:flex;align-items:center;gap:8px;cursor:pointer;">
                            <input type="checkbox" id="dtAutoStart" checked>
                            <span>创建后立即加入执行队列</span>
                        </label>
                    </div>
                    <div class="form-group" style="margin-bottom:0;">
                        <label style="display:flex;align-items:center;gap:8px;cursor:pointer;">
                            <input type="checkbox" id="dtUseAigc">
                            <span>AI 生图 <span style="color:var(--text-muted);font-size:12px;">资产库未命中时用 AI 生成（有成本）</span></span>
                        </label>
                    </div>
                </div>
                <div class="modal-footer" style="display:flex;gap:8px;justify-content:flex-end;">
                    <button class="btn" ${controls.click(() => closeDirectTicketModal())}>取消</button>
                    <button class="btn btn-primary" id="dtSubmitBtn" ${controls.click(() => submitDirectTicket())}>创建工单</button>
                </div>
            </div>
        </div>`);
    document.getElementById('dtTitle')?.focus();
}

function closeDirectTicketModal() {
    document.getElementById('directTicketModal')?.remove();
}

/** 提交直接创建工单 */
async function submitDirectTicket() {
    const title = (document.getElementById('dtTitle')?.value || '').trim();
    if (!title) { showToast('请填写工单标题', 'warning'); return; }

    const startFrom = document.querySelector('input[name="dtStartFrom"]:checked')?.value || 'pending';
    const body = {
        title,
        description: document.getElementById('dtDesc')?.value?.trim() || '',
        type:         document.getElementById('dtType')?.value || 'feature',
        module:       document.getElementById('dtModule')?.value || 'other',
        priority:     parseInt(document.getElementById('dtPriority')?.value || '3'),
        start_from:   startFrom,
        auto_start:   document.getElementById('dtAutoStart')?.checked ?? true,
        use_aigc:     document.getElementById('dtUseAigc')?.checked ?? false,
        estimated_hours: 4.0,
    };

    const btn = document.getElementById('dtSubmitBtn');
    if (btn) { btn.disabled = true; btn.textContent = '创建中…'; }

    try {
        const data = await api(`/projects/${projectState.currentProjectId}/tickets/create-direct`, {
            method: 'POST', body,
        });
        closeDirectTicketModal();
        showToast(`工单「${title}」已创建`, 'success');
        refreshBoard();
        loadRequirements();
        // 自动打开工单抽屉
        if (data.ticket_id) setTimeout(() => openTicketDrawer(data.ticket_id), 300);
    } catch (e) {
        showToast('创建失败: ' + e.message, 'error');
        if (btn) { btn.disabled = false; btn.textContent = '创建工单'; }
    }
}

// ==================== BUG 管理 ====================

const BUG_STATUS_LABELS = { open:'待处理', in_dev:'修复中', in_test:'测试中', fixed:'已修复' };
const BUG_PRIORITY_LABELS = { critical:'🔴 紧急', high:'🟠 高', medium:'🟡 中', low:'🟢 低' };
const BUG_STATUS_COLORS  = { open:'var(--danger, var(--ads-c-ea4a5a))', in_dev:'var(--warning)', in_test:'var(--primary)', fixed:'var(--success)' };

/** 加载 BUG 列表 */
async function loadBugs() {
    if (!projectState.currentProjectId) return;
    const filter = document.getElementById('bugStatusFilter')?.value || '';
    const url = `/projects/${projectState.currentProjectId}/bugs` + (filter ? `?status=${filter}` : '');
    try {
        const data = await api(url);
        renderBugList(data.bugs || []);
    } catch (e) {
        showToast('加载 BUG 列表失败: ' + e.message, 'error');
    }
}

/** 渲染 BUG 列表 */
const bugListControls = createListControls();

function bugButton(label, css) {
    const button = uiNode('button', css, label);
    button.type = 'button';
    return button;
}

function bugCard(b) {
    const card = bugListControls.bind(uiNode('div', 'bug-card'), () => openBugDetail(b.id, b.ticket_id || null));
    card.dataset.bugId = b.id;
    card.style.cursor = 'pointer';
    const header = uiNode('div', 'bug-card-header');
    const status = uiNode('span', 'bug-status-badge', BUG_STATUS_LABELS[b.status] || b.status);
    status.style.color = BUG_STATUS_COLORS[b.status] || 'var(--text-muted)';
    status.style.background = 'color-mix(in srgb, currentColor 12%, transparent)';
    status.style.border = '1px solid color-mix(in srgb, currentColor 25%, transparent)';
    header.append(status, uiNode('span', 'bug-priority', BUG_PRIORITY_LABELS[b.priority] || b.priority),
        uiNode('span', 'bug-id', '#' + b.id.slice(-6)));
    const description = b.description || '';
    const meta = uiNode('div', 'bug-card-meta');
    if (b.created_at) meta.append(uiNode('span', 'bug-meta-item', '🕐 ' + b.created_at.slice(0, 10)));
    if (b.fixed_at) meta.append(uiNode('span', 'bug-meta-item', '✅ 修复于 ' + b.fixed_at.slice(0, 10)));
    if (b.version_id) meta.append(uiNode('span', 'bug-meta-item', '📦 已并入版本'));
    const controls = uiNode('div', 'bug-card-actions');
    const add = (label, css, run) => {
        const node = bugListControls.bind(bugButton(label, css), run);
        controls.append(node);
        return node;
    };
    if (b.status === 'open') add('🔧 开始修复', 'btn btn-sm btn-primary', () => startBugFix(b.id));
    if (b.ticket_id) add('🎫 查看工单', 'btn btn-sm btn-ticket-link', () => openTicketDrawer(b.ticket_id)).title = '查看关联工单';
    add('🗑 删除', 'btn btn-sm', () => deleteBug(b.id));
    card.append(header, uiNode('div', 'bug-card-title', b.title),
        uiNode('div', 'bug-card-desc', description.length > 120 ? description.slice(0, 120) + '...' : description),
        meta, controls);
    return card;
}

function renderBugList(bugs) {
    const list = document.getElementById('bugList');
    if (!list) return;
    if (bugs.length) {
        bugListControls.replace(list, bugs.map(bugCard));
    } else {
        const empty = uiNode('div', 'empty-state');
        empty.append(uiNode('div', 'emoji', '🐛'), uiNode('p', '', '暂无 BUG，项目很健康！'));
        bugListControls.replace(list, [empty]);
    }
}

/** 点击文件标签：壳层在主舞台开 diff Tab；否则保留弹窗 */
async function showFileDiff(ticketId, filePath, fileName) {
    const controls = createRenderActions();
    if (!projectState.currentProjectId) return;
    if (typeof ticketState.ticketFullscreen !== 'undefined' && ticketState.ticketFullscreen) {
        toggleTicketFullscreen();
    }
    const path = (filePath || '').replace(/\\/g, '/');
    if (typeof adsShell !== 'undefined' && adsShell.isProjectShell()) {
        adsShell.openMain({ type: 'diff', path, ticketId, title: fileName });
        return;
    }

    document.getElementById('fileDiffModal')?.remove();

    let branch = null;
    try {
        const t = await api(`/projects/${projectState.currentProjectId}/tickets/${ticketId}`);
        branch = t.branch_name || null;
    } catch {}

    let content = '', diff = '', error = '';
    try {
        const url = `/projects/${projectState.currentProjectId}/git/file-diff?path=${encodeURIComponent(path)}${branch ? `&branch=${encodeURIComponent(branch)}` : ''}`;
        const data = await api(url);
        content = data.content || '';
        diff    = data.diff    || '';
    } catch (e) {
        error = e.message || '文件不存在';
    }

    const body = diff
        ? `<pre class="file-diff-pre"><code class="diff-code">${_colorDiff(escHtml(diff.slice(0, 20000)))}</code></pre>`
        : content
        ? `<pre class="file-diff-pre"><code>${escHtml(content.slice(0, 20000))}</code></pre>`
        : `<div style="color:var(--text-muted);padding:16px;">${error || '文件内容为空'}</div>`;

    controls.append(document.body, `
        <div class="modal-overlay" id="fileDiffModal" ${controls.click((event, node) => { if(event.target===node)document.getElementById('fileDiffModal').remove(); })} style="z-index:2100;">
            <div class="modal" style="max-width:860px;width:95%;max-height:85vh;display:flex;flex-direction:column;">
                <div class="modal-header" style="flex-shrink:0;">
                    <h3 style="font-family:monospace;font-size:13px;">📄 ${escHtml(path)}</h3>
                    <div style="display:flex;gap:8px;align-items:center;">
                        ${diff ? '<span style="font-size:11px;color:var(--text-muted);">对比 main 分支 diff</span>' : ''}
                        <button class="btn-icon" ${controls.click(() => document.getElementById('fileDiffModal').remove())}>✕</button>
                    </div>
                </div>
                <div style="flex:1;overflow:auto;background:var(--surface-code, var(--ads-c-1e1e2e));border-radius:0 0 8px 8px;">
                    ${body}
                </div>
            </div>
        </div>`);
}

/** diff 着色：+ 行绿，- 行红，@@ 行蓝 */
function _colorDiff(html) {
    return html.split('\n').map(line => {
        if (line.startsWith('+') && !line.startsWith('+++'))
            return `<span style="color:var(--ads-c-a8ff78);background:rgba(40,167,69,0.15);display:block;">${line}</span>`;
        if (line.startsWith('-') && !line.startsWith('---'))
            return `<span style="color:var(--ads-c-ff7b7b);background:rgba(220,53,69,0.12);display:block;">${line}</span>`;
        if (line.startsWith('@@'))
            return `<span style="color:var(--ads-c-79c0ff);display:block;">${line}</span>`;
        return `<span style="display:block;">${line}</span>`;
    }).join('');
}

/** 点击 BUG 卡片打开详情：有关联工单则打开工单抽屉，否则弹出 BUG 详情模态框 */
async function openBugDetail(bugId, ticketId) {
    if (ticketId) {
        openTicketDrawer(ticketId);
        return;
    }
    try {
        const data = await api(`/projects/${projectState.currentProjectId}/bugs/${bugId}`);
        const b = data.bug || data;
        const statusLabel = BUG_STATUS_LABELS[b.status] || b.status;
        const priorityLabel = BUG_PRIORITY_LABELS[b.priority] || b.priority;
        document.getElementById('bugDetailModal')?.remove();
        const overlay = uiNode('div', 'modal-overlay');
        overlay.id = 'bugDetailModal';
        overlay.style.zIndex = '2000';
        const dismiss = () => overlay.remove();
        overlay.addEventListener('click', event => { if (event.target === overlay) dismiss(); });
        const modal = uiNode('div', 'modal');
        modal.style.cssText = 'max-width:540px;width:90%';
        const button = (label, css, run) => {
            const node = bugButton(label, css);
            node.addEventListener('click', run);
            return node;
        };
        const header = uiNode('div', 'modal-header');
        header.append(uiNode('h3', '', '🐛 BUG 详情'), button('✕', 'btn-icon', dismiss));
        const body = uiNode('div', 'modal-body');
        body.style.cssText = 'max-height:60vh;overflow-y:auto';
        const badges = uiNode('div', 'bug-card-header');
        badges.append(uiNode('span', 'tag', statusLabel), uiNode('span', 'tag', priorityLabel),
            uiNode('span', 'bug-id', '#' + b.id.slice(-6)));
        const description = uiNode('div', '', b.description || '无描述');
        description.style.whiteSpace = 'pre-wrap';
        body.append(badges, uiNode('div', 'bug-card-title', b.title), description);
        if (b.created_at) body.append(uiNode('div', 'bug-card-meta', '上报于 ' + b.created_at.slice(0, 10)));
        const footer = uiNode('div', 'modal-footer');
        if (b.status === 'open') footer.append(button('🔧 开始修复', 'btn btn-primary', () => { dismiss(); startBugFix(b.id); }));
        footer.append(button('关闭', 'btn', dismiss));
        modal.append(header, body, footer);
        overlay.append(modal);
        document.body.append(overlay);
        openModal(overlay.id);
    } catch (e) {
        showToast('加载 BUG 详情失败: ' + e.message, 'error');
    }
}

/** 显示上报 BUG 模态框 */
async function showCreateBugModal() {
    try {
        const data = await api(`/projects/${projectState.currentProjectId}/requirements`);
        const sel = document.getElementById('bugRequirementId');
        if (sel) {
            sel.replaceChildren(new Option('不关联', ''), ...(data.requirements || []).map(r => new Option(r.title, r.id)));
        }
    } catch (_) {}
    document.getElementById('bugTitle').value = '';
    document.getElementById('bugDescription').value = '';
    document.getElementById('bugPriority').value = 'high';
    openModal('createBugModal');
}

/** 提交 BUG */
async function submitBug() {
    const title = document.getElementById('bugTitle').value.trim();
    const description = document.getElementById('bugDescription').value.trim();
    const priority = document.getElementById('bugPriority').value;
    const requirementId = document.getElementById('bugRequirementId').value || null;
    if (!title) { showToast('请填写 BUG 标题', 'warning'); return; }
    if (!description) { showToast('请填写复现步骤/现象描述', 'warning'); return; }
    try {
        await api(`/projects/${projectState.currentProjectId}/bugs`, {
            method: 'POST',
            body: { title, description, priority, requirement_id: requirementId },
        });
        closeModal('createBugModal');
        showToast(`BUG「${title}」已上报`, 'success');
        loadBugs();
    } catch (e) {
        showToast('上报失败: ' + e.message, 'error');
    }
}

/** 触发 BUG 修复工作流 */
async function startBugFix(bugId) {
    if (!projectState.currentProjectId) return;
    try {
        await api(`/projects/${projectState.currentProjectId}/bugs/${bugId}/start-fix`, { method: 'POST' });
        showToast('修复工作流已启动，DevAgent 开始处理...', 'success');
        loadBugs();
    } catch (e) {
        showToast('启动失败: ' + e.message, 'error');
    }
}

/** 删除 BUG */
async function deleteBug(bugId) {
    if (!confirm('确认删除该 BUG？')) return;
    try {
        await api(`/projects/${projectState.currentProjectId}/bugs/${bugId}`, { method: 'DELETE' });
        showToast('BUG 已删除', 'success');
        loadBugs();
    } catch (e) {
        showToast('删除失败: ' + e.message, 'error');
    }
}

/** 聊天中确认上报 BUG */
async function doConfirmBug(cardId) {
    const card = document.getElementById(cardId);
    if (!card || !projectState.currentProjectId) return;
    const title = card.dataset.title || '';
    const description = card.dataset.description || '';
    const priority = card.dataset.priority || 'high';
    const requirementId = card.dataset.requirementId || null;
    const images = card.dataset.images ? JSON.parse(card.dataset.images) : [];
    const btns = card.querySelector('.confirm-req-btns');
    if (btns) btns.innerHTML = '<span style="color:var(--text-muted);font-size:12px">⏳ 上报中...</span>';
    try {
        await api(`/projects/${projectState.currentProjectId}/chat/confirm-create-bug`, {
            method: 'POST',
            body: { title, description, priority, requirement_id: requirementId || null, images },
        });
        card.style.borderLeftColor = 'var(--success)';
        card.querySelector('.action-title').textContent = '✅ BUG 已上报';
        if (btns) {
            const link = bugButton('查看 BUG 列表 →', 'action-link');
            link.addEventListener('click', () => switchTab('bugs'));
            btns.replaceChildren(link);
        }
        showToast(`BUG「${title}」已上报`, 'success');
        // v0.19.1：状态持久化
        const msgId = card.dataset.messageId || '';
        if (msgId) patchActionState(msgId, 'executed', { title, at: new Date().toISOString() });
        setTimeout(() => { if (typeof loadBugs === 'function') loadBugs(); }, 500);
    } catch (e) {
        card.style.borderLeftColor = 'var(--danger, var(--ads-c-ea4a5a))';
        card.querySelector('.action-title').textContent = '⚠️ 上报失败';
        if (btns) btns.innerHTML = `<span style="color:var(--danger);font-size:12px">${escapeHtml(e.message)}</span>`;
    }
}

export {
    doConfirmBug,
    loadBugs,
    loadCICD,
    loadDeliveryPage,
    loadEnvironments,
    showCreateBugModal,
    showCreateDirectTicketModal,
    showFileDiff,
    submitBug,
};
