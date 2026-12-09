import { api } from './api.js';
import { projectState } from './state.js';
import { uiNode } from './dom/list-controls.js';
import { getStatusLabel, showToast } from './agents.js';
import { switchTab } from './navigation.js';
import { adsShell } from './shell.js';
import { showRequirementDetail } from './pipeline.js';
import { openTicketDrawer } from './ticket-drawer.js';
import { locateHistoricalTicket } from './ticket-trash.js';
import { specPhase, specStampLabel } from './ticket-spec.js';
import { createStage, stageButton as button } from './canvas-stage.js';
import { canvasIndicators } from './canvas-indicators.js';
import { safePath, textFile } from './canvas-artifacts.js';
import { makeOverview, makeTicket, makeFlowScope, requirementOf, ticketKey, ticketWorking, stageKey, noRequirement } from './canvas-graph.js';

let current=null, sequence=0;
const host=()=>document.getElementById('tab-canvas');
const active=s=>current===s && projectState.currentProjectId===s.pid && host()?.classList.contains('active');
const projectUrl=s=>'/projects/'+encodeURIComponent(s.pid);
const scopeKey=s=>JSON.stringify([s.scope,s.view,s.history]);
const els=(tag,cls,text)=>uiNode(tag,cls,text);
const options=(tid,history)=>'?'+new URLSearchParams({...(tid?{ticket_id:tid}:{}),include_history:String(history)});
function ticket(s){return s.overview?.tickets.find(t=>t.id===s.scope)}
function reqTitle(s,id){return s.overview?.requirements.find(r=>r.id===id)?.title||'未关联需求'}
const ticketViews={flow:'工作流',assets:'产物',versions:'规范版本'};
function sameLoad(s,seq){return active(s)&&sequence===seq}

export function resetProjectCanvas(){
 ++sequence;clearTimeout(current?.syncTimer);clearTimeout(current?.jobTimer);current?.dialog?.close();current?.stage?.dispose();current=null;host()?.replaceChildren();
}
// 创建回执和项目事件可能同时到达；以接口快照为准，不从聊天文本构造需求。
export function invalidateCanvasOverview(pid,createdId=null){
 const s=current;if(!s||pid!==s.pid||!active(s))return;
 if(createdId&&s.overview?.requirements.some(r=>r.id===createdId))return;
 s.overviewDirty=true;scheduleOverviewSync(s);
}
export function invalidateCanvasExecution(pid,tid=null){
 const s=current;if(!s||pid!==s.pid||!active(s))return;
 if(!tid||s.scope===tid)s.detailDirty=true;
 invalidateCanvasOverview(pid);
}
export function invalidateCanvasTicket(pid,tid){
 const s=current;if(!s||s.pid!==pid||s.scope!==tid||!active(s))return;
 s.detailDirty=true;scheduleOverviewSync(s);
}
// 生成任务没有独立的项目推送。在当前工作流有任务可能流转时才补读详情。
function watchJobs(s){
 clearTimeout(s.jobTimer);
 if(s.view!=='flow'||!s.detail||!(ticketWorking(s.detail.ticket)||s.detail.jobs.some(j=>['waiting','queued','running'].includes(j.status))))return;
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
   if(!sameLoad(s,seq)||!s.stage){if(active(s))s.overviewDirty=true;return}
   const overviewChanged=data!==before&&JSON.stringify(data)!==JSON.stringify(before);
   const detailChanged=detail!==priorDetail&&JSON.stringify(detail)!==JSON.stringify(priorDetail);
   if(!overviewChanged&&!detailChanged)return;
   const known=new Set(before.requirements.map(r=>r.id));
   const added=data.requirements.filter(r=>!known.has(r.id));
   s.overview=data;s.detail=detail;
   if(priorDetail&&!currentTicket){await navigate(s,'home');return}
   if(added.length&&s.scope!=='home')s.newRequirement=added.at(-1);
   // 子画布里的并列需求不改变当前节点；提示可以直接回总览定位。
   if(added.length&&s.scope!=='home'&&!detailChanged&&JSON.stringify(before.tickets)===JSON.stringify(data.tickets)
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
 if(!current||current.pid!==pid){resetProjectCanvas();current={pid,history:false,cameras:new Map(),collapsedByTicket:new Map(),expanded:new Set(),view:'flow',scope:'home'}}
 const s=current;remember(s);s.dialog?.close();s.previewCache=new Map();s.previewPositions??=new Map();const seq=++sequence;
 s.history=target?.history??s.history;s.scope='home';s.view='flow';s.detail=null;s.versions=null;s.overview=null;
 host().replaceChildren(els('p','pc-note','正在加载项目画布…'));
 try{
  const data=await api(projectUrl(s)+'/canvas'+options(null,s.history));if(!sameLoad(s,seq))return;
  s.overview=data;
  if(target?.flowKey || target?.scope?.startsWith('@flow:')){
   const id=target.flowKey||target.scope.slice(6),flow=await api(projectUrl(s)+'/flow');if(!sameLoad(s,seq))return;
   s.flow=flow.stages.find(st=>st.key===id);
   if(!s.flow){render(s);showToast('当前项目流程没有这个阶段','warning');return}
   await navigate(s,'@flow:'+id,'flow',target.key||'flow:'+id);return;
  }
  if(target?.tid){
   const t=data.tickets.find(r=>r.id===target.tid);
   if(!t){render(s);showToast('该工单已不在当前项目范围','warning');return}
   for(const key of target.expanded||[])s.collapsedByTicket.get(t.id)?.delete(key);
   await navigate(s,target.scope||requirementOf(t,data),target.view||'flow',target.key||ticketKey(t.id));
  }else if(target?.req && data.requirements.some(r=>r.id===target.req)){
   await navigate(s,target.req,'flow','req:'+target.req);
  }else render(s);
 }catch(e){if(sameLoad(s,seq))failure(s,e,()=>loadProjectCanvas(target))}
}
function failure(s,error,retry){host().replaceChildren(els('p','pc-note','画布读取失败：'+error.message),button('重试',retry),button('返回项目总览',()=>loadProjectCanvas()))}
async function navigate(s,scope,view='flow',key=null){
 if(!active(s)||!s.overview)return;
 remember(s);const seq=++sequence;s.scope=scope;s.view=view;
 const t=ticket(s);
 if(!t){s.detail=null;s.versions=null;render(s,key);return}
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
  }catch(e){if(sameLoad(s,seq))failure(s,e,()=>navigate(s,scope,view,key));return}
 }
 if(sameLoad(s,seq))render(s,key);
}
function renderBreadcrumbs(s,t,flow){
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
  add(reqTitle(s,req),req);add(t.title+' · '+ticketViews[s.view]);
 }else add(reqTitle(s,s.scope));
 return nav;
}
function render(s,focusKey=null){
 s.stage?.dispose();
 const root=host(),t=ticket(s),o=s.overview,flow=s.scope.startsWith('@flow:')?s.flow:null;
 root.replaceChildren();
 const top=els('div','pc-top');root.append(top);
 if(s.scope!=='home'){top.append(renderBreadcrumbs(s,t,flow));updateNewRequirementLink(s)}else s.newRequirement=null;
 // 只记用户主动收起的阶段。首次进入、实时新增阶段、从其他工单返回都有一致的默认值。
 const collapsed=t?(s.collapsedByTicket.get(t.id)||new Set()):null;
 if(t)s.collapsedByTicket.set(t.id,collapsed);
 if(t&&focusKey?.startsWith('event:')){
  const e=s.detail.events.find(e=>'event:'+e.id===focusKey);if(e)collapsed.delete(stageKey(e));
 }
 s.expanded=new Set(t?s.detail.events.map(stageKey).filter(key=>!collapsed.has(key)):[]);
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
 const refresh=button('刷新',()=>loadProjectCanvas(t?{pid:s.pid,tid:t.id,scope:s.scope,view:s.view,history:s.history,expanded:[...s.expanded]}:
  {pid:s.pid,history:s.history,req:s.scope,flowKey:flow?.key}));
 const results=els('div','pc-results'),optionsRow=els('div','pc-options');optionsRow.append(h,refresh);
 if(tools.childElementCount)panel.append(tools);
 panel.append(input,results,optionsRow);
 const graph=t?makeTicket(s.detail,s.view,s.expanded,getStatusLabel,specStampLabel,s.versions||[]):flow?makeFlowScope(o,flow,getStatusLabel):makeOverview(o,s.scope,getStatusLabel);
 const flat=graph.lanes.flatMap(l=>l.nodes);
 const handlers={scope:k=>navigate(s,k),expanded:s.expanded,projectRequirements:()=>switchTab('requirements'),requirement:id=>showRequirementDetail(id),
  previews:{base:'/api'+projectUrl(s),history:s.history,cache:s.previewCache,positions:s.previewPositions,inspect:n=>inspect(s,n,true)},
  flow:n=>switchTab('flow',{pid:s.pid,stage:n.sopStage,flowKey:n.flowKey,origin:{
   pid:s.pid,tid:n.tid,scope:s.scope,key:n.key,view:s.view,history:s.history,expanded:[...s.expanded]}}),
  toggle:k=>{remember(s);collapsed.has(k)?collapsed.delete(k):collapsed.add(k);render(s,k)},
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
  '阶段记录默认展开，可单独收起。告警包括历史警告记录。');
 foot.textContent=note;panel.append(foot);
 const focus=k=>{const n=flat.find(n=>n.key===k)||flat.find(n=>n.records?.some(a=>'art:'+a.id===k));
  if(n&&s.stage.focus(n.key)){foot.textContent='已定位：'+n.title;return true}return false};
 const targets=graph.targets||[];
 function locate(n){
  if(n.destination&&!flat.some(v=>v.key===n.key)){navigate(s,n.destination,'flow',n.key);return}
  const parent=n.parentStage||(n.expand?n.key:null);
  if(parent&&collapsed?.delete(parent)){remember(s);render(s,n.key);return}
  focus(n.key);
 }
 top.append(canvasIndicators(targets,t?(s.view==='flow'?'工单工作流（含历史告警记录）':'当前工单视图'):flow?'当前流程阶段':s.scope==='home'?'项目需求及工单':'本需求及工单',
  ()=>s.stage.camera().selected,locate));
 if(focusKey&&!focus(focusKey))showToast('原节点不在当前记录中，可查看所属工单。','warning');
 if(!focusKey&&t&&s.view==='flow'&&!s.cameras.has(scopeKey(s))){
  const first=targets.find(n=>n.activity)||targets.find(n=>n.warn&&!n.event);if(first)focus(first.key);
 }
 input.oninput=()=>{
  results.replaceChildren();const q=input.value.trim().toLowerCase();if(!q)return;
  const match=(...v)=>v.join(' ').toLowerCase().includes(q);
  const candidates=flat.filter(n=>match(n.key,n.title)).map(n=>[n.title,()=>focus(n.key)]);
  if(!t)for(const tk of o.tickets){if(!flat.some(n=>n.key===ticketKey(tk.id))&&match(tk.title,tk.id))candidates.push([tk.title,()=>navigate(s,requirementOf(tk,o),'flow',ticketKey(tk.id))])}
  if(t&&s.view==='flow')for(const e of s.detail.events){if(!s.expanded.has('stage:'+(e.stage||'@other'))&&match(e.id,e.action,e.stage_name,specStampLabel('',e.action)))
   candidates.push([(e.stage_name||'阶段事件')+' · '+(specStampLabel('',e.action)||e.action),()=>{remember(s);render(s,'event:'+e.id)}])}
  if(!candidates.length)results.textContent='未找到匹配节点';
  for(const [name,run] of candidates.slice(0,12))results.append(button(name,()=>{setTools(false);results.replaceChildren();input.value='';run()}));
 };
 input.onkeydown=e=>{if(e.key==='Enter')results.querySelector('button')?.click();if(e.key==='Escape'){input.value='';results.replaceChildren()}};
}
async function goToTicket(s,n){
 const t=s.overview.tickets.find(k=>k.id===n.tid);if(!t||!active(s))return;
 const origin={pid:s.pid,tid:t.id,key:n.key,scope:s.scope,view:s.view,history:s.history,expanded:[...s.expanded]};
 if(n.event&&specPhase(n.event.action)){origin.specLog=n.event.id;origin.phase=specPhase(n.event.action)}
 s.dialog?.close();
 if(t.status==='trashed'){await locateHistoricalTicket(s.pid,origin);return}
 const filter=document.getElementById('filterRequirement');if(filter?.value&&filter.value!==t.requirement_id)filter.value='';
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
