import { appendLogEntry, showToast } from '../agents.js';
import { appendChatBubble } from '../chat-compose.js';
import { _openLocalImageFile } from '../chat-thinking.js';
import { scrollChatToBottom } from '../commands.js';
import { loadDeliveryPage } from '../delivery.js';
import { createRenderActions } from '../dom/list-controls.js';
import { escapeHtml } from '../dom/text.js';
import { launchUEEditor } from '../project-settings.js';
import { registerGlobalEvent, registerProjectEvent } from '../sse.js';
import { projectState } from '../state.js';
import { _showUEScreenshotsInChat, onVideoGenerated } from '../ticket-artifacts.js';

export function initEventsEditorAssets() {
    registerProjectEvent('ue_instantiate_started', (e) => {
        const data = JSON.parse(e.data);
        showToast(`🎮 开始生成框架：${data.template} → ${data.project_name}`, 'info');
        appendLogEntry({
            agent_type: 'UE-FW',
            action: 'start',
            detail: JSON.stringify({
                message: `模板实例化启动：${data.template} → ${data.project_name}（${data.target_dir}）`,
            }),
            level: 'info',
            created_at: new Date().toISOString(),
        });
    });
    registerProjectEvent('ue_instantiate_log', (e) => {
        const data = JSON.parse(e.data);
        const line = (data.line || '').trim();
        if (!line) return;
        const lower = line.toLowerCase();
        let level = 'info';
        if (line.startsWith('[error]') || lower.includes('error')) level = 'error';
        else if (lower.includes('warn')) level = 'warn';
        appendLogEntry({
            agent_type: 'UE-FW',
            action: 'inst',
            detail: JSON.stringify({message: line}),
            level: level,
            created_at: new Date().toISOString(),
        });
    });
    registerProjectEvent('ue_editor_connected', (e) => {
        try {
            const data = JSON.parse(e.data);
            if (data.connected) {
                showToast('✅ UE Editor 已就绪，编辑态 AI 控制可用', 'success');
                // 刷新「交付 & 环境」页面
                if (document.getElementById('tab-delivery')?.style.display !== 'none') {
                    loadDeliveryPage();
                }
            }
        } catch {}
    });
    registerProjectEvent('ue_editor_offline', (e) => {
        try {
            // 当 MCP tool 执行时检测到 Editor 未运行，弹出启动提示
            const existing = document.getElementById('ue-editor-offline-toast');
            if (existing) return; // 避免重复弹出
            const toast = document.createElement('div');
            toast.id = 'ue-editor-offline-toast';
            toast.style.cssText = `
                position:fixed; bottom:80px; right:20px; z-index:9999;
                background:var(--bg-secondary, var(--ads-c-1e2030)); border:1px solid var(--warning);
                border-radius:10px; padding:14px 18px; max-width:280px;
                box-shadow:0 4px 20px rgba(0,0,0,0.4); animation:fadeIn .2s ease;
            `;
            const controls = createRenderActions();
            controls.mount(toast, `
                <div style="font-weight:600;color:var(--warning);margin-bottom:6px;">⚠️ UE Editor 未运行</div>
                <div style="font-size:13px;color:var(--text-muted);margin-bottom:10px;">当前操作需要 UE Editor 在线，是否现在启动？</div>
                <div style="display:flex;gap:8px;">
                    <button class="btn btn-sm btn-primary" ${controls.click(() => { launchUEEditor(); toast.remove(); })}>
                        🚀 启动 Editor
                    </button>
                    <button class="btn btn-sm" ${controls.click(() => toast.remove())}>
                        稍后
                    </button>
                </div>
            `);
            document.body.appendChild(toast);
            // 30 秒后自动消失
            setTimeout(() => toast.remove(), 30000);
        } catch {}
    });
    registerProjectEvent('ue_compile_started', (e) => {
        const data = JSON.parse(e.data);
        showToast(`🔧 UBT 启动：${data.target || ''} ${data.platform || ''} ${data.config || ''}`, 'info');
        appendLogEntry({
            agent_type: 'UBT',
            action: 'start',
            detail: JSON.stringify({message: `UBT 开始编译 ${data.target} ${data.platform} ${data.config}`}),
            level: 'info',
            created_at: new Date().toISOString(),
        });
    });
    registerProjectEvent('ue_compile_log', (e) => {
        const data = JSON.parse(e.data);
        const line = (data.line || '').trim();
        if (!line) return;
        const lower = line.toLowerCase();
        let level = 'info';
        if (lower.includes('error') || lower.includes(': fatal')) level = 'error';
        else if (lower.includes('warning')) level = 'warn';
        appendLogEntry({
            agent_type: 'UBT',
            action: 'compile',
            detail: JSON.stringify({message: line}),
            level: level,
            created_at: new Date().toISOString(),
        });
    });
    registerProjectEvent('ue_asset_imported', (e) => {
        try {
            const data = JSON.parse(e.data);
            if (data.success) {
                showToast(`🎮 已自动导入 UE：${data.ue_path || data.asset_id}`, 'success');
                appendLogEntry({
                    agent_type: 'UE', action: 'import_asset',
                    detail: JSON.stringify({message: `资产已导入 UE：${data.ue_path || ''}`}),
                    level: 'info', created_at: new Date().toISOString(),
                });
            } else {
                appendLogEntry({
                    agent_type: 'UE', action: 'import_asset',
                    detail: JSON.stringify({message: `UE 导入失败：${data.message || ''}`}),
                    level: 'warn', created_at: new Date().toISOString(),
                });
            }
        } catch {}
    });
    registerProjectEvent('image_generated', (e) => {
        try {
            const data = JSON.parse(e.data);
            const reqId  = data.request_id || '';
            const url    = data.result_url  || '';
            const path   = data.result_path || '';
            // 从 result_path 或 result_url 取文件名
            const fname  = (path || url).replace(/\\/g, '/').split('/').pop() || reqId;
            // 构造可访问的图片 URL
            let imgSrc = '';
            if (path) {
                // 尝试 /generated-images/ 静态路由（文件在 backend/generated-images/）
                const inGenDir = path.replace(/\\/g, '/').includes('/generated-images/');
                imgSrc = inGenDir
                    ? '/generated-images/' + fname
                    : `/api/local-file?path=${encodeURIComponent(path)}`;
            } else if (url) {
                imgSrc = url;
            }
            // 在聊天中追加一条图片预览消息
            if (imgSrc && projectState.currentProjectId) {
                const controls = createRenderActions();
                const html = `<div class="chat-genimg-result" style="margin-top:8px;">
                    <img src="${escapeHtml(imgSrc)}" alt="${escapeHtml(fname)}"
                         style="max-width:100%;border-radius:8px;cursor:pointer;display:block;margin-bottom:6px;"
                         ${controls.bind({click: (_event, node) => window.open(node.src, '_blank', 'noopener'), error: (_event, node) => { node.hidden = true; node.style.display = 'none'; }})}>
                    <div style="font-size:11px;color:var(--text-muted);">
                        <a href="#" title="${escapeHtml(path||url)}"
                           data-filepath="${escapeHtml(path||url)}"
                           ${controls.click(event => { event.preventDefault(); _openLocalImageFile(path || url); })}
                           style="color:var(--accent);">📂 ${escapeHtml(fname)}</a>
                    </div>
                </div>`;
                // 找到最后一条 assistant 气泡，追加图片；找不到则新建气泡
                const container = document.getElementById('chatMessages');
                const lastAssistant = container?.querySelector('.chat-msg.assistant:last-of-type .chat-msg-bubble');
                if (lastAssistant) {
                    controls.append(lastAssistant, html);
                } else {
                    appendChatBubble('assistant', `![${fname}](${imgSrc})\n📁 \`${path || url}\``);
                }
                scrollChatToBottom();
            }
            // 更新占位 spinner（如有）
            document.querySelectorAll(`.chat-genimg-spinner[data-req-id="${reqId}"]`).forEach(el => el.remove());
        } catch {}
    });
    // 聊天即时生视频：后台生成完成，把「生成中」占位换成视频 / 失败原因
    //（项目内走项目频道；全局助手走全局频道）
    const _onVideoGeneratedEvent = (e) => {
        try { onVideoGenerated(JSON.parse(e.data)); } catch {}
    };
    registerProjectEvent('video_generated', _onVideoGeneratedEvent);
    registerGlobalEvent('video_generated', _onVideoGeneratedEvent);
    registerProjectEvent('ue_baseline_compile_result', (e) => {
        const data = JSON.parse(e.data);
        const ok = data.status === 'success';
        const secs = Math.round((data.duration_ms || 0) / 1000);
        // 区分两种失败：UBT 真跑但编译失败（有 errors）/ Action 早期就错（无 errors + 有 message）
        const hasErrors = (data.errors_count || 0) > 0;
        const earlyErr = !ok && !hasErrors && data.message;
        if (ok) {
            showToast(`✓ UBT 编译通过（${secs}s）`, 'success');
        } else if (earlyErr) {
            showToast(`✗ UBT 未能启动：${data.message}`, 'error');
        } else {
            showToast(`✗ UBT 编译失败：${data.errors_count} errors / ${data.warnings_count} warnings（${secs}s）`, 'error');
        }
        appendLogEntry({
            agent_type: 'UBT',
            action: ok ? 'compile_ok' : 'compile_fail',
            detail: JSON.stringify({
                message: ok
                    ? `✓ 编译通过 (${secs}s)`
                    : earlyErr
                        ? `✗ UBT 未能启动: ${data.message}`
                        : `✗ 编译失败 (${secs}s, ${data.errors_count} errors)`,
                errors: data.errors,
                command: data.command,
                raw_message: data.message,
            }),
            level: ok ? 'info' : 'error',
            created_at: new Date().toISOString(),
        });
    });
    registerProjectEvent('ue_playtest_started', (e) => {
        const data = JSON.parse(e.data);
        const scope = data.test_names && data.test_names.length
            ? `${data.test_names.length} 个指定测试`
            : `filter=${data.test_filter || 'Project.'}`;
        showToast(`🎮 UE Automation 启动：${scope}`, 'info');
        appendLogEntry({
            agent_type: 'UE-Automation',
            action: 'start',
            detail: JSON.stringify({message: `Playtest 开始 (${scope})`}),
            level: 'info',
            created_at: new Date().toISOString(),
        });
    });
    registerProjectEvent('ue_playtest_log', (e) => {
        const data = JSON.parse(e.data);
        const line = (data.line || '').trim();
        if (!line) return;
        const lower = line.toLowerCase();
        let level = 'info';
        if (lower.includes('error') || lower.includes(': fatal') || lower.includes('result={failed}')) level = 'error';
        else if (lower.includes('warning')) level = 'warn';
        appendLogEntry({
            agent_type: 'UE-Automation',
            action: 'playtest',
            detail: JSON.stringify({message: line}),
            level: level,
            created_at: new Date().toISOString(),
        });
    });
    registerProjectEvent('ue_playtest_result', (e) => {
        const data = JSON.parse(e.data);
        const ok = data.status === 'success';
        const secs = Math.round((data.duration_ms || 0) / 1000);
        const sum = data.summary || {};
        const hasResults = (sum.total || 0) > 0;
        const earlyErr = !ok && !hasResults && data.message;
        if (ok) {
            showToast(`✓ Playtest 通过（${sum.passed}/${sum.total}，${secs}s）`, 'success');
        } else if (earlyErr) {
            showToast(`✗ Playtest 未能启动：${data.message}`, 'error');
        } else {
            showToast(`✗ Playtest 失败：${sum.failed}/${sum.total} failed（${secs}s）`, 'error');
        }
        const failedTests = (data.tests || []).filter(t => t.result === 'failed');
        appendLogEntry({
            agent_type: 'UE-Automation',
            action: ok ? 'playtest_ok' : 'playtest_fail',
            detail: JSON.stringify({
                message: ok
                    ? `✓ Playtest 通过 (${sum.passed}/${sum.total}, ${secs}s)`
                    : earlyErr
                        ? `✗ Playtest 未能启动: ${data.message}`
                        : `✗ Playtest 失败 (${secs}s, ${sum.failed}/${sum.total} failed)`,
                summary: sum,
                failed_tests: failedTests,
                screenshots: data.screenshots,
                command: data.command,
                raw_message: data.message,
            }),
            level: ok ? 'info' : 'error',
            created_at: new Date().toISOString(),
        });
    });
    registerProjectEvent('ue_screenshot_log', (e) => {
        const data = JSON.parse(e.data);
        const line = (data.line || '').trim();
        if (!line) return;
        appendLogEntry({
            agent_type: 'UE-Screenshot', action: 'screenshot',
            detail: JSON.stringify({message: line}),
            level: line.toLowerCase().includes('error') ? 'error' : 'info',
            created_at: new Date().toISOString(),
        });
    });
    registerProjectEvent('ue_screenshot_result', (e) => {
        const data = JSON.parse(e.data);
        const ok = data.status === 'success';
        const count = (data.screenshots || []).length;
        const msg = ok ? `📸 截图完成，共 ${count} 张` : `⚠️ 截图失败：${data.message || ''}`;
        showToast(msg, ok ? 'success' : 'warning');
        appendLogEntry({
            agent_type: 'UE-Screenshot', action: ok ? 'screenshot_ok' : 'screenshot_fail',
            detail: JSON.stringify({message: msg, screenshots: data.screenshots, command: data.command}),
            level: ok ? 'info' : 'warn',
            created_at: new Date().toISOString(),
        });
        // 自动渲染截图到 AI 聊天
        if (ok && data.screenshots && data.screenshots.length > 0) {
            _showUEScreenshotsInChat(data.screenshots);
        }
    });
}
