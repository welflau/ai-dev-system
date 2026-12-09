import { appendLogEntry, showToast } from '../agents.js';
import { onAutomationTaskFinished, onAutomationTaskStarted } from '../automation.js';
import { loadChatHistory } from '../chat-sessions.js';
import { loadBugs, loadCICD, loadDeliveryPage } from '../delivery.js';
import { registerProjectEvent } from '../sse.js';
import { projectState } from '../state.js';

export function initEventsDelivery() {
    registerProjectEvent('automation_task_started', (e) => {
        try {
            const data = JSON.parse(e.data);
            onAutomationTaskStarted(data);
        } catch {}
    });
    registerProjectEvent('automation_task_finished', (e) => {
        try {
            const data = JSON.parse(e.data);
            onAutomationTaskFinished(data);
        } catch {}
    });
    registerProjectEvent('ci_build_started', (e) => {
        const data = JSON.parse(e.data);
        console.log('[SSE] ci_build_started:', data);
        const labels = {develop_build: 'Develop 构建', master_build: 'Master 构建', deploy: '部署'};
        const msg = `${labels[data.build_type] || data.build_type} 已开始`;
        showToast(msg, 'info');
        appendLogEntry({id: 'ci-' + Date.now(), agent_type: 'CI/CD', action: data.build_type, detail: JSON.stringify({message: msg}), level: 'info', created_at: new Date().toISOString()});
        if (document.getElementById('tab-cicd')?.classList.contains('active')) loadCICD();
    });
    registerProjectEvent('ci_build_completed', (e) => {
        const data = JSON.parse(e.data);
        const ok = data.status === 'success';
        const label = data.build_type || 'build';
        const msg = `${ok ? '✅' : '❌'} ${label} ${ok ? '成功' : '失败'}`;
        showToast(msg, ok ? 'success' : 'error');
        appendLogEntry({id: 'ci-' + Date.now(), agent_type: 'CI/CD', action: data.build_type,
            detail: JSON.stringify({message: msg}), level: ok ? 'info' : 'error',
            created_at: new Date().toISOString()});
        // v0.19.x 实时刷新 Pipeline 卡片（UE 和 Web 都需要）
        if (document.getElementById('tab-cicd')?.classList.contains('active')) loadDeliveryPage();
        // 截图成功时刷新聊天拿截图消息
        if (ok && data.build_type === 'take_screenshot') {
            if (typeof loadChatHistory === 'function' && projectState.currentProjectId) setTimeout(loadChatHistory, 800);
        }
    });
    registerProjectEvent('ci_build_failed', (e) => {
        const data = JSON.parse(e.data);
        const label = data.build_type || 'build';
        const msg = `❌ ${label} 失败: ${data.error_message || ''}`;
        showToast(msg, 'error');
        appendLogEntry({id: 'ci-' + Date.now(), agent_type: 'CI/CD', action: data.build_type,
            detail: JSON.stringify({message: msg}), level: 'error',
            created_at: new Date().toISOString()});
        // 刷新 Pipeline 卡片 + 加载最新聊天（诊断卡）
        if (document.getElementById('tab-cicd')?.classList.contains('active')) loadDeliveryPage();
        if (typeof loadChatHistory === 'function' && projectState.currentProjectId) setTimeout(loadChatHistory, 1500);
    });
    registerProjectEvent('ci_branch_merged', (e) => {
        const data = JSON.parse(e.data);
        console.log('[SSE] ci_branch_merged:', data);
        showToast(`🔀 ${data.source} → ${data.target} 合并成功`, 'success');
    });
    registerProjectEvent('bug_created', (e) => {
        const data = JSON.parse(e.data);
        if (document.getElementById('tab-bugs')?.classList.contains('active')) loadBugs();
    });
    registerProjectEvent('bug_status_changed', (e) => {
        const data = JSON.parse(e.data);
        const statusLabels = { open:'待处理', in_dev:'修复中', in_test:'测试中', fixed:'已修复' };
        const label = statusLabels[data.status] || data.status;
        // 更新卡片状态（不重新渲染整个列表，避免闪烁）
        const card = document.querySelector(`.bug-card[data-bug-id="${data.bug_id}"]`);
        if (card) {
            const badge = card.querySelector('.bug-status-badge');
            const statusColors = { open:'var(--danger, var(--ads-c-ea4a5a))', in_dev:'var(--warning)', in_test:'var(--primary)', fixed:'var(--success)' };
            const color = statusColors[data.status] || 'var(--text-muted)';
            if (badge) {
                badge.textContent = label;
                badge.style.cssText = `background:${color}20;color:${color};border:1px solid ${color}40;`;
            }
        } else if (document.getElementById('tab-bugs')?.classList.contains('active')) {
            loadBugs();
        }
        appendLogEntry({
            agent_type: 'System',
            action: 'bug_status',
            detail: JSON.stringify({ message: `BUG 状态变更 → ${label}${data.reason ? '：' + data.reason : ''}` }),
            level: 'info',
            created_at: new Date().toISOString(),
        });
    });
    registerProjectEvent('bug_fixed', (e) => {
        const data = JSON.parse(e.data);
        showToast(`✅ BUG「${data.title || data.bug_id}」修复完成${data.version_id ? '，已并入版本' : ''}`, 'success');
        if (document.getElementById('tab-bugs')?.classList.contains('active')) loadBugs();
    });
}
