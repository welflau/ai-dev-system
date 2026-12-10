import { api } from './api.js';
import { projectState } from './state.js';
import { uiNode } from './dom/list-controls.js';
import { getStatusLabel, showToast } from './agents.js';
import { switchTab } from './navigation.js';
import { adsShell } from './shell.js';
import { showRequirementDetail } from './pipeline.js';
import { openTicketDrawer } from './ticket-drawer.js';
import { closeDrawer } from './ticket-artifacts.js';
import { locateHistoricalTicket } from './ticket-trash.js';
import { specPhase, specStampLabel } from './ticket-spec.js';
import { createStage, stageButton as button } from './canvas-stage.js';
import { canvasIndicators } from './canvas-indicators.js';
import { safePath, textFile } from './canvas-artifacts.js';
import { makeOverview, makeTicket, makeFlowScope, makeStageScope, withTicketBranches, requirementOf, ticketKey, ticketWorking, stageKey, noRequirement } from './canvas-graph.js';

let current=null, sequence=0, boardOrigin=null;
const host=()=>document.getElementById('tab-canvas');
const active=s=>current===s && projectState.currentProjectId===s.pid && host()?.classList.contains('active');
const projectUrl=s=>'/projects/'+encodeURIComponent(s.pid);
const scopeKey=s=>JSON.stringify([s.scope,s.view,s.history,s.stageFocus]);
const els=(tag,cls,text)=>uiNode(tag,cls,text);
const options=(tid,history)=>'?'+new URLSearchParams({...(tid?{ticket_id:tid}:{}),include_history:String(history)});
function ticket(s){return s.overview?.tickets.find(t=>t.id===s.scope)}
function reqTitle(s,id){return s.overview?.requirements.find(r=>r.id===id)?.title||'未关联需求'}
const ticketViews={flow:'工作流',assets:'产物',versions:'规范版本'};
function sameLoad(s,seq){return active(s)&&sequence===seq}
function collapsedStages(s,id){
 if(!s.collapsedByTicket.has(id))s.collapsedByTicket.set(id,new Set());
 return s.collapsedByTicket.get(id);
}
const expandedRecords=(s,d)=>new Set(d.events.map(stageKey).filter(k=>!collapsedStages(s,d.ticket.id).has(k)));
function branchSet(s){
 const key=JSON.stringify([s.scope,s.history]);
 if(!s.openBranches.has(key))s.openBranches.set(key,new Set());
 return s.openBranches.get(key);
}
function inlineTickets(s,data){
 const open=branchSet(s);
 return data.tickets.filter(t=>open.has(ticketKey(t.id))&&(s.scope==='home'?open.has('req:'+requirementOf(t,data)):
  s.scope.startsWith('@flow:')?s.flow?.in_statuses.includes(t.status):s.scope===requirementOf(t,data)));
}
function overviewGraph(s){
 const open=branchSet(s),graph=s.scope.startsWith('@flow:')?makeFlowScope(s.overview,s.flow,getStatusLabel):
  makeOverview(s.overview,s.scope,getStatusLabel,new Set([...open].filter(k=>k.startsWith('req:')).map(k=>k.slice(4))));
 const details=new Map(inlineTickets(s,s.overview).filter(t=>s.inlineDetails.has(t.id)).map(t=>[t.id,s.inlineDetails.get(t.id)]));
 return withTicketBranches(graph,details,id=>expandedRecords(s,details.get(id)),getStatusLabel,specStampLabel);
}

export function resetProjectCanvas(){
 showBoardReturn(null);
 ++sequence;clearTimeout(current?.syncTimer);clearTimeout(current?.jobTimer);current?.dialog?.close();current?.stage?.dispose();current=null;host()?.replaceChildren();
}
export function canvasReturnBreadcrumb(origin,label,beforeReturn){
 const nav=els('nav','pc-nav pc-ticket-origin');nav.setAttribute('aria-label','工单来源');
 const list=els('ol',''),source=els('li',''),destination=els('li','');
 source.append(button('返回画布',()=>{
  if(current?.pid!==origin.pid||projectState.currentProjectId!==origin.pid)return;
  beforeReturn?.();
  switchTab('canvas',{...origin,returnCamera:origin.camera});
 },'pc-crumb'));
 const sep=els('span','pc-crumb-sep','›');sep.setAttribute('aria-hidden','true');
 const name=els('span','pc-crumb-current',label);name.setAttribute('aria-current','page');name.title=label;
 destination.append(sep,name);list.append(source,destination);nav.append(list);
 return nav;
}
function showBoardReturn(origin,label){
 boardOrigin=origin;
 const slot=document.getElementById('boardCanvasOrigin');if(!slot)return;
 slot.replaceChildren();
 if(origin)slot.append(canvasReturnBreadcrumb(origin,label,()=>closeDrawer({persistRight:false})));
}
export const isCanvasTicketVisit=origin=>boardOrigin===origin&&projectState.currentProjectId===origin.pid;
// 创建回执和项目事件可能同时到达；以接口快照为准，不从聊天文本构造需求。
export function invalidateCanvasOverview(pid,createdId=null){
 const s=current;if(!s||pid!==s.pid||!active(s))return;
 if(createdId&&s.overview?.requirements.some(r=>r.id===createdId))return;
 s.overviewDirty=true;scheduleOverviewSync(s);
}
export function invalidateCanvasExecution(pid,tid=null){
 const s=current;if(!s||pid!==s.pid||!active(s))return;
 if(!tid||s.scope===tid||s.inlineDetails.has(tid))s.detailDirty=true;
 invalidateCanvasOverview(pid);
}
export function invalidateCanvasTicket(pid,tid){
 const s=current;if(!s||s.pid!==pid||!active(s)||(s.scope!==tid&&!s.inlineDetails.has(tid)))return;
 s.detailDirty=true;scheduleOverviewSync(s);
}
// 生成任务没有独立的项目推送。在当前工作流有任务可能流转时才补读详情。
function watchJobs(s){
 clearTimeout(s.jobTimer);
 if(s.view!=='flow')return;
 const details=s.detail?[s.detail]:inlineTickets(s,s.overview).map(t=>s.inlineDetails.get(t.id)).filter(Boolean);
 if(!details.some(d=>ticketWorking(d.ticket)||d.jobs.some(j=>['waiting','queued','running'].includes(j.status))))return;
 s.jobTimer=setTimeout(()=>{
  if(!active(s))return;
  if(!document.hidden&&!host().classList.contains('ws-hidden')){s.detailDirty=true;scheduleOverviewSync(s)}
  watchJobs(s);
 },15000);
}
function scheduleOverviewSync(s){
 if(!(s.overviewDirty||s.detailDirty)||!s.stage||s.syncBusy||s.syncTimer||!active(s))return;
 s.syncTimer=setTimeout(async()=>{
  s.syncTimer=null;if(!active(s)||!s.stage||!s.overview)return;
  const before=s.overview,history=s.history,seq=sequence,priorDetail=s.detail;
  const readOverview=s.overviewDirty,readDetail=s.detailDirty;
  s.syncBusy=true;s.overviewDirty=false;s.detailDirty=false;
  try{
   const data=readOverview?await api(projectUrl(s)+'/canvas'+options(null,history)):before;
   if(!sameLoad(s,seq)||!s.stage){if(active(s))s.overviewDirty=true;return}
   const currentTicket=priorDetail&&data.tickets.find(t=>t.id===s.scope);
   const detail=currentTicket&&(readDetail||priorDetail.ticket.status!==currentTicket.status)
    ?await api(projectUrl(s)+'/canvas'+options(s.scope,history)):priorDetail;
   const inline=priorDetail?[]:await Promise.all(inlineTickets(s,data).filter(t=>readDetail||s.inlineDetails.get(t.id)?.ticket.status!==t.status)
    .map(async t=>[t.id,await api(projectUrl(s)+'/canvas'+options(t.id,history))]));
   if(!sameLoad(s,seq)||!s.stage){if(active(s))s.overviewDirty=true;return}
   const overviewChanged=data!==before&&JSON.stringify(data)!==JSON.stringify(before);
   const detailChanged=detail!==priorDetail&&JSON.stringify(detail)!==JSON.stringify(priorDetail);
   const inlineChanged=inline.some(([id,d])=>JSON.stringify(d)!==JSON.stringify(s.inlineDetails.get(id)));
   for(const [id,d] of inline)s.inlineDetails.set(id,d);
   if(!overviewChanged&&!detailChanged&&!inlineChanged)return;
   const known=new Set(before.requirements.map(r=>r.id));
   const added=data.requirements.filter(r=>!known.has(r.id));
   s.overview=data;s.detail=detail;
   if(priorDetail&&!currentTicket){await navigate(s,'home');return}
   if(added.length&&s.scope!=='home')s.newRequirement=added.at(-1);
   // 子画布里的并列需求不改变当前节点；提示可以直接回总览定位。
   if(added.length&&s.scope!=='home'&&!detailChanged&&!inlineChanged&&JSON.stringify(before.tickets)===JSON.stringify(data.tickets)
      &&JSON.stringify(before.requirements.find(r=>r.id===s.scope))===JSON.stringify(data.requirements.find(r=>r.id===s.scope))){
    updateNewRequirementLink(s);return;
   }
   remember(s);render(s);
  }catch(e){if(active(s))showToast('画布同步失败，可在画布工具中刷新：'+e.message,'warning')}
  finally{s.syncBusy=false;scheduleOverviewSync(s)}
 },120);
}
function updateNewRequirementLink(s){
 const nav=host()?.querySelector('.pc-nav');
 if(!nav)return;
 nav.querySelector('.pc-new-req')?.remove();
 const req=s.newRequirement;if(!req)return;
 const link=button('查看新需求',()=>navigate(s,'home','flow','req:'+req.id),'pc-button pc-new-req');
 link.title='在项目总览定位：'+req.title;nav.append(link);
}
function remember(s){clearTimeout(s.jobTimer);if(s.stage){s.cameras.set(scopeKey(s),s.stage.camera());s.stage.dispose()}s.stage=null}
export async function loadProjectCanvas(target){
 const pid=projectState.currentProjectId;if(!pid||!host())return;
 if(target?.pid && target.pid!==pid)return;
 showBoardReturn(null);
 if(!current||current.pid!==pid){resetProjectCanvas();current={pid,history:false,cameras:new Map(),collapsedByTicket:new Map(),expanded:new Set(),
  openBranches:new Map(),inlineDetails:new Map(),parents:new Map(),view:'flow',scope:'home',stageFocus:null}}
 const s=current;remember(s);s.dialog?.close();s.previewCache=new Map();s.previewPositions??=new Map();const seq=++sequence;
 const history=target?.history??s.history;if(history!==s.history)s.inlineDetails.clear();
 s.history=history;s.scope='home';s.view='flow';s.stageFocus=null;s.detail=null;s.versions=null;s.overview=null;s.detailDirty=true;
 host().replaceChildren(els('p','pc-note','正在加载项目画布…'));
 try{
  const data=await api(projectUrl(s)+'/canvas'+options(null,s.history));if(!sameLoad(s,seq))return;
  s.overview=data;
  if(target?.flowKey || target?.scope?.startsWith('@flow:')){
   const id=target.flowKey||target.scope.slice(6),flow=await api(projectUrl(s)+'/flow');if(!sameLoad(s,seq))return;
   s.flow=flow.stages.find(st=>st.key===id);
   if(!s.flow){render(s);showToast('当前项目流程没有这个阶段','warning');return}
   const scope='@flow:'+id;
   await navigate(s,scope,'flow',target.key||'flow:'+id,null,target.returnCamera);return;
  }
  if(target?.tid){
   const t=data.tickets.find(r=>r.id===target.tid);
   if(!t){render(s);showToast('该工单已不在当前项目范围','warning');return}
   if(!target.returnCamera)for(const key of target.expanded||[])s.collapsedByTicket.get(t.id)?.delete(key);
   await navigate(s,target.scope||requirementOf(t,data),target.view||'flow',target.key||ticketKey(t.id),target.stageFocus,target.returnCamera);
  }else if(target?.req && (target.req===noRequirement||data.requirements.some(r=>r.id===target.req))){
   await navigate(s,target.req,'flow','req:'+target.req);
  }else render(s);
 }catch(e){if(sameLoad(s,seq))failure(s,e,()=>loadProjectCanvas(target))}
}
function failure(s,error,retry){host().replaceChildren(els('p','pc-note','画布读取失败：'+error.message),button('重试',retry),button('返回项目总览',()=>loadProjectCanvas()))}
async function navigate(s,scope,view='flow',key=null,stageFocus=null,returnCamera=null){
 if(!active(s)||!s.overview)return;
 remember(s);const seq=++sequence;s.scope=scope;s.view=view;s.stageFocus=stageFocus;
 if(returnCamera){s.cameras.set(scopeKey(s),returnCamera);key=null}
 const t=ticket(s);
 if(!t){s.detail=null;s.versions=null;if(inlineTickets(s,s.overview).length)s.detailDirty=true;render(s,key);return}
 if(s.detail?.ticket.id!==t.id||view==='versions'&&!s.versions){
  host().replaceChildren(els('p','pc-note','正在读取工单记录…'));
  try{
   if(s.detail?.ticket.id!==t.id){
    const d=await api(projectUrl(s)+'/canvas'+options(t.id,s.history));if(!sameLoad(s,seq))return;
    s.detail=d;s.versions=null;
   }
   if(view==='versions'&&!s.versions){
    const res=await api(projectUrl(s)+'/openspec/ticket/'+encodeURIComponent(t.id)+'/spec-versions');if(!sameLoad(s,seq))return;
    s.versions=res.versions||[];
   }
  }catch(e){if(sameLoad(s,seq))failure(s,e,()=>navigate(s,scope,view,key,stageFocus));return}
 }
 if(sameLoad(s,seq))render(s,key);
}
function renderBreadcrumbs(s,t,flow,stage){
 const nav=els('nav','pc-nav'),list=els('ol','');
 nav.setAttribute('aria-label','画布路径');nav.append(list);
 function add(label,scope){
  const item=els('li','');
  if(list.childElementCount){const sep=els('span','pc-crumb-sep','›');sep.setAttribute('aria-hidden','true');item.append(sep)}
  const entry=scope?button(label,()=>navigate(s,scope),'pc-crumb'):els('span','pc-crumb-current',label);
  entry.title=label;if(!scope)entry.setAttribute('aria-current','page');
  item.append(entry);list.append(item);
 }
 add('项目总览','home');
 if(flow)add(flow.name+' · 现行流程');
 else if(t){
  const req=requirementOf(t,s.overview);
  add(reqTitle(s,req),req);add(t.title+' · '+ticketViews[s.view],stage?t.id:null);
  if(stage)add(stage.title);
 }else add(reqTitle(s,s.scope));
 const parent=stage?t.id:s.parents.get(s.scope)||(t?requirementOf(t,s.overview):'home');
 const back=button('返回上一级',()=>navigate(s,parent),'pc-button pc-back');
 nav.prepend(back);
 return nav;
}
function rerenderBranch(s,n){
 remember(s);render(s);
 host().querySelector('[data-key="'+CSS.escape(n.key)+'"] .pc-actions [aria-expanded]')?.focus({preventScroll:true});
}
async function toggleBranch(s,n,button){
 const open=branchSet(s);
 if(open.delete(n.key)){rerenderBranch(s,n);return}
 if(n.tid){
  const seq=sequence;button.disabled=true;button.textContent='读取工作流…';
  try{
   const detail=await api(projectUrl(s)+'/canvas'+options(n.tid,s.history));
   if(!sameLoad(s,seq)||!s.stage||!inlineTicketVisible(s,n.tid))return;
   s.inlineDetails.set(n.tid,detail);
  }catch(e){
   if(sameLoad(s,seq))showToast('工单工作流读取失败：'+e.message,'warning');return;
  }finally{button.disabled=false;button.textContent='展开工作流'}
 }
 open.add(n.key);rerenderBranch(s,n);
}
function inlineTicketVisible(s,id){
 const t=s.overview.tickets.find(t=>t.id===id);
 return t&&(s.scope==='home'?branchSet(s).has('req:'+requirementOf(t,s.overview)):
  s.scope.startsWith('@flow:')?s.flow?.in_statuses.includes(t.status):s.scope===requirementOf(t,s.overview));
}
function enterBranch(s,n){
 const scope=n.scope||n.tid;
 if(scope!==s.scope)s.parents.set(scope,s.scope);
 return navigate(s,scope,'flow',null,n.expand?(n.localKey||n.key):null);
}
function render(s,focusKey=null){
 s.stage?.dispose();
 const root=host(),t=ticket(s),o=s.overview,flow=s.scope.startsWith('@flow:')?s.flow:null;
 root.replaceChildren();
 const top=els('div','pc-top');root.append(top);
 // 只记用户主动收起的阶段。首次进入、实时新增阶段、从其他工单返回都有一致的默认值。
 const collapsed=t?collapsedStages(s,t.id):null;
 if(t&&focusKey?.startsWith('event:')){
  const e=s.detail.events.find(e=>'event:'+e.id===focusKey);if(e)collapsed.delete(stageKey(e));
 }
 s.expanded=t?expandedRecords(s,s.detail):new Set();
 const expanded=s.stageFocus?new Set([...s.expanded,s.stageFocus]):s.expanded;
 let graph=t?makeTicket(s.detail,s.view,expanded,getStatusLabel,specStampLabel,s.versions||[]):overviewGraph(s);
 const scoped=s.stageFocus?makeStageScope(graph,s.stageFocus):null;
 if(scoped)graph=scoped;
 else if(s.stageFocus)s.stageFocus=null;
 const stage=scoped?.lanes[0].nodes[0];
 if(s.scope!=='home'){top.append(renderBreadcrumbs(s,t,flow,stage));updateNewRequirementLink(s)}else s.newRequirement=null;
 const dock=els('div','pc-toolbox'),panel=els('div','pc-tool-panel');
 panel.id='pcToolPanel';panel.hidden=true;
 const trigger=button('画布工具',()=>setTools(panel.hidden),'pc-button pc-tool-toggle');
 trigger.setAttribute('aria-controls',panel.id);trigger.setAttribute('aria-expanded','false');
 function setTools(open){panel.hidden=!open;trigger.setAttribute('aria-expanded',String(open))}
 dock.append(trigger,panel);
 dock.addEventListener('keydown',e=>{if(e.key==='Escape'&&!panel.hidden){setTools(false);trigger.focus();e.stopPropagation()}});
 dock.addEventListener('focusout',e=>{if(e.relatedTarget&&!dock.contains(e.relatedTarget))setTools(false)});
 const h=els('label','pc-history'),check=els('input','');check.type='checkbox';check.checked=s.history;
 check.onchange=()=>loadProjectCanvas({pid:s.pid,history:check.checked});h.append(check,document.createTextNode('包含回收站'));
 const tools=els('div','pc-tools');
 if(t)for(const [v,name] of Object.entries(ticketViews)){
  const b=button(name,()=>navigate(s,t.id,v));b.setAttribute('aria-pressed',String(s.view===v));tools.append(b)
 }
 if(!t&&!flow&&s.scope!=='home'&&s.scope!==noRequirement)tools.append(button('查看需求',()=>showRequirementDetail(s.scope)));
 const input=els('input','');input.type='search';input.placeholder='定位名称或编号…';input.setAttribute('aria-label','定位画布节点');
 const refresh=button('刷新',()=>loadProjectCanvas(t?{pid:s.pid,tid:t.id,scope:s.scope,view:s.view,stageFocus:s.stageFocus,
  key:stage?.key,history:s.history,expanded:[...s.expanded]}:
  {pid:s.pid,history:s.history,req:s.scope,flowKey:flow?.key}));
 const results=els('div','pc-results'),optionsRow=els('div','pc-options');optionsRow.append(h,refresh);
 if(tools.childElementCount)panel.append(tools);
 panel.append(input,results,optionsRow);
 const flat=graph.lanes.flatMap(l=>l.nodes);
 const handlers={branchOpen:n=>branchSet(s).has(n.key),toggleBranch:(n,b)=>toggleBranch(s,n,b),enter:n=>enterBranch(s,n),
  recordsOpen:n=>!collapsedStages(s,n.tid).has(n.localKey||n.key),projectRequirements:()=>switchTab('requirements'),requirement:id=>showRequirementDetail(id),
  previews:{base:'/api'+projectUrl(s),history:s.history,cache:s.previewCache,positions:s.previewPositions,inspect:n=>inspect(s,n,true)},
  flow:n=>switchTab('flow',{pid:s.pid,stage:n.sopStage,flowKey:n.flowKey,origin:{
   pid:s.pid,tid:n.tid,scope:s.scope,key:n.key,view:s.view,stageFocus:s.stageFocus,history:s.history,expanded:[...s.expanded]}}),
  toggleRecords:n=>{const set=collapsedStages(s,n.tid),key=n.localKey||n.key;if(!set.delete(key))set.add(key);rerenderBranch(s,n)},
  ticket:n=>goToTicket(s,n),inspect:n=>inspect(s,n)};
 s.stage=createStage(root,graph,handlers);s.stage.restore(s.cameras.get(scopeKey(s)));
 scheduleOverviewSync(s);watchJobs(s);
 root.append(dock);
 root.querySelector('.pc-field').addEventListener('pointerdown',()=>setTools(false));
 const foot=els('div','pc-foot');foot.setAttribute('role','status');
 let note='拖动平移 · 滚轮或双指缩放';
 if(flow)note=flat.length===1?'当前没有处于这个阶段的工单。':'按工单当前状态筛选；不表示历史执行采用了当前版本。';
 if(s.scope==='home'&&!o.tickets.length)note=s.history?'当前项目还没有工单。':'查看历史工单产物请勾选「包含回收站」。';
 if(s.scope==='home'&&o.attachments_unavailable)note+=' 项目附件列表暂不可读。';
 if(t)note=(s.view==='versions'?(s.versions.length?'已保存的规范快照':'本单没有已登记的规范版本。'):
  s.view==='assets'?(flat.length===1?'尚无登记产物。':'按登记和时间轴展示；工作区文件不代表历史版本。'):
  stage?'此处显示本阶段的执行记录与引用产物。':'阶段记录默认展开，可单独收起。告警包括历史警告记录。');
 foot.textContent=note;panel.append(foot);
 const focus=k=>{const n=flat.find(n=>n.key===k)||flat.find(n=>n.records?.some(a=>'art:'+a.id===k));
  if(n&&s.stage.focus(n.key)){foot.textContent='已定位：'+n.title;return true}return false};
 const targets=graph.targets||[];
 function locate(n){
  if(n.destination&&!flat.some(v=>v.key===n.key)){navigate(s,n.destination,'flow',n.key);return}
  const parent=n.parentStage||(n.expand?n.key:null),parentCard=flat.find(v=>v.key===parent);
  if(parentCard&&collapsedStages(s,parentCard.tid).delete(parentCard.localKey||parent)){remember(s);render(s,n.key);return}
  focus(n.key);
 }
 top.append(canvasIndicators(targets,stage?'当前工单阶段':t?(s.view==='flow'?'工单工作流（含历史告警记录）':'当前工单视图'):flow?'当前流程阶段':s.scope==='home'?'项目需求及工单':'本需求及工单',
  ()=>s.stage.camera().selected,locate));
 if(focusKey&&!focus(focusKey))showToast('原节点不在当前记录中，可查看所属工单。','warning');
 if(!focusKey&&t&&!stage&&s.view==='flow'&&!s.cameras.has(scopeKey(s))){
  const first=targets.find(n=>n.activity)||targets.find(n=>n.warn&&!n.event);if(first)focus(first.key);
 }
 input.oninput=()=>{
  results.replaceChildren();const q=input.value.trim().toLowerCase();if(!q)return;
  const match=(...v)=>v.join(' ').toLowerCase().includes(q);
  const candidates=flat.filter(n=>match(n.key,n.title)).map(n=>[n.title,()=>focus(n.key)]);
  if(!t)for(const tk of o.tickets){if(!flat.some(n=>n.key===ticketKey(tk.id))&&match(tk.title,tk.id))candidates.push([tk.title,()=>navigate(s,requirementOf(tk,o),'flow',ticketKey(tk.id))])}
  if(t&&!stage&&s.view==='flow')for(const e of s.detail.events){if(!s.expanded.has(stageKey(e))&&match(e.id,e.action,e.stage_name,specStampLabel('',e.action)))
   candidates.push([(e.stage_name||'阶段事件')+' · '+(specStampLabel('',e.action)||e.action),()=>{remember(s);render(s,'event:'+e.id)}])}
  if(!candidates.length)results.textContent='未找到匹配节点';
  for(const [name,run] of candidates.slice(0,12))results.append(button(name,()=>{setTools(false);results.replaceChildren();input.value='';run()}));
 };
 input.onkeydown=e=>{if(e.key==='Enter')results.querySelector('button')?.click();if(e.key==='Escape'){input.value='';results.replaceChildren()}};
}
async function goToTicket(s,n){
 const t=s.overview.tickets.find(k=>k.id===n.tid);if(!t||!active(s))return;
 const origin={pid:s.pid,tid:t.id,key:n.key,scope:s.scope,view:s.view,stageFocus:s.stageFocus,history:s.history,expanded:[...s.expanded],camera:s.stage.camera()};
 if(n.event&&specPhase(n.event.action)){origin.specLog=n.event.id;origin.phase=specPhase(n.event.action)}
 s.dialog?.close();
 if(t.status==='trashed'){await locateHistoricalTicket(s.pid,origin,t.title);return}
 const filter=document.getElementById('filterRequirement');if(filter?.value&&filter.value!==t.requirement_id)filter.value='';
 showBoardReturn(origin,t.title);
 const seq=++sequence;await switchTab('board');
 if(current!==s||sequence!==seq||projectState.currentProjectId!==s.pid||!document.getElementById('tab-board')?.classList.contains('active'))return;
 const card=document.querySelector('[data-ticket-card-id="'+CSS.escape(t.id)+'"]');
 if(card){document.querySelectorAll('.ticket-card.canvas-located').forEach(x=>x.classList.remove('canvas-located'));card.classList.add('canvas-located');card.scrollIntoView({block:'nearest',inline:'center'})}
 await openTicketDrawer(t.id,{canvasOrigin:origin});
}
async function inspect(s,n,fromPreview=false){
 if(!active(s))return;
 if(n.attachment&&!(fromPreview&&['图片','视频','音频'].includes(n.media))){
  adsShell.openMain({type:'attachment',projectId:s.pid,attachment:n.attachment});
  return;
 }
 if(n.preview){
  const prefix='/api/projects/'+encodeURIComponent(s.pid)+'/preview/';
  if(n.preview.startsWith(prefix)&&/^(dev|test|prod)(\/|$)/.test(n.preview.slice(prefix.length)))
   window.open(n.preview,'_blank','noopener,noreferrer');
  return;
 }
 s.dialog?.close();const d=els('dialog','pc-inspect'),head=els('div','pc-head'),body=els('div','');
 d.setAttribute('aria-label',n.title);head.append(els('h3','',n.title),button('关闭',()=>d.close()));d.append(head,body);document.body.append(d);
 s.dialog=d;d.onclose=()=>{for(const m of d.querySelectorAll('video,audio')){m.pause();m.removeAttribute('src');m.load()}d.remove();if(s.dialog===d)s.dialog=null};d.showModal();
 const text=value=>body.append(els('pre','',value));const meta=value=>body.append(els('p','',value));
 if(n.note)meta(n.note);
 if(n.event){const e=n.event;text([e.id,[e.from_status,e.to_status].filter(Boolean).map(getStatusLabel).join(' → ')].filter(Boolean).join('\n'));
  body.append(button('定位到工单',()=>goToTicket(s,n)));return}
 if(n.job){text([n.job.id,n.job.created_at,n.job.status].filter(Boolean).join('\n'));return}
 if(n.version){text(n.version.content||'该版本未保存可读正文。');return}
 if(n.records){meta('产物登记：'+n.records.map(a=>a.id).join('、'))}
 if(n.source)meta('时间轴记录：'+n.source);
 const p=n.path;
 if(safePath(p)){
  meta(p);const kind=n.media,raw='/api'+projectUrl(s)+'/git/file-raw?path='+encodeURIComponent(p);
  if(['图片','视频','音频'].includes(kind)){
   const media=els(kind==='图片'?'img':kind==='视频'?'video':'audio','');if(kind==='图片')media.alt=n.title;else{media.controls=true;media.preload='metadata'}
   media.addEventListener('error',()=>{if(!d.open)return;media.hidden=true;meta('文件不可读或格式不支持；保留原登记。')},{once:true});media.src=raw;body.append(media);
   if(fromPreview&&kind!=='图片')media.play().catch(()=>{});return;
  }
 }
 try{
  if(n.asset?.has_content&&(!p||safePath(p))){const a=await api(projectUrl(s)+'/canvas/tickets/'+encodeURIComponent(n.tid)+'/artifacts/'+encodeURIComponent(n.asset.id)+options(null,s.history));
   if(d.open)text((a.content||'无正文')+(a.truncated?'\n… 正文较长，仅展示前 65536 个字符。':''))}
  else if(safePath(p)&&textFile(p)){
   const a=await api(projectUrl(s)+'/git/file?path='+encodeURIComponent(p));if(d.open)text(String(a.content||'').slice(0,65536)||'空文件')
  }else if(safePath(p)){const download=els('a','pc-button','下载原文件');download.href='/api'+projectUrl(s)+'/git/file-raw?path='+encodeURIComponent(p);download.download=p.split('/').at(-1);body.append(download)}
  else meta('没有可内嵌预览的正文。');
 }catch(e){if(d.open)meta('无法读取文件：'+e.message)}
}
