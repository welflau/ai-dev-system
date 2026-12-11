import { API } from '../app.js';
import { closeModal, openModal, showToast } from './agents.js';
import { api, requestRaw } from './api.js';
import { lightAIConnectionResult } from './lightai-connection.js';
import { createRenderActions } from './dom/list-controls.js';
import { escHtml, escapeHtml } from './dom/text.js';
import { modelSettingsState } from './state.js';
import { addLog } from './workspace-files.js';

// ==================== LLM 状态 ====================

// CLI 类型 → 头像图标（内联 SVG，不依赖外部资源）
const _CLI_ICONS = {
    'claude': `<svg viewBox="0 0 24 24" width="16" height="16" fill="none" xmlns="http://www.w3.org/2000/svg"><circle cx="12" cy="12" r="12" fill="#CC785C"/><text x="12" y="16" text-anchor="middle" font-size="11" fill="white" font-family="sans-serif">C</text></svg>`,
    'claude-internal': `<svg viewBox="0 0 24 24" width="16" height="16"><circle cx="12" cy="12" r="12" fill="#CC785C"/><text x="12" y="16" text-anchor="middle" font-size="11" fill="white" font-family="sans-serif">C</text></svg>`,
    'codebuddy': `<svg viewBox="0 0 24 24" width="16" height="16"><circle cx="12" cy="12" r="12" fill="#1677ff"/><text x="12" y="16" text-anchor="middle" font-size="10" fill="white" font-family="sans-serif">CB</text></svg>`,
    'gemini-internal': `<svg viewBox="0 0 24 24" width="16" height="16"><circle cx="12" cy="12" r="12" fill="#4285f4"/><text x="12" y="16" text-anchor="middle" font-size="14" fill="white" font-family="sans-serif">✦</text></svg>`,
    'tclaude': `<svg viewBox="0 0 24 24" width="16" height="16"><circle cx="12" cy="12" r="12" fill="#7B2FBE"/><text x="12" y="16" text-anchor="middle" font-size="10" fill="white" font-family="sans-serif">TC</text></svg>`,
    'cursor': `<svg viewBox="0 0 24 24" width="16" height="16"><circle cx="12" cy="12" r="12" fill="#000"/><path d="M7.5 6.5l9 4.2-3.8 1.5-1.5 3.8L7.5 6.5z" fill="#fff"/></svg>`,
    'agy': `<svg viewBox="0 0 24 24" width="16" height="16"><circle cx="12" cy="12" r="12" fill="#4758c9"/><text x="12" y="16" text-anchor="middle" font-size="11" fill="white" font-family="sans-serif">A</text></svg>`,
    'custom': `<svg viewBox="0 0 24 24" width="16" height="16"><circle cx="12" cy="12" r="12" fill="#64748b"/><text x="12" y="16" text-anchor="middle" font-size="11" fill="white" font-family="sans-serif">?</text></svg>`,
};

/**
 * 构建 assistant 聊天头像 HTML。
 * CLI 模式：显示对应工具图标 + 模型名；API 模式：显示 🤖 + 模型名。
 */
/**
 * 构建 assistant 头像。
 * @param {object|null} meta 消息自带快照 {api_format, cli_type, llm_model}；缺省回退全局配置
 */
function _buildAssistantAvatar(controls, meta = null) {
    const global = window._llmConfig || {};
    // Agent 级覆盖（ChatAssistant）优先于全局：/llm/status 只返回全局配置，
    // 不看覆盖的话，改了 Agent 的 CLI 后头像会一直显示全局的 CLI/模型。
    const eff = meta ? null : _chatAssistantEff;
    const cfg = {
        api_format: (meta && meta.api_format) || (eff && eff.api_format) || global.api_format,
        cli_type: (meta && meta.cli_type) || (eff && eff.cli_type) || global.cli_type,
        cli_model: (meta && (meta.llm_model || meta.cli_model)) || (eff && eff.cli_model) || global.cli_model,
        model: (meta && (meta.llm_model || meta.model)) || (eff && eff.model) || global.model,
    };
    const isCli = cfg.api_format === 'cli';
    const rawModel = isCli ? (cfg.cli_model || (cfg.cli_type === 'agy' ? 'agy' : cfg.model) || '') : (cfg.model || '');
    // 取最后一段短名：claude-sonnet-4-6 → sonnet-4-6，gemini-3.1-pro → 3.1-pro
    const modelLabel = rawModel.replace(/^claude-/, '').replace(/^gemini-/, '').replace(/^gpt-/, '');
    const shortModel = modelLabel.length > 10 ? modelLabel.slice(0, 9) + '…' : modelLabel;
    const iconSvg = isCli ? (_CLI_ICONS[cfg.cli_type] || _CLI_ICONS['custom']) : null;
    const iconHtml = iconSvg || '<span style="font-size:14px;">🤖</span>';
    return `<div class="chat-avatar-wrap" title="AI 助手模型配置（点击打开）"
                ${meta ? '' : 'data-live-avatar="1"'}
                ${controls.click(event => { event.stopPropagation(); showAgentLlmConfigModal('ChatAssistant'); })}
                style="cursor:pointer;">
        <div class="chat-avatar-icon">${iconHtml}</div>
        ${shortModel ? `<div class="chat-avatar-model">${escapeHtml(shortModel)}</div>` : ''}
    </div>`;
}

/** 从历史消息行提取 LLM 快照（无字段时返回 null，走全局回退） */
function _msgLlmMeta(msg) {
    if (!msg) return null;
    if (!msg.api_format && !msg.cli_type && !msg.llm_model) return null;
    return {
        api_format: msg.api_format || null,
        cli_type: msg.cli_type || null,
        llm_model: msg.llm_model || null,
    };
}

// ChatAssistant 的 Agent 级覆盖缓存（/llm/agents 的 effective）：null = 无覆盖（继承全局）
let _chatAssistantEff = null;

function _absorbAgentLlmCache(data) {
    const agent = ((data && data.agents) || []).find(a => a.agent_type === 'ChatAssistant');
    _chatAssistantEff = agent && agent.has_override ? (agent.effective || {}) : null;
}

/** 拉取 Agent 覆盖配置并重绘当前页面上的 live 头像（保存 / 启动后都会走这里） */
async function refreshAgentLlmCache() {
    try {
        const data = await api('/llm/agents');
        _absorbAgentLlmCache(data);
        refreshLiveAssistantAvatars();
    } catch (e) { /* 拉取失败保持现状，头像回退全局配置 */ }
}

/** 无 meta 的 live 头像按最新生效配置重绘；带 meta 的历史消息快照不动 */
function refreshLiveAssistantAvatars() {
    const nodes = document.querySelectorAll('.chat-avatar-wrap[data-live-avatar]');
    if (!nodes.length) return;
    const controls = createRenderActions();
    nodes.forEach(node => {
        try { controls.replace(node, _buildAssistantAvatar(controls)); }
        catch (e) { /* 单个节点失败不阻塞其它 */ }
    });
}

async function checkLLMStatus() {
    addLog('info', '检查 LLM 配置状态...');
    const el = document.getElementById('llmStatus');
    try {
        const data = await api('/llm/status');
        if (data.configured) {
            el.classList.add('connected');
            el.classList.remove('disconnected');
            // display_model = 当前实际生效的模型（CLI 模式是 cli_model，API 模式是 model）。
            // 不能用 data.model：CLI 模式下那是切换前残留的 API 主模型名（如 hy4），
            // 并不参与实际调用，直接展示会误导「明明配了 deepseek 却显示 hy4」。
            el.querySelector('.text').textContent = `LLM: ${data.display_model || data.model || '已配置'}`;
        } else {
            el.classList.add('disconnected');
            el.classList.remove('connected');
            el.querySelector('.text').textContent = 'LLM: 规则引擎模式';
        }
        // 缓存当前配置用于弹窗回填 / 聊天头像（display_model 也在里面）
        window._llmConfig = data;
        window._currentCliType = data.cli_type || 'claude';
        if (data.configured) addLog('success', `LLM 配置正常（${data.display_model || data.model || '已配置'}）`);
        else addLog('warning', 'LLM 未配置，请点击右上角配置');
    } catch (error) {
        addLog('error', `检查 LLM 状态失败: ${error.message}`);
        el.classList.add('disconnected');
        el.querySelector('.text').textContent = 'LLM: 未连接';
    }
    // 聊天头像要反映 Agent 级覆盖配置（/llm/status 只有全局），异步刷新缓存并重绘
    refreshAgentLlmCache();
}

// ==================== LLM 配置弹窗 ====================

// ==================== AI 配置弹窗 Tab 切换 ====================

function switchAICfgTab(tab) {
    ['llm', 'lightai', 'video', 'assets'].forEach(t => {
        document.getElementById(`aiTab-${t}`)?.classList.toggle('active', t === tab);
        const panel = document.getElementById(`aiPanel-${t}`);
        if (panel) panel.style.display = t === tab ? 'block' : 'none';
    });
}

/** 「生视频」面板里的后端页签：LightAI / 鼠鼠 MiniMax H3 / VideoClaw 各占一页 */
function switchVideoProviderTab(name) {
    ['lightai', 'h3', 'videoclaw'].forEach(t => {
        document.querySelector(`.video-provider-tab[data-video-provider="${t}"]`)?.classList.toggle('active', t === name);
        const pane = document.getElementById(`videoPane-${t}`);
        if (pane) pane.style.display = t === name ? 'block' : 'none';
    });
}

let _videoProviderTabsBound = false;
function _bindVideoProviderTabs() {
    if (_videoProviderTabsBound) return;
    _videoProviderTabsBound = true;
    document.querySelectorAll('.video-provider-tab[data-video-provider]').forEach(btn => {
        btn.addEventListener('click', () => switchVideoProviderTab(btn.dataset.videoProvider));
    });
}



let _cliDefaultCmds  = {};

function _defaultCliCmd(cliType, defaults = _cliDefaultCmds) {
    return defaults?.[cliType] || (cliType === 'agy' ? 'agy' : '');
}

function _isOtherCliForAgy(cmd, defaults = _cliDefaultCmds) {
    const name = (cmd || '').trim().replace(/^"|"$/g, '').split(/[\\/]/).pop().toLowerCase()
        .replace(/\.(exe|cmd|bat|ps1)$/, '');
    return !!name && name !== 'agy' && (Object.values(defaults || {}).includes(name)
        || ['codebuddy', 'codebuddy-cli', 'workbuddy', 'claude', 'claude-internal', 'tclaude', 'gemini', 'agent', 'cursor-agent'].includes(name));
}

function _agyConfigIssue(cliType, cmd, defaults = _cliDefaultCmds) {
    if (cliType !== 'agy') return '';
    if (!defaults?.agy) return '当前后端还未加载 agy 支持，请重启 ADS 后端后刷新页面。';
    return _isOtherCliForAgy(cmd, defaults) ? 'Antigravity CLI 请填写 agy 或 agy 的完整路径。' : '';
}

// 混元 HY 预设（OpenAI 兼容，仅需填个人 API Key）
const HY_BASE_URL      = 'https://tokenlink.woa.com/openapi/v1';
const HY_DEFAULT_MODEL = 'hy4';

// Google Gemini 预设（官方 OpenAI 兼容端点，走 openai 格式）
const GEMINI_BASE_URL      = 'https://generativelanguage.googleapis.com/v1beta/openai';
const GEMINI_DEFAULT_MODEL = 'gemini-4-hydrogen';

/** 已保存的 api_format + base_url → 设置页下拉的预设值（HY / Gemini 保存时都是 openai） */
function _llmPresetFormat(apiFormat, baseUrl) {
    if (apiFormat !== 'openai') return apiFormat;
    const url = baseUrl || '';
    if (url.includes('tokenlink.woa.com')) return 'hy';
    if (url.includes('generativelanguage.googleapis.com')) return 'google';
    return 'openai';
}

// 接入方式切换时动态显示/隐藏 API / CLI 字段区块
function onLLMFormatChange(format) {
    const apiFields     = document.getElementById('llmApiFields');
    const cliFields     = document.getElementById('llmCliFields');
    const apiOnlyFields = document.getElementById('llmApiOnlyFields');
    const hyHint        = document.getElementById('llmHyHint');
    const geminiHint    = document.getElementById('llmGeminiHint');
    if (!apiFields || !cliFields) return;
    const isCli = format === 'cli';
    const isHy  = format === 'hy';
    const isGoogle = format === 'google';
    apiFields.style.display     = isCli ? 'none' : 'block';
    cliFields.style.display     = isCli ? 'block' : 'none';
    if (apiOnlyFields) apiOnlyFields.style.display = isCli ? 'none' : 'block';
    if (hyHint) hyHint.style.display = isHy ? 'block' : 'none';
    if (geminiHint) geminiHint.style.display = isGoogle ? 'block' : 'none';

    // 选中 HY / Gemini 时自动填充 base_url / 模型，用户只需填 Key
    if (isHy || isGoogle) {
        const baseEl      = document.getElementById('llmBaseUrl');
        const modelEl     = document.getElementById('llmModel');
        const defaultBase = isHy ? HY_BASE_URL : GEMINI_BASE_URL;
        const defaultModel = isHy ? HY_DEFAULT_MODEL : GEMINI_DEFAULT_MODEL;
        const modelPattern = isHy ? /^hy/i : /^gemini-/i;
        // 固定端点，无论之前填过什么都直接覆盖
        if (baseEl) baseEl.value = defaultBase;
        if (modelEl) {
            const cur = modelEl.value.trim();
            // 非本预设的模型名（claude-*/gpt-4 等）一律替换，避免残留上个接入方式的模型
            if (!cur || !modelPattern.test(cur)) modelEl.value = defaultModel;
            modelEl.placeholder = defaultModel;
        }
    } else {
        const modelEl = document.getElementById('llmModel');
        if (modelEl) modelEl.placeholder = 'gpt-4';
    }
}

// CLI 工具类型切换：更新模型下拉 + 自动填充默认命令名
function onCLITypeChange(cliType) {
    _fillCliModelSelect(cliType, '');
    // 自动回填该工具的默认 cmd
    // 保留手填路径；切到 agy 时带入对应可执行文件，避免沿用上一个工具的路径。
    const cmdEl = document.getElementById('llmCliCmd');
    if (cmdEl) {
        const defaultCmd = _defaultCliCmd(cliType);
        const currentVal = cmdEl.value.trim();
        const knownDefaults = new Set(Object.values(_cliDefaultCmds).filter(Boolean));
        const isDefaultOrEmpty = currentVal === '' || knownDefaults.has(currentVal);
        if ((isDefaultOrEmpty || cliType === 'agy') && defaultCmd) cmdEl.value = defaultCmd;
    }
    const result = document.getElementById('llmTestResult');
    if (result) result.style.display = 'none';
    const hint = document.getElementById('llmCliModelRefreshHint');
    if (hint) hint.style.display = 'none';
}

// 填充模型下拉，currentModel 为当前已选中的模型名
function _fillCliModelSelect(cliType, currentModel) {
    const selectEl = document.getElementById('llmCliModelSelect');
    const customEl = document.getElementById('llmCliModelCustom');
    if (!selectEl || !customEl) return;

    const models = modelSettingsState.cliModelOptions[cliType] || [];

    if (cliType === 'custom' || models.length === 0) {
        // 自定义工具或无预设模型：隐藏下拉，显示手动输入
        selectEl.style.display = 'none';
        customEl.style.display = 'block';
        customEl.value = currentModel || '';
        return;
    }

    // 有预设模型列表：显示下拉，隐藏输入框
    selectEl.style.display = 'block';
    customEl.style.display = 'none';
    const defaultOption = cliType === 'agy' ? '<option value="">使用 agy 默认模型</option>' : '';
    selectEl.innerHTML = defaultOption + models.map(m =>
        `<option value="${escapeHtml(m)}"${m === currentModel ? ' selected' : ''}>${escapeHtml(m)}</option>`
    ).join('');
    // 若 currentModel 不在列表里则默认选第一个
    if (currentModel && !models.includes(currentModel)) {
        selectEl.insertAdjacentHTML('afterbegin',
            `<option value="${escapeHtml(currentModel)}" selected>${escapeHtml(currentModel)}（当前）</option>`);
    }
}

/** 从本地 CLI 重新查询模型列表并刷新下拉 */
async function refreshCliModels() {
    const cliType = document.getElementById('llmCliType')?.value || 'claude';
    const cliCmd = document.getElementById('llmCliCmd')?.value.trim() || '';
    const btn = document.getElementById('llmCliModelRefreshBtn');
    const hint = document.getElementById('llmCliModelRefreshHint');
    const current = _getCliModelValue();

    const issue = _agyConfigIssue(cliType, cliCmd);
    if (issue) {
        if (hint) {
            hint.style.display = 'block';
            hint.style.color = 'var(--warning)';
            hint.textContent = issue;
        }
        return;
    }

    if (cliType === 'custom') {
        if (hint) {
            hint.style.display = 'block';
            hint.style.color = 'var(--text-muted)';
            hint.textContent = '自定义 CLI 请手动填写模型名';
        }
        return;
    }

    const prevLabel = btn ? btn.textContent : '';
    if (btn) {
        btn.disabled = true;
        btn.textContent = '查询中…';
    }
    if (hint) {
        hint.style.display = 'block';
        hint.style.color = 'var(--text-muted)';
        hint.textContent = cliType === 'codebuddy'
            ? '正在查询（CodeBuddy --help 可能较慢）…'
            : '正在从 CLI 查询模型列表…';
    }

    try {
        const data = await api('/llm/cli-models/refresh', {
            method: 'POST',
            body: { cli_type: cliType, cli_cmd: cliCmd },
        });
        if (document.getElementById('llmCliType')?.value !== cliType
            || document.getElementById('llmCliCmd')?.value.trim() !== cliCmd) return;
        const models = data.models || [];
        if (models.length) {
            modelSettingsState.cliModelOptions[cliType] = models;
            _fillCliModelSelect(cliType, current);
        }
        if (hint) {
            hint.style.color = data.ok ? 'var(--success)' : 'var(--warning)';
            hint.textContent = data.message || (data.ok ? `已刷新 ${models.length} 个模型` : '刷新失败');
        }
    } catch (e) {
        if (hint) {
            hint.style.display = 'block';
            hint.style.color = 'var(--danger, var(--ads-c-ef4444))';
            hint.textContent = `刷新失败: ${e.message || e}`;
        }
    } finally {
        if (btn) {
            btn.disabled = false;
            btn.textContent = prevLabel || '↻ 刷新';
        }
    }
}

// 读取当前 CLI 模型值（兼容 select / input 两种模式）
function _getCliModelValue() {
    const customEl = document.getElementById('llmCliModelCustom');
    if (customEl && customEl.style.display !== 'none') return customEl.value.trim();
    return document.getElementById('llmCliModelSelect')?.value || '';
}

function resetLightAIKeyField(configured) {
    const input = document.getElementById('lightaiApiKey');
    const status = document.getElementById('lightaiKeyStatus');
    input.value = '';
    input.type = 'password';
    const toggle = input.parentElement.querySelector('button');
    if (toggle) toggle.textContent = '👁';
    input.placeholder = configured === true ? '仅在更换时输入新 Key' : '输入 Light AI Key';
    if (status) {
        status.textContent = configured === true ? '服务端已配置' : configured === false ? '尚未配置' : '未能读取配置状态';
        status.style.color = configured === true ? 'var(--success)' : 'var(--text-muted)';
    }
}

async function showLLMConfigModal() {
    // 先禁用 CLI 类型下拉，防止数据未到时切换导致联动错误
    const cliTypeEl = document.getElementById('llmCliType');
    if (cliTypeEl) cliTypeEl.disabled = true;

    // 先获取最新状态
    try {
        const data = await api('/llm/status');
        // 缓存模型列表和默认命令名（必须在填充 CLI 字段之前）
        modelSettingsState.cliModelOptions = data.cli_model_options || {};
        _cliDefaultCmds  = data.cli_default_cmds  || {};
        // 接入方式：openai + 预设 base_url 识别为 HY / Google Gemini
        const fmt = _llmPresetFormat(data.api_format || 'anthropic', data.base_url);
        const fmtEl = document.getElementById('llmApiFormat');
        if (fmtEl) { fmtEl.value = fmt; onLLMFormatChange(fmt); }
        // API 模式字段
        document.getElementById('llmBaseUrl').value = data.base_url || '';
        document.getElementById('llmApiKey').value = '';  // 出于安全不回填 key
        document.getElementById('llmModel').value = data.model || 'gpt-4';
        document.getElementById('llmTimeout').value = data.timeout || 60;
        document.getElementById('llmMaxRetries').value = data.max_retries || 3;
        // CLI 模式字段：先设 cmd/timeout，再填模型列表（顺序重要）
        const cliType    = data.cli_type    || 'claude';
        const staleAgy = cliType === 'agy' && _isOtherCliForAgy(data.cli_cmd);
        const cliCmd = (staleAgy ? '' : data.cli_cmd) || _defaultCliCmd(cliType) || cliType;
        const cliModel = staleAgy ? '' : data.cli_model || '';
        const cliTimeout = data.cli_timeout || 120;
        const cliCmdEl   = document.getElementById('llmCliCmd');
        const cliToutEl  = document.getElementById('llmCliTimeout');
        if (cliTypeEl)  cliTypeEl.value  = cliType;
        if (cliCmdEl) {
            cliCmdEl.value = cliCmd;
            cliCmdEl.oninput = () => {
                const result = document.getElementById('llmTestResult');
                if (result) result.style.display = 'none';
            };
        }
        if (cliToutEl)  cliToutEl.value  = cliTimeout;
        _fillCliModelSelect(cliType, cliModel);   // 填充模型下拉并选中当前值
    } catch {
        document.getElementById('llmBaseUrl').value = '';
        document.getElementById('llmApiKey').value = '';
        document.getElementById('llmModel').value = 'gpt-4';
        document.getElementById('llmTimeout').value = 60;
        document.getElementById('llmMaxRetries').value = 3;
    } finally {
        // 数据加载完成后恢复下拉可用
        if (cliTypeEl) cliTypeEl.disabled = false;
    }
    // 加载 LightAI 配置
    try {
        const response = await requestRaw(`${API}/image-gen/config/status`);
        if (!response.ok) throw new Error('无法读取 Light AI 配置状态');
        const lai = await response.json();
        document.getElementById('lightaiBaseUrl').value = lai.api_base || 'https://api.lightai.woa.com';
        resetLightAIKeyField(lai.configured);
        document.getElementById('lightaiEngine').value = lai.engine || 'gemini';
        document.getElementById('lightaiTimeout').value = lai.timeout || 300;
    } catch {
        resetLightAIKeyField(null);
        document.getElementById('lightaiBaseUrl').value = 'https://api.lightai.woa.com';
        document.getElementById('lightaiEngine').value = 'gemini';
        document.getElementById('lightaiTimeout').value = 300;
    }
    // 加载系统公共云端生视频配置（独立端点）
    await loadVideoConfig();
    // 清除测试结果
    ['llmTestResult', 'lightaiTestResult', 'videoTestResult', 'videoLightaiTestResult'].forEach(id => {
        const el = document.getElementById(id);
        if (el) { el.style.display = 'none'; el.textContent = ''; }
    });
    document.getElementById('lightaiRefreshCard').style.display = 'none';
    // 生视频面板回到第一页（LightAI）
    _bindVideoProviderTabs();
    switchVideoProviderTab('lightai');
    // 回到 LLM Tab
    switchAICfgTab('llm');
    openModal('llmConfigModal');
}


// ==================== 生视频配置（系统公共层 cloud_video/）====================

const _VIDEO_TEXT_FIELDS = {
    videoBaseUrl: 'base_url', videoTimeout: 'timeout',
    videoPollInterval: 'poll_interval', videoMaxPolls: 'max_polls',
};
const _VIDEO_QUEUE_FIELDS = {
    videoQueueIdleLimit: 'idle_limit', videoQueueIdleStart: 'idle_start',
    videoQueueIdleEnd: 'idle_end', videoQueueTz: 'tz',
    videoQueueTzOffset: 'tz_offset', videoQueueWaitTimeout: 'wait_timeout',
};
const _VIDEO_CLAW_FIELDS = {
    videoClawBaseUrl: 'base_url', videoClawTimeout: 'timeout',
    videoClawVideoTimeout: 'video_timeout',
};

function _setVal(id, v) {
    const el = document.getElementById(id);
    if (el && v !== undefined && v !== null) el.value = v;
}
function _setChk(id, v) {
    const el = document.getElementById(id);
    if (el) el.checked = !!v;
}

async function loadVideoConfig() {
    const badge = document.getElementById('videoConfigBadge');
    try {
        const s = await api('/cloud-video/config/status');
        const h3 = s.minimax_h3 || {}, q = s.queue || {}, vc = s.videoclaw || {};
        // 卡密钥绝不回填（服务端也不回传）
        _setVal('videoCardKey', '');
        for (const [id, key] of Object.entries(_VIDEO_TEXT_FIELDS)) _setVal(id, h3[key]);
        _setChk('videoEnabled', h3.enabled);
        for (const [id, key] of Object.entries(_VIDEO_QUEUE_FIELDS)) _setVal(id, q[key]);
        _setChk('videoQueueEnabled', q.enabled);
        for (const [id, key] of Object.entries(_VIDEO_CLAW_FIELDS)) _setVal(id, vc[key]);
        _setChk('videoClawEnabled', vc.enabled);

        const st = q.stats || {};
        const qsEl = document.getElementById('videoQueueStats');
        if (qsEl) qsEl.textContent = `队列：活跃 ${st.active ?? 0} / 等待 ${st.waiting ?? 0} / 上限 ${st.unlimited ? '不限' : (st.limit ?? '-')}（${st.idle_window ? '闲时' : '白天'}）`;
        if (badge) {
            const ok = s.configured && h3.enabled;
            badge.textContent = ok ? '✅ 已配置并启用' : (s.configured ? '⚠️ 有卡密钥但未启用' : '⚪ 未配置');
            badge.style.background = ok ? 'rgba(34,197,94,.12)' : 'rgba(251,191,36,.12)';
            badge.style.color = ok ? 'var(--ads-c-22c55e, #22c55e)' : 'var(--text-muted)';
        }
        // LightAI 页只展示「图片生成」那组 Base URL / Key 的状态：同一个账号，不在这里另填
        const laiBaseEl = document.getElementById('videoLightaiBase');
        if (laiBaseEl) laiBaseEl.textContent = document.getElementById('lightaiBaseUrl')?.value || '（未填写）';
        _setLightaiVideoBadge(!!s.lightai?.configured);
    } catch (e) {
        if (badge) { badge.textContent = '⚠️ 状态读取失败'; badge.style.color = 'var(--text-muted)'; }
        const laiBadge = document.getElementById('videoLightaiBadge');
        if (laiBadge) { laiBadge.textContent = '⚠️ 状态读取失败'; laiBadge.style.color = 'var(--text-muted)'; }
    }
}

/** 「生视频」LightAI 页的状态徽标和 Key 说明 */
function _setLightaiVideoBadge(configured) {
    const badge = document.getElementById('videoLightaiBadge');
    if (badge) {
        badge.textContent = configured ? '✅ 已配置' : '⚪ 未配置';
        badge.style.background = configured ? 'rgba(34,197,94,.12)' : 'rgba(251,191,36,.12)';
        badge.style.color = configured ? 'var(--ads-c-22c55e, #22c55e)' : 'var(--text-muted)';
    }
    const keyEl = document.getElementById('videoLightaiKeyState');
    if (keyEl) keyEl.textContent = configured
        ? '已配置（与「图片生成」共用同一个 Key，不回显）'
        : '未配置：点下方按钮到「图片生成」填写 LightAI API Key';
}

function _collectVideoPayload() {
    const p = {};
    const key = document.getElementById('videoCardKey')?.value.trim();
    if (key) p.minimax_h3_card_key = key;          // 留空 = 不覆盖旧值
    const base = document.getElementById('videoBaseUrl')?.value.trim();
    if (base) p.minimax_h3_base_url = base;
    // bool 必须显式取 .checked，不能用 || 兜底（否则 false 关不掉）
    p.minimax_h3_enabled = !!document.getElementById('videoEnabled')?.checked;

    const num = (id, k) => {
        const el = document.getElementById(id);
        if (el && el.value !== '') { const n = Number(el.value); if (Number.isFinite(n)) p[k] = n; }
    };
    num('videoTimeout', 'minimax_h3_timeout');
    num('videoPollInterval', 'minimax_h3_poll_interval');
    num('videoMaxPolls', 'minimax_h3_max_polls');

    p.minimax_h3_queue_enabled = !!document.getElementById('videoQueueEnabled')?.checked;
    num('videoQueueIdleLimit', 'minimax_h3_queue_idle_limit');
    num('videoQueueIdleStart', 'minimax_h3_queue_idle_start');
    num('videoQueueIdleEnd', 'minimax_h3_queue_idle_end');
    const tz = document.getElementById('videoQueueTz')?.value.trim();
    if (tz) p.minimax_h3_queue_tz = tz;
    num('videoQueueTzOffset', 'minimax_h3_queue_tz_offset');
    num('videoQueueWaitTimeout', 'minimax_h3_queue_wait_timeout');

    const cb = document.getElementById('videoClawBaseUrl')?.value.trim();
    if (cb) p.videoclaw_base_url = cb;
    num('videoClawTimeout', 'videoclaw_timeout');
    num('videoClawVideoTimeout', 'videoclaw_video_timeout');
    p.videoclaw_enabled = !!document.getElementById('videoClawEnabled')?.checked;
    return p;
}

async function saveVideoConfig() {
    return api('/cloud-video/config', { method: 'POST', body: _collectVideoPayload() });
}

async function testVideoConnection() {
    const btn = document.getElementById('videoTestBtn');
    const el = document.getElementById('videoTestResult');
    const body = {};
    const key = document.getElementById('videoCardKey')?.value.trim();
    const base = document.getElementById('videoBaseUrl')?.value.trim();
    if (key) body.minimax_h3_card_key = key;       // 未保存的表单值也能测
    if (base) body.minimax_h3_base_url = base;
    body.minimax_h3_enabled = !!document.getElementById('videoEnabled')?.checked;
    if (btn) { btn.disabled = true; btn.textContent = '⏳ 正在联网验卡…'; }
    if (el) { el.style.display = 'block'; el.textContent = '正在检查配置并联网校验卡密钥…'; el.style.background = 'var(--bg-elevated, rgba(255,255,255,0.03))'; el.style.color = 'var(--text-muted)'; }
    try {
        const r = await api('/cloud-video/config/test', { method: 'POST', body });
        const ok = r.status === 'ok';
        if (el) {
            el.textContent = `${ok ? '✅' : r.status === 'not_configured' ? '⚪' : '❌'} ${r.message || ''}`;
            el.style.background = ok ? 'rgba(34,197,94,.10)' : 'rgba(239,68,68,.10)';
            el.style.color = ok ? '#22c55e' : '#ef4444';
        }
    } catch (e) {
        if (el) { el.textContent = `❌ 测试失败: ${e.message}`; el.style.background = 'rgba(239,68,68,.10)'; el.style.color = '#ef4444'; }
    } finally {
        if (btn) { btn.disabled = false; btn.textContent = '🎬 测试 MiniMax H3 连接（联网验卡）'; }
    }
}

async function saveLLMConfig() {
    const formatRaw  = document.getElementById('llmApiFormat')?.value || 'anthropic';
    const format     = (formatRaw === 'hy' || formatRaw === 'google') ? 'openai' : formatRaw;   // HY / Gemini 走 OpenAI 兼容
    let base_url     = document.getElementById('llmBaseUrl').value.trim();
    const api_key    = document.getElementById('llmApiKey').value.trim();
    let model        = document.getElementById('llmModel').value.trim() || 'gpt-4';
    const timeout     = parseInt(document.getElementById('llmTimeout').value) || 60;
    const max_retries = parseInt(document.getElementById('llmMaxRetries').value) || 3;

    // 预设兜底：base_url / model 为空时用默认值
    if (formatRaw === 'hy') {
        if (!base_url) base_url = HY_BASE_URL;
        if (!model || model === 'gpt-4') model = HY_DEFAULT_MODEL;
    }
    if (formatRaw === 'google') {
        if (!base_url) base_url = GEMINI_BASE_URL;
        if (!model || model === 'gpt-4') model = GEMINI_DEFAULT_MODEL;
    }

    const payload = { api_format: format, timeout, max_retries };
    // CLI 模式不发 model：那是 API 模式遗留的主模型名（回填的是 hy4 之类陈旧值），
    // 发回后端会被写进 .env 让 hy4 复活。实际生效的模型是下面的 cli_model。
    if (format !== 'cli') payload.model = model;
    if (base_url) payload.base_url = base_url;
    if (api_key)  payload.api_key  = api_key;

    // CLI 模式专属字段
    if (format === 'cli') {
        payload.cli_type    = document.getElementById('llmCliType')?.value    || 'claude';
        payload.cli_cmd     = document.getElementById('llmCliCmd')?.value.trim() || _defaultCliCmd(payload.cli_type);
        const issue = _agyConfigIssue(payload.cli_type, payload.cli_cmd);
        if (issue) { showToast(issue, 'error'); return; }
        payload.cli_model   = _getCliModelValue();
        payload.cli_timeout = parseInt(document.getElementById('llmCliTimeout')?.value) || 120;
    }

    // 保存 Pexels API Key
    const pexelsKey = document.getElementById('pexelsApiKey')?.value.trim();
    if (pexelsKey) payload.pexels_api_key = pexelsKey;

    // 同时保存 LightAI 配置
    const lightaiKey     = document.getElementById('lightaiApiKey').value.trim();
    const lightaiBase    = document.getElementById('lightaiBaseUrl').value.trim();
    const lightaiEngine  = document.getElementById('lightaiEngine').value;
    const lightaiTimeout = parseInt(document.getElementById('lightaiTimeout').value) || 300;
    if (lightaiKey || lightaiBase) {
        payload.lightai_api_key    = lightaiKey || undefined;
        payload.lightai_api_base   = lightaiBase || undefined;
        payload.lightai_engine     = lightaiEngine;
        payload.lightai_timeout    = lightaiTimeout;
    }

    try {
        await api('/llm/config', { method: 'POST', body: payload });
        // 生视频配置走独立端点（系统公共层 cloud_video/），与 /llm/config 分开保存
        await saveVideoConfig();
        showToast('配置已保存', 'success');
        closeModal('llmConfigModal');
        await checkLLMStatus();
    } catch (e) {
        showToast(`保存失败: ${e.message}`, 'error');
    }
}

// ==================== Agent 级 LLM 配置 ====================

let _agentLlmModalAgent = '';       // 当前正在配置的 agent_type
let _agentLlmModalData = null;      // /api/llm/agents 响应缓存

const _AGENT_LLM_CLI_LABELS = {
    'claude': 'Claude Code（claude）',
    'claude-internal': 'Claude 内网版（claude-internal）',
    'tclaude': 'TClaude 内网版（tclaude）',
    'gemini-internal': 'Gemini 内网版（gemini-internal）',
    'codebuddy': 'CodeBuddy（codebuddy）',
    'cursor': 'Cursor Agent（agent）',
    'agy': 'Antigravity CLI（agy）',
    'custom': '自定义（stdin 传入）',
};

/** 打开某 Agent 的模型配置弹窗（头像点击 / 列表按钮入口） */
async function showAgentLlmConfigModal(agentType) {
    const controls = createRenderActions();
    agentType = agentType || 'ChatAssistant';
    _agentLlmModalAgent = agentType;
    document.getElementById('agentLlmConfigModal')?.remove();

    let agents = [];
    try {
        const data = await api('/llm/agents');
        agents = data.agents || [];
        _agentLlmModalData = data;
        _absorbAgentLlmCache(data);   // 顺带刷新头像用的 ChatAssistant 覆盖缓存
    } catch (e) {
        showToast(`加载 Agent 配置失败: ${e.message}`, 'error');
        return;
    }
    const agent = agents.find(a => a.agent_type === agentType) || {};
    const eff = agent.effective || {};
    const hasOverride = !!agent.has_override;
    const staleAgy = eff.cli_type === 'agy' && _isOtherCliForAgy(eff.cli_cmd, _agentLlmModalData.cli_default_cmds);

    const cliOptions = Object.keys(_AGENT_LLM_CLI_LABELS).map(t =>
        `<option value="${t}"${t === (eff.cli_type || '') ? ' selected' : ''}>${_AGENT_LLM_CLI_LABELS[t]}</option>`
    ).join('');

    const overlay = document.createElement('div');
    overlay.className = 'modal-overlay active';   // .modal-overlay 默认 opacity:0，必须带 active
    overlay.id = 'agentLlmConfigModal';
    overlay.style.display = 'flex';
    overlay.addEventListener('click', event => { if (event.target === overlay) closeAgentLlmConfigModal(); });
    controls.mount(overlay, `
        <div class="modal" style="max-width:560px;width:92vw;">
            <div class="modal-header">
                <h3>🤖 模型配置 · ${escHtml(agentType)}</h3>
                <button class="btn-icon" ${controls.click(() => closeAgentLlmConfigModal())}>&times;</button>
            </div>
            <div style="padding:16px 20px;max-height:72vh;overflow-y:auto;">
                <label style="display:flex;align-items:center;gap:8px;margin-bottom:14px;cursor:pointer;">
                    <input type="checkbox" id="agentLlmInherit" ${hasOverride ? '' : 'checked'} ${controls.change(() => _agentLlmToggleInherit())}>
                    <span style="font-size:13px;">继承全局配置（不勾选则用下方自定义配置）</span>
                </label>
                <div id="agentLlmFields">
                    <div class="form-group">
                        <label>接入方式</label>
                        <select id="agentLlmApiFormat" ${controls.change((_event, node) => _agentLlmFormatChange(node.value))}>
                            <option value="anthropic">API 模式（Anthropic）</option>
                            <option value="openai">API 模式（OpenAI 兼容）</option>
                            <option value="cli">CLI 模式（本地命令行工具）</option>
                        </select>
                    </div>
                    <div id="agentLlmApiFields">
                        <div class="form-group"><label>API Base URL</label>
                            <input type="text" id="agentLlmBaseUrl" value="${escHtml(eff.base_url || '')}" placeholder="https://..."></div>
                        <div class="form-group"><label>API Key</label>
                            <input type="password" id="agentLlmApiKey" placeholder="${hasOverride ? '已设置，留空保持不变' : '继承全局'}"></div>
                        <div class="form-group"><label>模型</label>
                            <input type="text" id="agentLlmModel" value="${escHtml(eff.model || '')}" placeholder="gpt-4 / claude-sonnet-4"></div>
                    </div>
                    <div id="agentLlmCliFields" style="display:none;">
                        <div class="form-group"><label>CLI 工具类型</label>
                            <select id="agentLlmCliType" ${controls.change((_event, node) => _agentLlmChangeCliType(node.value))}>${cliOptions}</select></div>
                        <div class="form-group"><label>CLI 可执行路径</label>
                            <input type="text" id="agentLlmCliCmd" value="${escHtml(staleAgy ? 'agy' : eff.cli_cmd || '')}" placeholder="命令名称或完整路径"></div>
                        <div class="form-group"><label>CLI 模型</label>
                            <input type="text" id="agentLlmCliModel" list="agentLlmCliModelDatalist" value="${escHtml(staleAgy ? '' : eff.cli_model || '')}" placeholder="留空继承全局模型">
                            <datalist id="agentLlmCliModelDatalist"></datalist>
                        </div>
                        <div class="form-group"><label>无输出超时（秒）</label>
                            <input type="number" id="agentLlmCliTimeout" value="${eff.cli_timeout || ''}" placeholder="1800"
                                   title="CLI 连续这么久没有任何输出才判卡死；模型慢但在正常输出时不受限"></div>
                    </div>
                </div>
                <div style="display:flex;gap:10px;justify-content:flex-end;margin-top:16px;">
                    ${hasOverride ? `<button class="btn" ${controls.click(() => resetAgentLlmConfig())} style="color:var(--danger);">恢复继承</button>` : ''}
                    <button class="btn" ${controls.click(() => closeAgentLlmConfigModal())}>取消</button>
                    <button class="btn btn-primary" ${controls.click(() => saveAgentLlmConfig())}>保存</button>
                </div>
            </div>
        </div>`);
    document.body.appendChild(overlay);
    // 初始化显示状态
    const fmt = eff.api_format || 'anthropic';
    const fmtEl = document.getElementById('agentLlmApiFormat');
    if (fmtEl) fmtEl.value = fmt;
    _agentLlmFillCliModelDatalist(eff.cli_type || 'claude');
    _agentLlmFormatChange(fmt);
    _agentLlmToggleInherit();
}

function _agentLlmChangeCliType(cliType) {
    const cmd = document.getElementById('agentLlmCliCmd');
    const model = document.getElementById('agentLlmCliModel');
    if (cmd) cmd.value = _defaultCliCmd(cliType, _agentLlmModalData?.cli_default_cmds);
    if (model) model.value = '';
    _agentLlmFillCliModelDatalist(cliType);
}

function _agentLlmFillCliModelDatalist(cliType) {
    const dl = document.getElementById('agentLlmCliModelDatalist');
    if (!dl) return;
    const model = document.getElementById('agentLlmCliModel');
    if (model) model.placeholder = cliType === 'agy' && _agentLlmModalData?.global?.cli_type !== 'agy'
        ? '留空使用 agy 默认模型' : '留空继承全局模型';
    const opts = (_agentLlmModalData && _agentLlmModalData.cli_model_options && _agentLlmModalData.cli_model_options[cliType])
        || modelSettingsState.cliModelOptions[cliType] || [];
    dl.innerHTML = opts.map(m => `<option value="${escHtml(m)}"></option>`).join('');
}

function closeAgentLlmConfigModal() {
    document.getElementById('agentLlmConfigModal')?.remove();
    _agentLlmModalAgent = '';
}

/** 继承开关：勾选继承则禁用字段 */
function _agentLlmToggleInherit() {
    const inherit = document.getElementById('agentLlmInherit')?.checked;
    const fields = document.getElementById('agentLlmFields');
    if (!fields) return;
    fields.style.opacity = inherit ? '0.45' : '1';
    fields.style.pointerEvents = inherit ? 'none' : '';
}

/** 接入方式切换：显示 API 字段 or CLI 字段 */
function _agentLlmFormatChange(fmt) {
    const api = document.getElementById('agentLlmApiFields');
    const cli = document.getElementById('agentLlmCliFields');
    if (api) api.style.display = fmt === 'cli' ? 'none' : '';
    if (cli) cli.style.display = fmt === 'cli' ? '' : 'none';
}

async function saveAgentLlmConfig() {
    const agent = _agentLlmModalAgent;
    if (!agent) return;
    const inherit = document.getElementById('agentLlmInherit')?.checked;
    if (inherit) {
        // 继承 = 删除覆盖
        try {
            await api(`/llm/agents/${encodeURIComponent(agent)}/config`, { method: 'DELETE' });
            showToast(`${agent} 已恢复继承全局配置`, 'success');
            closeAgentLlmConfigModal();
            await checkLLMStatus();
        } catch (e) { showToast(`保存失败: ${e.message}`, 'error'); }
        return;
    }

    const fmt = document.getElementById('agentLlmApiFormat')?.value || 'anthropic';
    const payload = { api_format: fmt };
    if (fmt === 'cli') {
        payload.cli_type   = document.getElementById('agentLlmCliType')?.value || 'claude';
        payload.cli_cmd    = document.getElementById('agentLlmCliCmd')?.value.trim() || '';
        const issue = _agyConfigIssue(payload.cli_type, payload.cli_cmd, _agentLlmModalData?.cli_default_cmds);
        if (issue) { showToast(issue, 'error'); return; }
        payload.cli_model  = document.getElementById('agentLlmCliModel')?.value.trim() || '';
        const tout = document.getElementById('agentLlmCliTimeout')?.value.trim();
        if (tout) payload.cli_timeout = parseInt(tout, 10) || null;
    } else {
        payload.base_url = document.getElementById('agentLlmBaseUrl')?.value.trim() || '';
        payload.api_key  = document.getElementById('agentLlmApiKey')?.value.trim() || '';
        payload.model    = document.getElementById('agentLlmModel')?.value.trim() || '';
    }

    try {
        await api(`/llm/agents/${encodeURIComponent(agent)}/config`, { method: 'POST', body: payload });
        showToast(`${agent} 模型配置已保存`, 'success');
        closeAgentLlmConfigModal();
        await checkLLMStatus();
    } catch (e) { showToast(`保存失败: ${e.message}`, 'error'); }
}

async function resetAgentLlmConfig() {
    const agent = _agentLlmModalAgent;
    if (!agent) return;
    try {
        await api(`/llm/agents/${encodeURIComponent(agent)}/config`, { method: 'DELETE' });
        showToast(`${agent} 已恢复继承全局配置`, 'success');
        closeAgentLlmConfigModal();
        await refreshAgentLlmCache();   // 不走 checkLLMStatus，这里单独刷新头像
    } catch (e) { showToast(`恢复失败: ${e.message}`, 'error'); }
}

/** 列出所有 Agent，选择要独立配置模型的 Agent（全局 LLM 配置弹窗里的次级入口） */
async function openAgentLlmPicker() {
    const controls = createRenderActions();
    document.getElementById('agentLlmPickerModal')?.remove();
    let data;
    try { data = await api('/llm/agents'); }
    catch (e) { showToast(`加载失败: ${e.message}`, 'error'); return; }
    const agents = data.agents || [];

    const overlay = document.createElement('div');
    overlay.className = 'modal-overlay active';   // 同上：默认 opacity:0，必须带 active
    overlay.id = 'agentLlmPickerModal';
    overlay.style.display = 'flex';
    overlay.addEventListener('click', event => { if (event.target === overlay) overlay.remove(); });
    controls.mount(overlay, `
        <div class="modal" style="max-width:440px;width:92vw;">
            <div class="modal-header">
                <h3>🤖 各 Agent 独立模型</h3>
                <button class="btn-icon" ${controls.click(() => document.getElementById('agentLlmPickerModal').remove())}>&times;</button>
            </div>
            <div style="padding:12px 16px;max-height:60vh;overflow-y:auto;">
                <p style="font-size:12px;color:var(--text-muted);margin-bottom:10px;">
                    选择要独立配置模型的 Agent；未配置的 Agent 继承全局配置。
                </p>
                ${agents.map(a => `
                    <div class="agent-model-choice" style="display:flex;align-items:center;gap:8px;padding:8px 10px;border-radius:6px;cursor:pointer;"
                         ${controls.click(() => { document.getElementById('agentLlmPickerModal').remove(); showAgentLlmConfigModal(a.agent_type); })}>
                        <span style="flex:1;font-size:13px;">${escHtml(a.agent_type)}</span>
                        ${a.has_override ? '<span style="font-size:11px;color:var(--primary-light);">已自定义</span>' : '<span style="font-size:11px;color:var(--text-muted);">继承全局</span>'}
                    </div>`).join('')}
            </div>
        </div>`);
    document.body.appendChild(overlay);
}



async function testLightAIConnection() {
    const resultEl = document.getElementById('lightaiTestResult');
    const btn = document.getElementById('lightaiTestBtn');
    const refreshCard = document.getElementById('lightaiRefreshCard');
    if (!resultEl || !btn) return;

    btn.disabled = true; btn.textContent = '测试中...';
    resultEl.style.display = 'none';
    if (refreshCard) refreshCard.style.display = 'none';

    try {
        const testKey  = document.getElementById('lightaiApiKey')?.value.trim() || '';
        const testBase = document.getElementById('lightaiBaseUrl')?.value.trim() || '';
        const data = await requestRaw(`${API}/image-gen/config/test`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ api_key: testKey || undefined, api_base: testBase || undefined }),
        }).then(r => r.json()).then(lightAIConnectionResult);
        resultEl.style.display = 'block';
        const source = testKey ? '当前输入的 Key（尚未保存）' : '已保存的 Key';
        if (data.status === 'ok') {
            resultEl.style.background = 'rgba(52,211,153,0.1)';
            resultEl.style.color = 'var(--success)';
            resultEl.textContent = `✅ ${source}：${data.message}`;
            if (refreshCard) refreshCard.style.display = 'none';
        } else if (['not_configured', 'rate_limited', 'unverified'].includes(data.status)) {
            resultEl.style.background = 'rgba(251,191,36,0.1)';
            resultEl.style.color = 'var(--warning)';
            resultEl.textContent = `⚠️ ${source}：${data.message}`;
        } else {
            resultEl.style.background = 'rgba(255,90,90,0.1)';
            resultEl.style.color = 'var(--error)';
            resultEl.textContent = `❌ ${source}：${data.message}`;
            if (refreshCard && data.status === 'auth_rejected') {
                refreshCard.style.display = 'block';
                // 读取已配置的社区 URL 回填
                requestRaw(`${API}/image-gen/config/refresh-key/urls`)
                    .then(r => r.json())
                    .then(d => {
                        const inp = document.getElementById('lightaiCommunityUrl');
                        if (inp && d.urls && d.urls.length > 0) inp.value = d.urls[0];
                    }).catch(() => {});
            }
        }
    } catch (e) {
        resultEl.style.display = 'block';
        resultEl.style.color = 'var(--error)';
        resultEl.textContent = `❌ 请求失败: ${e.message}`;
    } finally {
        btn.disabled = false; btn.textContent = '🖼️ 测试 LightAI';
        // 「生视频」的 LightAI 页是另一个元素，同一份结果同步显示过去
        const mirror = document.getElementById('videoLightaiTestResult');
        if (mirror) {
            mirror.style.display = resultEl.style.display;
            mirror.style.background = resultEl.style.background;
            mirror.style.color = resultEl.style.color;
            mirror.textContent = resultEl.textContent;
        }
    }
}

async function refreshLightAIKey() {
    const btn = document.getElementById('lightaiRefreshBtn');
    const consoleEl = document.getElementById('lightaiRefreshConsole');
    const pre = document.getElementById('lightaiRefreshPre');
    const resultEl = document.getElementById('lightaiTestResult');
    if (!btn || !pre) return;

    btn.disabled = true; btn.textContent = '刷新中...';
    pre.textContent = '';
    if (consoleEl) consoleEl.style.display = 'block';

    const communityUrl = document.getElementById('lightaiCommunityUrl')?.value.trim() || '';
    try {
        const resp = await requestRaw(`${API}/image-gen/config/refresh-key`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ community_url: communityUrl }),
        });
        const reader = resp.body.getReader();
        const dec = new TextDecoder();
        let buf = '';
        while (true) {
            const { done, value } = await reader.read();
            if (done) break;
            buf += dec.decode(value, { stream: true });
            const parts = buf.split('\n\n');
            buf = parts.pop();
            for (const part of parts) {
                const line = part.replace(/^data: /, '').trim();
                if (!line) continue;
                try {
                    const ev = JSON.parse(line);
                    if (ev.type === 'line' && ev.text) {
                        pre.textContent += ev.text + '\n';
                        consoleEl.scrollTop = consoleEl.scrollHeight;
                    } else if (ev.type === 'done') {
                        // 配置已在服务端更新；丢弃旧的未保存输入。
                        resetLightAIKeyField(true);
                        pre.textContent += '\n✅ Key 已刷新并更新到配置\n';
                        consoleEl.scrollTop = consoleEl.scrollHeight;
                        if (resultEl) {
                            resultEl.style.display = 'block';
                            resultEl.style.background = 'rgba(52,211,153,0.1)';
                            resultEl.style.color = 'var(--success)';
                            resultEl.textContent = '✅ API Key 已自动刷新';
                        }
                        document.getElementById('lightaiRefreshCard').style.display = 'none';
                    } else if (ev.type === 'error') {
                        pre.textContent += `\n❌ ${ev.text}\n`;
                        consoleEl.scrollTop = consoleEl.scrollHeight;
                    }
                } catch {}
            }
        }
    } catch (e) {
        pre.textContent += `\n❌ 请求失败: ${e.message}\n`;
    } finally {
        btn.disabled = false; btn.textContent = '🔄 自动刷新 API Key';
    }
}


async function testLLMConnection() {
    const resultEl = document.getElementById('llmTestResult');
    const testBtn  = document.getElementById('llmTestBtn');
    if (!resultEl || !testBtn) return;

    const format = document.getElementById('llmApiFormat')?.value || 'anthropic';

    // —— CLI 模式 ——
    if (format === 'cli') {
        const cliType = document.getElementById('llmCliType')?.value || 'claude';
        const cliCmd = document.getElementById('llmCliCmd')?.value.trim() || _defaultCliCmd(cliType);
        const issue = _agyConfigIssue(cliType, cliCmd);
        if (issue || !cliCmd) {
            resultEl.style.display = 'block';
            resultEl.style.background = 'rgba(255,90,90,0.1)';
            resultEl.style.color = 'var(--error)';
            resultEl.textContent = issue || '请先填写 CLI 可执行路径';
            return;
        }
        testBtn.textContent = '⏳ 测试中...';
        testBtn.disabled = true;
        resultEl.style.display = 'block';
        resultEl.style.background = 'var(--bg-elevated)';
        resultEl.style.color = 'var(--text-muted)';
        resultEl.textContent = `正在检测 ${cliCmd} ...`;

        try {
            const data = await api('/llm/test', { method: 'POST',
                body: { api_format: 'cli', cli_type: cliType, cli_cmd: cliCmd } });
            if (data.cli_type !== cliType || data.cli_cmd !== cliCmd) {
                throw new Error('后端未确认本次选择的 CLI，请重启 ADS 后端后刷新页面。');
            }
            const currentType = document.getElementById('llmCliType')?.value;
            const currentCmd = document.getElementById('llmCliCmd')?.value.trim() || _defaultCliCmd(currentType);
            if (currentType !== cliType || currentCmd !== cliCmd) { resultEl.style.display = 'none'; return; }
            if (data.status === 'ok') {
                resultEl.style.background = 'rgba(52,211,153,0.1)';
                resultEl.style.color = 'var(--success)';
                resultEl.textContent = `✅ ${data.message}${data.response ? '  ' + data.response : ''}`;
            } else {
                resultEl.style.background = 'rgba(255,90,90,0.1)';
                resultEl.style.color = 'var(--error)';
                resultEl.textContent = `❌ ${data.message || '检测失败'}`;
            }
        } catch (e) {
            resultEl.style.background = 'rgba(255,90,90,0.1)';
            resultEl.style.color = 'var(--error)';
            resultEl.textContent = `❌ 请求失败: ${e.message}`;
        } finally {
            testBtn.textContent = '🔗 测试 LLM 连接';
            testBtn.disabled = false;
        }
        return;
    }

    // —— API 模式 ——
    const base_url = document.getElementById('llmBaseUrl').value.trim();
    const api_key  = document.getElementById('llmApiKey').value.trim();
    const model    = document.getElementById('llmModel').value.trim();

    if (!base_url) {
        resultEl.style.display = 'block';
        resultEl.style.background = 'rgba(255,90,90,0.1)';
        resultEl.style.color = 'var(--error)';
        resultEl.textContent = '请先填写 API Base URL';
        return;
    }

    // 先把配置保存到后端（这样测试用的是最新的值）
    const apiFormat = (format === 'hy' || format === 'google') ? 'openai' : format;
    const fallbackModel = format === 'hy' ? HY_DEFAULT_MODEL
                        : format === 'google' ? GEMINI_DEFAULT_MODEL : 'gpt-4';
    const payload = { api_format: apiFormat, base_url, model: model || fallbackModel };
    if (api_key) payload.api_key = api_key;
    try { await api('/llm/config', { method: 'POST', body: payload }); } catch {}

    testBtn.textContent = '⏳ 测试中...';
    testBtn.disabled = true;
    resultEl.style.display = 'block';
    resultEl.style.background = 'var(--bg-elevated)';
    resultEl.style.color = 'var(--text-muted)';
    resultEl.textContent = '正在连接 LLM 服务...';

    try {
        const data = await api('/llm/test', { method: 'POST' });
        if (data.status === 'ok') {
            resultEl.style.background = 'rgba(52,211,153,0.1)';
            resultEl.style.color = 'var(--success)';
            resultEl.textContent = `✅ 连接成功！${data.response ? ' 响应: ' + data.response : ''}`;
        } else if (data.status === 'not_configured') {
            resultEl.style.background = 'rgba(251,191,36,0.1)';
            resultEl.style.color = 'var(--warning)';
            resultEl.textContent = '⚠️ LLM 未配置，请填写 API Key';
        } else {
            resultEl.style.background = 'rgba(255,90,90,0.1)';
            resultEl.style.color = 'var(--error)';
            resultEl.textContent = `❌ 连接失败: ${data.message || '未知错误'}`;
        }
    } catch (e) {
        resultEl.style.background = 'rgba(255,90,90,0.1)';
        resultEl.style.color = 'var(--error)';
        resultEl.textContent = `❌ 请求失败: ${e.message}`;
    } finally {
        testBtn.textContent = '🔗 测试 LLM 连接';
        testBtn.disabled = false;
    }
}

function togglePasswordVisibility(inputId, btn) {
    const input = document.getElementById(inputId);
    if (input.type === 'password') {
        input.type = 'text';
        btn.textContent = '🔒';
    } else {
        input.type = 'password';
        btn.textContent = '👁';
    }
}

export {
    _CLI_ICONS,
    _buildAssistantAvatar,
    _msgLlmMeta,
    checkLLMStatus,
    onCLITypeChange,
    onLLMFormatChange,
    openAgentLlmPicker,
    refreshCliModels,
    refreshLightAIKey,
    saveLLMConfig,
    showAgentLlmConfigModal,
    showLLMConfigModal,
    switchAICfgTab,
    testLLMConnection,
    testLightAIConnection,
    testVideoConnection,
    togglePasswordVisibility,
};
