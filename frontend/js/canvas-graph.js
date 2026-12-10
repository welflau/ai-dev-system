// The same business object retains its key in every scope. No sequence is inferred from filenames.
import { mediaKind, fileItem, assetItem, gallery, ticketPreviews, safePath } from './canvas-artifacts.js';
const lane=(name,nodes)=>({name,nodes});
const node=(key,kind,title,note,props={})=>({key,kind,title,note,...props});
const edge=(from,to,label)=>({from,to,label});
const reqKey=id=>'req:'+id, tkKey=id=>'ticket:'+id;
export const noRequirement='@unassigned';
export const ticketKey=tkKey;
// 需求的 in_progress 也可能只是在等人确认；只汇总正在分析的需求和实际执行态的工单。
export const ticketWorking=t=>['in_progress','analyzing','deploying','running','executing'].includes(t?.status)||t?.status?.endsWith('_in_progress')===true;
const activity=count=>count?count+' 张工单处理中':'';
const statusAlert=status=>status==='blocked'?'阻塞':status==='failed'||status?.endsWith('_failed')?'失败':status?.endsWith('_rejected')?'已打回':'';
const ticketFlags=t=>({activity:ticketWorking(t)&&'处理中',warn:t.status==='blocked'&&t.provider_pause?'已暂停 · 等待 Light AI':statusAlert(t.status)});
export const stageKey=e=>'stage:'+(e.stage||'@other');
export const inlineKey=(tid,key)=>'inline:'+JSON.stringify([tid,key]);
export function eventAlert(e){
 const status=statusAlert(e.to_status)||statusAlert(e.action);
 if(status)return status+'记录';
 if(e.level==='error')return '错误记录';
 return ['warn','warning'].includes(e.level)?'警告记录':'';
}
function overviewTargets(rows,reqs,label){
 return [...rows.filter(t=>ticketWorking(t)||statusAlert(t.status)).map(t=>node(tkKey(t.id),'工单',t.title,label(t.status),{destination:t.id,...ticketFlags(t)})),
  ...reqs.filter(r=>r.status==='analyzing').map(r=>node(reqKey(r.id),'需求',r.title,'分析中',{activity:'分析中'}))];
}
export function requirementOf(row,overview){return overview.requirements.some(r=>r.id===row.requirement_id)?row.requirement_id:noRequirement}
export function makeFlowScope(data,stage,label){
 const tickets=data.tickets.filter(t=>stage.in_statuses.includes(t.status));
 const root=node('flow:'+stage.key,'SOP',stage.name,'当前项目流程 · 按当前状态筛选',{flowKey:stage.key,activity:activity(tickets.filter(ticketWorking).length)});
 const cards=tickets.map(t=>node(tkKey(t.id),'工单',t.title,label(t.status),{tid:t.id,scope:t.id,gallery:ticketPreviews(t),...ticketFlags(t)}));
 root.gallery=gallery(cards.flatMap(n=>n.gallery));
 return {lanes:[lane('当前阶段',[root]),lane('当前处于此阶段的工单',cards)],edges:cards.map(n=>edge(root.key,n.key,'当前状态')),targets:cards};
}
function appendBranches(graph,branches){
 const keys=new Set(graph.lanes.flatMap(l=>l.nodes.map(n=>n.key))),groups=new Map();
 for(const branch of branches){
  for(const l of branch.lanes)for(const n of l.nodes){
   if(keys.has(n.key))continue;
   keys.add(n.key);if(!groups.has(l.name))groups.set(l.name,[]);groups.get(l.name).push(n);
  }
  graph.edges.push(...branch.edges);
 }
 const edgeKeys=new Set();
 graph.edges=graph.edges.filter(e=>{
  const key=JSON.stringify([e.from,e.to,e.label,e.kind]);
  if(edgeKeys.has(key))return false;
  edgeKeys.add(key);return true;
 });
 for(const [name,nodes] of groups)graph.lanes.push(lane(name,nodes));
 return graph;
}
export function makeOverview(data,scope,label,expanded=new Set()){
 const inputs=(data.attachments||[]).filter(a=>scope==='home'||a.requirements.includes(scope));
 const attached=inputs.map(a=>node('attachment:'+a.path,'输入附件',a.name,'项目文件 · '+a.path,{attachment:a, gallery:[{...fileItem(a.path),attachment:a}]}));
 const sets=new Map(data.requirements.map(r=>[r.id,{id:r.id,title:r.title,status:r.status,items:[]}]));
 for(const t of data.tickets){
  const id=sets.has(t.requirement_id)?t.requirement_id:noRequirement;
  if(!sets.has(id))sets.set(id,{id,title:'未关联需求',items:[]});sets.get(id).items.push(t);
 }
 const reqNode=g=>node(reqKey(g.id),'需求',g.title,g.items.length+' 张工单 · '+g.items.reduce((s,t)=>s+t.artifact_count,0)+' 条产物登记',
  {scope:g.id,gallery:gallery(g.items.flatMap(ticketPreviews)),activity:activity(g.items.filter(ticketWorking).length)||(g.status==='analyzing'?'分析中':'')});
 if(scope==='home'){
  const root=node('project:'+data.project.id,'项目',data.project.name,data.tickets.length+' 张工单',
   {projectRequirements:true,activity:activity(data.tickets.filter(ticketWorking).length)||(data.requirements.some(r=>r.status==='analyzing')?'需求分析中':'')});
  const reqs=[...sets.values()].map(reqNode);
  root.gallery=gallery(reqs.flatMap(n=>n.gallery));
  const edges=reqs.map(r=>edge(root.key,r.key,'包含'));
  for(const n of attached){edges.push(edge(root.key,n.key,'项目附件'));for(const id of n.attachment.requirements)edges.push(edge(n.key,reqKey(id),'需求引用'))}
  const graph={lanes:[lane('项目',[root]),lane('项目附件',attached),lane('需求范围',reqs)],edges,targets:overviewTargets(data.tickets,data.requirements,label)};
  const branches=[];
  for(const r of reqs)if(expanded.has(r.scope))branches.push(makeOverview(data,r.scope,label));
  return branches.length?appendBranches(graph,branches):graph;
 }
 const group=sets.get(scope);if(!group)return {lanes:[],edges:[]};
 const cards=group.items.map(t=>node(tkKey(t.id),t.status==='trashed'?'历史工单':'工单',t.title,
  (t.status==='trashed'?'回收站':label(t.status))+' · '+t.artifact_count+' 条产物登记',{tid:t.id,scope:t.id,gallery:ticketPreviews(t),...ticketFlags(t)}));
 const ids=new Set(group.items.map(t=>t.id)),edges=[],depth=new Map(),deps=new Map();
 for(const t of group.items){
  let raw=t.dependencies;try{if(typeof raw==='string')raw=JSON.parse(raw)}catch{raw=[]}
  const ds=Array.isArray(raw)?raw.filter(k=>ids.has(k)&&k!==t.id):[];deps.set(t.id,ds);
  for(const id of ds)edges.push(edge(tkKey(id),tkKey(t.id),'前置'));
  if(ids.has(t.parent_ticket_id))edges.push(edge(tkKey(t.parent_ticket_id),tkKey(t.id),'子单'));
 }
 // Kahn layering; cycles remain visible as peers, with their registered edges.
 const reverse=new Map(),remaining=new Map(),queue=[];
 for(const [id,ds] of deps){remaining.set(id,ds.length);if(!ds.length)queue.push(id);for(const d of ds){if(!reverse.has(d))reverse.set(d,[]);reverse.get(d).push(id)}}
 for(let i=0;i<queue.length;i++){const id=queue[i];for(const k of reverse.get(id)||[]){depth.set(k,Math.max(depth.get(k)||0,(depth.get(id)||0)+1));remaining.set(k,remaining.get(k)-1);if(!remaining.get(k))queue.push(k)}}
 const ranks=new Map();for(const c of cards){const d=remaining.get(c.tid)?0:depth.get(c.tid)||0;if(!ranks.has(d))ranks.set(d,[]);ranks.get(d).push(c)}
 const r=reqNode(group);delete r.scope;
 if(scope===noRequirement)r.fitGroup=true;else r.requirement=scope;
 for(const c of cards)if(!deps.get(c.tid)?.length)edges.push(edge(r.key,c.key,'包含'));
 for(const n of attached)edges.push(edge(n.key,r.key,'需求引用'));
 return {lanes:[...(attached.length?[lane('引用的附件',attached)]:[]),lane('需求',[r]),...[...ranks].sort((a,b)=>a[0]-b[0]).map(([d,cs])=>lane(d?'后续工单 '+d:'工单',cs))],edges,targets:overviewTargets(group.items,[group],label)};
}
const jobStatus={done:'已完成',failed:'失败',tracking_lost:'本地跟踪中断',running:'生成中',waiting:'排队中',queued:'排队中'};
const actionNames={assign:'派发',complete:'完成',reject:'打回',accept:'验收',blocked:'阻塞',video_gate_reject:'审核打回',video_gate_retry:'重试',video_gate_confirm:'人工确认',cancelled:'已取消',ticket_trashed:'移入回收站'};
export function makeTicket(detail,view,expanded,label,specLabel,versions=[]){
 const t=detail.ticket,tid=t.id,working=ticketWorking(t),root=node(tkKey(tid),'工单',t.title,t.status==='trashed'?'历史 · 回收站':label(t.status),{tid,...ticketFlags(t)});
 const stageTargets=[],jobTargets=[],eventTargets=[];
 const lanes=[lane('工单',[root])],edges=[],groups=new Map();
 const registered=detail.artifacts.map(a=>assetItem(a,tid)),byPath=new Map(registered.filter(n=>n.path).map(n=>[n.path,n]));
 const file=path=>byPath.get(path)||fileItem(path,tid);
 const jobFiles=detail.jobs.filter(j=>safePath(j.result_path)).map(j=>file(j.result_path));
 const web=(detail.previews||[]).map(p=>({preview:p.path,title:'游戏 / 网页预览',source:p.source,key:'preview:'+p.path,
  cover:detail.events.find(e=>e.id===p.source)?.files?.find(path=>mediaKind(path)==='图片')}));
 root.gallery=gallery([...registered,...detail.files.map(f=>file(f.path)),...jobFiles,...web]);
 function add(group,n,source=root.key,relation='登记'){n.tid=tid;if(!groups.has(group))groups.set(group,[]);groups.get(group).push(n);edges.push(edge(source,n.key,relation))}
 if(view==='flow'){
  const stages=new Map(), evidence=new Set();
  // 只承认最近一次进入当前执行态、且明确归组的记录；重试不能点亮上一次阶段。
  const transition=detail.events.findLast(e=>e.to_status);
  const currentStage=working&&transition?.to_status===t.status&&transition.exact?transition.stage:null;
  for(const item of detail.events){const id=item.stage||'@other';if(!stages.has(id))stages.set(id,[]);stages.get(id).push(item)}
  const sop=detail.sop, definitions=new Map((sop?.stages||[]).map(s=>[s.id,s]));
  const statusNames={pending:'未开始',running:'处理中',review:'待人审',done:'已完成',failed:'未通过'};
  const stageKey=id=>'stage:'+id;
  const group=sop?.name||'SOP 阶段', cards=lane(group,[]);
  if(definitions.size)lanes.push(cards);
  for(const id of new Set([...definitions.keys(),...stages.keys()])){
   const key=stageKey(id), def=definitions.get(id), events=stages.get(id)||[], first=events[0];
   const state=def?statusNames[def.status]:id===currentStage?'处理中':'有记录';
   const note=[state,def?.human_gate&&'人审',def?.optional&&'可选',events.length?events.length+' 条事件':''].filter(Boolean).join(' · ');
   const contract=def?[
    def.inputs.length?'输入：'+def.inputs.map(s=>s.kind+(s.required?'':'（可选）')).join('、'):'',
    def.outputs.length?'产出：'+def.outputs.join('、'):''
   ].filter(Boolean):[];
   const activity=state==='处理中'&&state;
   const stage=node(key,'阶段',def?.name||first?.stage_name||first?.stage||'未标注阶段',note,{tid,expand:events.length>0,sopStage:def?.id||first?.stage,activity,contract});
   const eventItems=e=>[...(e.files||[]).map(file),...web.filter(p=>p.source===e.id)];
   stage.gallery=gallery(events.flatMap(eventItems));
   if(def){
    cards.nodes.push(stage);
    if(id===sop.entry)edges.push(edge(root.key,key,'流程入口'));
   }else add(definitions.size?'其他历史记录':group,stage,root.key,'有记录');
   if(stage.activity||def?.status==='review')stageTargets.push(stage);
   for(const e of events){
    const warn=eventAlert(e);if(!warn&&!expanded.has(key))continue;
    const spec=e.action.startsWith('openspec_'),title=spec?specLabel('',e.action):actionNames[e.action]||e.action;
    const record=node('event:'+e.id,spec?'OpenSpec':'事件',title||e.action,[e.created_at,e.agent].filter(Boolean).join(' · '),{event:e,parentStage:key,warn});
    if(warn)eventTargets.push(record);
    if(!expanded.has(key))continue;
    record.gallery=gallery(eventItems(e));add('阶段事件',record,key,e.exact?'阶段记录':'时间轴归组');
    for(const path of e.files||[]){
     const fileKey='file:'+path,kind=mediaKind(path);
     if(evidence.has(fileKey))edges.push(edge('event:'+e.id,fileKey,'引用文件'));
     else{evidence.add(fileKey);add('事件引用的产物',node(fileKey,kind,path.split('/').at(-1),'时间轴引用 · 当前文件',{...file(path)}), 'event:'+e.id,'引用文件')}
    }
   }
  }
  for(const link of sop?.edges||[]){
   const label=link.kind==='artifact'?'产物：'+link.artifact+(link.required?'':'（可选）'):link.kind==='rework'?'未通过 · 返工':'下一阶段';
   edges.push({...edge(stageKey(link.from),stageKey(link.to),label),kind:link.kind});
  }
  for(const j of detail.jobs){
   const job=node('job:'+j.id,'生成任务',(j.engine||j.provider||j.kind)+' · '+(jobStatus[j.status]||j.status),j.id,{job:j,activity:j.status==='running'&&'生成中',warn:j.status==='tracking_lost'?'跟踪中断':statusAlert(j.status)});
   if(safePath(j.result_path))job.gallery=[file(j.result_path)];
   add('生成任务',job,root.key,'派发');if(job.activity||job.warn)jobTargets.push(job);
  }
 } else if(view==='assets'){
  // Multiple registrations at a mutable workspace path are not multiple file revisions.
  const paths=new Map();for(const a of detail.artifacts){
   const groupKey=a.path?'path:'+a.path:'art:'+a.id;
   if(!paths.has(groupKey))paths.set(groupKey,[]);paths.get(groupKey).push(a);
  }
  for(const records of paths.values()){
   const a=records[records.length-1],kind=mediaKind(a.path||'');
   add(kind,node('art:'+a.id,kind==='文档与记录'?(a.kind||a.type||'产物'):kind,a.name||a.path||a.id,
    [a.produced_by,records.length>1?records.length+' 次登记 · 当前文件':a.kind||a.type].filter(Boolean).join(' · '),{asset:a,records,path:a.path,media:kind}));
  }
  for(const f of detail.files){if(paths.has('path:'+f.path))continue;const kind=mediaKind(f.path);
   add(kind,node('file:'+f.path,kind,f.path.split('/').at(-1),'时间轴引用 · 当前文件',{path:f.path,media:kind,source:f.source}),root.key,'时间轴引用')}
  const known=new Set([...byPath.keys(),...detail.files.map(f=>f.path)]);
  for(const f of jobFiles){if(known.has(f.path))continue;known.add(f.path);add(f.media,node('file:'+f.path,f.media,f.title,'生成任务落盘文件',f),root.key,'任务结果')}
  for(const p of web)add('可玩预览',node(p.key,'网页','打开游戏 / 网页预览','当前环境 · 非历史构建快照',{preview:p.preview,source:p.source,cover:p.cover}),root.key,'曾记录预览');
 } else {
  let previous=null;
  for(const v of versions){const key='spec:'+v.version;add('规范版本',node(key,'OpenSpec','规范 v'+v.version,v.change_summary||v.created_at||'版本登记',{version:v}),previous||root.key,previous?'下一次保存':'保存版本');previous=key}
 }
 for(const [group,nodes] of groups)lanes.push(lane(group,nodes));
 eventTargets.sort((a,b)=>(b.event.created_at||'').localeCompare(a.event.created_at||''));
 return {lanes,edges,targets:[...stageTargets,...(root.warn?[root]:[]),...jobTargets,...(root.activity?[root]:[]),...eventTargets]};
}
export function withTicketBranches(graph,details,expandedFor,label,specLabel){
 const branches=[];
 for(const card of graph.lanes.flatMap(l=>l.nodes)){
  if(!card.tid||!details.has(card.tid))continue;
  const tid=card.tid,branch=makeTicket(details.get(tid),'flow',expandedFor(tid),label,specLabel);
  const keyFor=key=>key===card.key?key:inlineKey(tid,key);
  const qualify=n=>({...n,key:keyFor(n.key),localKey:n.key,parentStage:n.parentStage?keyFor(n.parentStage):undefined});
  branches.push({lanes:branch.lanes.map(l=>lane(l.name,l.nodes.filter(n=>n.key!==card.key).map(qualify))),
   edges:branch.edges.map(e=>({...e,from:keyFor(e.from),to:keyFor(e.to)}))});
  graph.targets.push(...branch.targets.filter(n=>n.key!==card.key).map(qualify));
 }
 return branches.length?appendBranches(graph,branches):graph;
}
export function makeStageScope(graph,key){
 const nodes=graph.lanes.flatMap(l=>l.nodes),root=nodes.find(n=>n.key===key);
 if(!root)return null;
 const records=new Set(nodes.filter(n=>n.parentStage===key).map(n=>n.key));
 const keys=new Set([key,...records,...graph.edges.filter(e=>records.has(e.from)).map(e=>e.to)]);
 const lanes=[lane('SOP 阶段',[{...root,expand:false}]),...graph.lanes.map(l=>lane(l.name,l.nodes.filter(n=>n.key!==key&&keys.has(n.key))))];
 return {lanes,edges:graph.edges.filter(e=>keys.has(e.from)&&keys.has(e.to)),targets:graph.targets.filter(n=>keys.has(n.key))};
}
