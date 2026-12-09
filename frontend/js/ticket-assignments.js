import { uiNode } from './dom/list-controls.js';

const states = {
    blocked: '阻塞', waiting: '待确认', running: '执行中', done: '已完成',
    past_blocked: '曾阻塞', past_review: '曾送审', ended: '已结束',
};
const titles = {
    skill_director_batch_gen: '批量生成视频片段', skill_director_clip_trial: '试生成片段',
    skill_director_brief: '视频简报', skill_director_script: '讲稿与分镜',
    skill_director_visual: '人物与音色', skill_director_prompts: '分镜提示词',
};
const preferences = new Map();

export function attachTicketAssignments(panel, msg, ticketId, locate) {
    const seen = new Set();
    const items = (msg.assignments || []).filter(a => {
        if (!a.log_id || a.ticket_id !== ticketId || seen.has(a.log_id) || !Object.hasOwn(states, a.state)) return false;
        seen.add(a.log_id); return true;
    }).sort((a,b) => Object.keys(states).indexOf(a.state) - Object.keys(states).indexOf(b.state));
    if (!items.length) return;
    const key = JSON.stringify([ticketId, msg.id, ...seen]);
    const pref = preferences.get(key) || {};
    const save = () => {
        preferences.set(key, pref);
        if (preferences.size > 500) preferences.delete(preferences.keys().next().value);
    };
    const counts = items.reduce((s,a) => ({...s, [a.state]:(s[a.state] || 0)+1}), {});
    const badge = (state, cls) => uiNode('span', cls+' ta-'+state, counts[state]+' '+states[state]);
    const warn = ['blocked','waiting'].filter(st => counts[st]);
    const head = panel.querySelector('.ctp-header');
    const detail = uiNode('details','ticket-assignments');
    const summary = uiNode('summary','ta-summary');
    summary.append(uiNode('strong','','任务分工'), uiNode('span','ta-count',items.length+' 步'));
    const pills = uiNode('span','ta-pills');
    Object.keys(counts).forEach(st => pills.append(badge(st,'ta-badge')));
    summary.append(pills,uiNode('span','ta-chevron','›')); detail.append(summary);
    for (const a of items) {
        const line = uiNode('div','ta-step');
        const title = uiNode('strong','ta-title',titles[a.action] || a.action); title.title=a.action;
        line.append(title);
        if (items.length > 1) line.append(uiNode('span','ta-badge ta-'+a.state,states[a.state]));
        const source = uiNode('div','ta-source');
        const btn = uiNode('button','ta-jump','↑ 定位接单');btn.type='button';
        btn.addEventListener('click',()=>locate(btn,a));
        source.append(uiNode('span','','系统派单 →'),uiNode('span','ta-agent',a.agent),btn);
        line.append(source); detail.append(line);
    }
    panel.querySelector('.ctp-body').append(detail);
    if (warn.length) {
        const alert = uiNode('span','ta-alert'); warn.forEach(st => alert.append(badge(st,'ta-badge')));
        head.insertBefore(alert,head.querySelector('.ctp-toggle'));
    }
    panel.classList.toggle('ctp-expanded',pref.outer ?? !!warn.length);
    detail.open = pref.inner ?? !!warn.length;
    detail.addEventListener('toggle',()=>{pref.inner=detail.open;save()});
    head.setAttribute('aria-expanded',String(panel.classList.contains('ctp-expanded')));
    // The existing header action is delegated to the panel. Read its new state after it runs.
    panel.addEventListener('click', event => {
        if (!head.contains(event.target)) return;
        pref.outer = head.getAttribute('aria-expanded') === 'true';
        save();
    });
}
