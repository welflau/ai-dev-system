import { api } from './api.js';
import { showFileDiff } from './delivery.js';
import { createRenderActions } from './dom/list-controls.js';
import { escapeHtml } from './dom/text.js';
import { projectState } from './state.js';
import { switchTab } from './navigation.js';
import { closeDrawer } from './ticket-artifacts.js';
import { renderCommitDiff } from './workspace-files.js';

// 复用工单时间轴里的原始事件：点击某条只看那一次，点顶部节点看最近一次。
const phases = ['propose', 'apply', 'verify', 'archive'];
const names = {propose:'提案', apply:'实施', verify:'规范校验', archive:'归档'};
const fromStage = {proposed:'propose', applied:'apply', verified:'verify', archived:'archive'};
const outcomes = {
    openspec_propose_started:'提案已启动', openspec_artifact:'已记录提案文件',
    openspec_propose:'提案完成', openspec_propose_partial:'提案部分完成', openspec_propose_failed:'提案失败',
    openspec_apply_started:'实施已启动', openspec_apply:'实施完成', openspec_apply_partial:'实施部分完成',
    openspec_apply_failed:'实施失败', openspec_verify:'规范校验通过', openspec_verify_failed:'规范校验失败',
    openspec_archive:'已归档',
};
const sessions = new WeakMap();
const h = value => escapeHtml(String(value ?? ''));
const note = value => '<p class="spec-note">'+h(value)+'</p>';
const pre = value => '<pre class="spec-output">'+h(value)+'</pre>';
const labels = {proposal:'Proposal · 提案', specs:'Specs · 规范', design:'Design · 设计', tasks:'Tasks · 任务'};

export function specPhase(action) {
    if (!Object.hasOwn(outcomes, action)) return '';
    return action === 'openspec_artifact' ? 'propose' : action.split('_')[1];
}
export function specStampLabel(stage, action) {
    if (stage==='archived') return '已归档';
    return outcomes[action] || ({proposed:'提案记录', applied:'实施记录', verified:'校验通过', archived:'已归档'})[stage] || '';
}
// 正文来自项目仓库；保留 Markdown 的排版，不允许文件里的 HTML 属性触发页面操作。
function documentHtml(content) {
    if (!window.marked) return pre(content);
    const template=document.createElement('template');
    template.innerHTML=window.marked.parse(String(content ?? ''));
    const allowed=new Set('p br hr h1 h2 h3 h4 h5 h6 ul ol li pre code strong em del blockquote table thead tbody tr th td'.split(' '));
    function clean(node) {
        if (node.nodeType===3) return h(node.textContent);
        if (node.nodeType!==1) return '';
        const tag=node.localName;
        if (tag==='input' && node.type==='checkbox') return node.checked?'☑ ':'☐ ';
        if (['script','style','svg','iframe','template'].includes(tag)) return '';
        const children=Array.from(node.childNodes,clean).join('');
        if (!allowed.has(tag)) return children;
        return tag==='br'||tag==='hr'?'<'+tag+'>':'<'+tag+'>'+children+'</'+tag+'>';
    }
    return '<div class="openspec-md">'+Array.from(template.content.childNodes,clean).join('')+'</div>';
}
function eventDetail(log) {
    if (log?._detail && typeof log._detail === 'object') return log._detail;
    try { return JSON.parse(log?.detail || '{}') || {}; } catch { return {}; }
}
function current(tid) {
    const panel = document.getElementById('openspecPanel');
    const s = panel && sessions.get(panel);
    return s && s.tid === tid && s.pid === projectState.currentProjectId ? s : null;
}
function latest(s, phase) {
    return s.recent.get(phase);
}
function validFile(path) {
    return typeof path === 'string' && path.length > 0 && !/^[\\/]|^[A-Za-z]:|[\x00-\x1f]/.test(path) &&
        !path.split(/[\\/]/).some(p => p === '..' || p === '.git');
}
function tasksIn(content) {
    let fence = '', done = 0, total = 0;
    for (const line of String(content || '').split(/\r?\n/)) {
        const delimiter = line.trimStart().match(/^(?:`{3,}|~{3,})/)?.[0];
        if (delimiter && (!fence || (delimiter[0]===fence[0] && delimiter.length>=fence.length))) {
            fence = fence ? '' : delimiter; continue;
        }
        const m = !fence && /^\s*(?:[-*+]|\d+[.)])\s+\[([ xX])\](?:\s|$)/.exec(line);
        if (m) { total++; if (m[1].trim()) done++; }
    }
    return {done, total};
}
function filesAt(s, phase) {
    if (phase === 'archive') return s.data.archives || [];
    const active = s.data.files || {};
    if (Object.keys(active).length) return [{path:'当前工作目录', files:active}];
    return s.data.archives || [];
}
function locateInCanvas(s,view,key,expanded=[]) {
    if (current(s.tid)!==s) return;
    closeDrawer({persistRight:false});
    switchTab('canvas',{pid:s.pid,tid:s.tid,scope:s.tid,view,key,expanded});
}
function fileTabs(s, sources, phase) {
    const c = createRenderActions();
    const tabs = s.panel.querySelector('#openspecTabs'), body = s.panel.querySelector('#openspecContent');
    const entries = [];
    for (const source of sources) {
        const rank = key => Object.hasOwn(labels,key) ? Object.keys(labels).indexOf(key) : 4;
        const files = Object.entries(source.files || {}).sort(([a],[b]) => rank(a)-rank(b));
        for (const [key, doc] of files) {
            if (phase==='apply' && key!=='tasks') continue;
            entries.push({key:source.path+'/'+key, title:(sources.length>1?source.path+' / ':'')+(labels[key] || doc.path || key),
                doc, source:source.path});
        }
    }
    if (phase==='propose' && s.history.length) entries.push({key:'history', title:'历史 ('+s.history.length+')'});
    const selected = entries.find(x=>x.key===s.file) || entries[0];
    s.file = selected?.key || '';
    c.mount(tabs,entries.map(e=>'<button type="button" class="openspec-tab '+(e===selected?'active':'')+'" aria-pressed="'+(e===selected)+'" '+
        c.click(()=>{s.file=e.key;fileTabs(s,sources,phase);})+'>'+h(e.title)+'</button>').join(''));
    if (!selected) { body.replaceChildren(); return; }
    if (selected.key==='history') {
        const historyControls=createRenderActions();
        historyControls.mount(body,s.history.map(v=>'<details><summary>v'+h(v.version)+' · '+h(v.change_summary || '规范快照')+
            '</summary><button type="button" class="btn-text-sm" '+historyControls.click(()=>locateInCanvas(s,'versions','spec:'+v.version))+
            '>定位到画布</button>'+pre(v.content || '该版本没有保存正文')+'</details>').join(''));
    } else {
        body.innerHTML=note(selected.source+' / '+(selected.doc.path || selected.title))+
            documentHtml(selected.doc.content)+(selected.doc.truncated ? note('文件过大，仅显示前 512 KiB。') : '');
    }
}
function render(s) {
    if (current(s.tid)!==s) return;
    const c = createRenderActions();
    const recorded = !!(s.stage || s.recent.size || Object.keys(s.data.files || {}).length || s.data.archives?.length || s.history.length);
    const visible = !!(s.enabled || recorded || s.selection || s.loadError);
    s.panel.style.display = visible ? '' : 'none';
    const hint = s.panel.closest('#drawerBody')?.querySelector('.spec-row-hint');
    const notRecorded = s.logsReady && s.ready && s.historyReady && !recorded && !s.timelineError && !s.loadError && !s.historyError;
    if (hint) hint.textContent = notRecorded ? '本单暂无规范记录' : '';
    const scope = s.panel.closest('#drawerBody');
    for (const node of scope?.querySelectorAll('[data-spec-phase]') || []) {
        const key = node.dataset.specPhase, log = latest(s,key);
        const complete = ['openspec_propose','openspec_apply','openspec_verify','openspec_archive'].includes(log?.action)
            || (!log && ((key==='verify' && s.stage==='verified') || (key==='archive' && s.stage==='archived')));
        node.classList.toggle('tlb-done',complete);
        node.classList.toggle('tlb-pending',!complete);
        node.classList.toggle('tlb-active', !complete && !!log);
        node.classList.toggle('spec-warning', /_(failed|partial)$/.test(log?.action || ''));
        node.title = (outcomes[log?.action] || names[key])+' · 查看产物';
    }
    if (!visible) return;
    const phase = s.selection?.phase || fromStage[s.stage] || (s.recent.size ? [...s.recent.keys()].at(-1) : 'propose');
    const log = s.selection?.log || latest(s,phase);
    const d = eventDetail(log);
    const sources = filesAt(s,phase);
    const missing = s.data.location==='repo_unavailable'?'项目工作目录不可用。':'当前工作目录未找到本单规范产物。';
    let info = '';
    if (s.loadError) info += note('规范文件暂时无法读取。');
    if (s.timelineError) info += note('时间轴暂时无法读取，不能判断是否有执行记录。');
    if (!s.ready && !s.loadError) info += note('正在读取规范文件…');
    if (log) info += note((s.selection?.log?'所选事件':'最近事件')+'：'+outcomes[log.action]+(log.created_at?' · '+log.created_at:''));
    else if (notRecorded) info += note('项目已启用 OpenSpec；本单暂无规范记录。');
    else if (s.logsReady && !s.timelineError) info += note('没有找到此阶段的执行事件。');
    if (phase==='propose') {
        if (d.message) info += note(d.message);
        if (Array.isArray(d.outputs)) info += note('当次记录的产物：'+d.outputs.join('、'));
        if (s.ready && !sources.length && !notRecorded) info += note(missing);
        if (s.ready && sources.length) {
            const keys = sources.flatMap(x=>Object.entries(x.files || {}).map(([k,v])=>/^specs\//.test(v.path || '')?'specs':k));
            const absent = Object.keys(labels).filter(k=>!keys.includes(k));
            if (absent.length) info += note('当前可读文件中缺少：'+absent.join('、'));
        }
        if (s.historyError) info += note('规范版本历史暂时无法读取。');
    } else if (phase==='apply') {
        if (d.message) info += note(d.message);
        const task = sources.length===1 && sources[0].files?.tasks;
        if (task) {
            const count=tasksIn(task.content);
            info+=note(count.total?'可读任务清单：已勾选 '+count.done+'/'+count.total+' 项'+(task.truncated?'（摘录）':''):'任务清单没有可计数的勾选项。');
        } else if (s.ready) info+=note(sources.length>1?'有多个归档版本，请分别查看任务清单。':'未找到可读的 tasks.md。');
        if (!sources.length && s.ready && recorded) info+=note(missing);
        const sha = s.commits.get(d.evidence_id);
        if (sha) info+='<button type="button" class="action-link" '+c.click(async (_e,btn)=>{
            const box=btn.nextElementSibling;
            if (!box.hidden) { box.hidden=true; return; }
            box.hidden=false;
            if (box.dataset.loaded) return;
            box.textContent='正在读取提交差异…';
            try {
                const result=await api('/projects/'+encodeURIComponent(s.pid)+'/git/commit/'+sha);
                if (!box.isConnected || current(s.tid)!==s) return;
                const cc=createRenderActions();
                cc.mount(box,renderCommitDiff(result,cc)); box.dataset.loaded='1';
            } catch { if (box.isConnected) box.textContent='无法读取这次提交的差异。'; }
        })+'>查看本次提交 '+h(sha.slice(0,10))+'</button><div class="spec-commit" hidden></div>';
        const files = Array.isArray(d.files)?d.files.filter(validFile):[];
        if (files.length) info+=note('本次事件记录的文件（链接查看工单分支差异）：')+
            '<ul class="spec-files">'+files.map(path=>'<li><button class="action-link" type="button" '+
                c.click(()=>showFileDiff(s.tid,path,path.split(/[\\/]/).pop()))+'>'+h(path)+'</button></li>').join('')+'</ul>'+
            (files.length===40?note('历史事件最多保存 40 个文件名。'):'');
        else if (log) info+=note('此事件未保存改动文件列表。');
    } else if (phase==='verify') {
        if (log && d.rc != null) info+=note('规范校验退出码：'+d.rc);
        if (d.output) info+=note('已保存的校验输出（摘录）')+pre(d.output);
        else if (log || s.stage==='verified') info+=note('该记录没有保存校验输出。');
    } else if (s.ready) {
        info+=note(sources.length?'可读取的本工单归档目录：'+sources.map(x=>x.path).join('、'):'未找到本单可读取的归档快照。');
    }
    if (s.selection?.log && sources.length && phase!=='verify') info+=note('文件正文取自下方标注的目录；不代表这条事件发生时的文件版本。');
    const controls = '<button class="btn-text-sm" type="button" '+c.click(()=>load(s)) +'>重新读取</button>'+
        (log?.id?'<button class="btn-text-sm" type="button" '+c.click(()=>locateInCanvas(s,'flow','event:'+log.id,['stage:'+(log._stage||'@other')]))+'>定位到画布</button>':'');
    c.mount(s.panel.querySelector('.spec-evidence'),'<strong>'+names[phase]+' · 阶段产物</strong> '+controls+info);
    s.panel.querySelector('#openspecStageBadge').textContent = outcomes[log?.action] || '';
    fileTabs(s,phase==='verify'?[]:sources,phase);
}
async function load(s) {
    const generation=++s.generation;
    const valid=()=>current(s.tid)===s && generation===s.generation;
    s.loadError=false; s.historyError=false; s.historyReady=false;
    const base='/projects/'+encodeURIComponent(s.pid)+'/openspec/ticket/'+encodeURIComponent(s.tid);
    try {
        const data=await api(base+'/specs');
        if (!valid()) return;
        s.data=data; s.stage=data.openspec_stage || s.stage; s.ready=true;
    } catch {
        if (!valid()) return;
        s.data={}; s.ready=false; s.loadError=true;
    }
    render(s);
    try {
        const history=await api(base+'/spec-versions');
        if (!valid()) return;
        s.history=Array.isArray(history.versions)?history.versions:[];
    } catch { if (!valid()) return; s.historyError=true; }
    s.historyReady=true;
    render(s);
}
export function loadTicketSpec(tid) {
    const panel=document.getElementById('openspecPanel');
    if (!panel || !projectState.currentProjectId || panel.dataset.ticket!==tid) return;
    const s={panel,tid,pid:projectState.currentProjectId,enabled:panel.dataset.enabled==='true',
        stage:panel.dataset.stage,data:{},history:[],recent:new Map(),commits:new Map(),ready:false,logsReady:false,generation:0};
    sessions.set(panel,s); render(s); return load(s);
}
export function updateSpecTimeline(tid,items) {
    const s=current(tid); if (!s) return;
    s.logsReady=true; s.timelineError=!Array.isArray(items);
    const old=s.lastEvent, hadTimeline=s.hasTimeline;
    if (Array.isArray(items)) {
        s.hasTimeline=true; s.recent.clear(); s.commits.clear(); s.lastEvent=null;
        for (const log of items) {
            if (log.action==='complete') {
                const detail=eventDetail(log);
                if (detail.openspec_evidence_id && /^[0-9a-f]{7,40}$/i.test(detail.git_commit))
                    s.commits.set(detail.openspec_evidence_id,detail.git_commit);
            }
            const phase=specPhase(log.action);
            if (phase) { s.recent.set(phase,log); s.lastEvent=log.id; }
        }
    }
    render(s);
    if (s.lastEvent && hadTimeline && old!==s.lastEvent) load(s);
}
export function openSpecEvidence(tid,phase,log=null) {
    const s=current(tid); if (!s || !phases.includes(phase)) return;
    s.selection={phase,log}; s.file=''; render(s);
    s.panel.scrollIntoView({block:'nearest'}); s.panel.focus({preventScroll:true});
}
