import { uiNode } from './dom/list-controls.js';
import { createPreviews } from './canvas-previews.js';

const ns='http://www.w3.org/2000/svg';
const control='button,select,a,input,textarea,[contenteditable="true"]';
export function stageButton(text,fn,cls='pc-button'){
 const b=uiNode('button',cls,text);b.type='button';b.addEventListener('click',fn);return b;
}
export function createStage(host,graph,handlers){
 const field=uiNode('div','pc-field'),world=uiNode('div','pc-world'),wires=document.createElementNS(ns,'svg');
 field.tabIndex=0;field.setAttribute('aria-label','画布，方向键平移，F 适配，滚轮缩放');
 wires.setAttribute('aria-hidden','true');world.append(wires);field.append(world);host.append(field);
 const nodes=new Map(),links=new Map();
 const previews=createPreviews(field,handlers.previews);
 for(const l of graph.lanes){
  if(!l.nodes.length)continue;
  const col=uiNode('section','pc-lane'),heading=uiNode('h3','pc-lane-title',l.name+'  /  '+l.nodes.length);col.append(heading);
  for(const n of l.nodes){
   const c=uiNode('article','pc-node'+(n.warn?' pc-warning':''));c.dataset.key=n.key;c.tabIndex=-1;
   const tag=uiNode('small','pc-kind',n.kind),h=uiNode('h4','',n.title),note=uiNode('p','',n.note),actions=uiNode('div','pc-actions');
   c.append(tag,h,note);
   if(n.contract?.length){
    const contract=uiNode('div','pc-stage-contract');
    for(const line of n.contract)contract.append(uiNode('p','',line));
    c.append(contract);
   }
   c.append(actions);nodes.set(n.key,c);
   if(n.warn)tag.append(uiNode('span','pc-alert-label',n.warn));
   if(n.activity){
    c.classList.add('pc-working');tag.append(uiNode('span','pc-activity',n.activity));
    const ring=document.createElementNS(ns,'svg'),segment=document.createElementNS(ns,'rect');
    ring.setAttribute('class','pc-activity-ring');ring.setAttribute('aria-hidden','true');
    segment.setAttribute('width','100%');segment.setAttribute('height','100%');
    segment.setAttribute('rx','6');segment.setAttribute('pathLength','100');ring.append(segment);c.append(ring);
   }
   previews.mount(c,note,n);
   if(n.projectRequirements)actions.append(stageButton('查看项目需求',handlers.projectRequirements));
   if(n.requirement)actions.append(stageButton('打开需求详情',()=>handlers.requirement(n.requirement)));
   if(n.fitGroup)actions.append(stageButton('查看全部工单',fit));
   if(n.scope){
    const open=handlers.branchOpen(n),name=n.kind==='需求'?'需求':'工作流';
    const toggle=stageButton((open?'收起':'展开')+name,()=>handlers.toggleBranch(n,toggle));
    toggle.title=open?'在当前画布收起下级':'在当前画布展开下级';
    toggle.setAttribute('aria-expanded',String(open));
    actions.append(toggle,stageButton('进入'+name,()=>handlers.enter(n),'pc-button pc-enter'));
   }
   if(n.attachment)actions.append(stageButton('查看附件',()=>handlers.inspect(n)));
   if(n.expand){
    const open=handlers.recordsOpen(n),toggle=stageButton(open?'收起记录':'展开记录',()=>handlers.toggleRecords(n));
    toggle.setAttribute('aria-expanded',String(open));
    actions.append(toggle,stageButton('进入阶段',()=>handlers.enter(n),'pc-button pc-enter'));
   }
   if(n.flowKey||n.sopStage)actions.append(stageButton('查看现行流程',()=>handlers.flow(n)));
   if(n.asset||n.path||n.preview||n.event||n.job||n.version)actions.append(stageButton(n.preview?'打开预览':n.event||n.job?'查看记录':n.version?'查看快照':'查看产物',()=>handlers.inspect(n)));
   if(n.tid)actions.append(stageButton('定位到工单',()=>handlers.ticket(n),'pc-button pc-locate'));
   // 首项是该节点的主操作；双击卡片和键盘沿用按钮，不重复维护导航规则。
   const primary=actions.firstElementChild;
   if(primary){
    c.setAttribute('aria-label',n.kind+'：'+n.title);c.title='双击：'+primary.textContent;
    c.addEventListener('dblclick',e=>{if(e.button===0&&!e.target.closest(control)){e.preventDefault();primary.click()}});
    c.addEventListener('keydown',e=>{if(e.target===c&&e.key==='Enter'&&!e.repeat){e.preventDefault();primary.click()}});
   }
   col.append(c);
  }
  world.append(col);
 }
 const sopTypes={next:'阶段顺序',artifact:'产物依赖',rework:'返工分支'};
 const visibleTypes=new Set();
 for(const e of graph.edges){
  if(!nodes.has(e.from)||!nodes.has(e.to))continue;
  const path=document.createElementNS(ns,'path'),title=document.createElementNS(ns,'title');
  const type=Object.hasOwn(sopTypes,e.kind)?e.kind:null;
  if(type)visibleTypes.add(type);
  title.textContent=e.label;path.append(title);path.setAttribute('class',type?'pc-edge pc-sop-'+type:e.label==='前置'?'pc-dep':'pc-edge');
  path.setAttribute('marker-end','url(#pc-arrow)');wires.append(path);links.set(path,e);
 }
 const defs=document.createElementNS(ns,'defs');defs.innerHTML='<marker id="pc-arrow" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="5" markerHeight="5" orient="auto"><path d="M0 0L8 4 0 8Z" fill="context-stroke"/></marker>';wires.prepend(defs);
 let x=18,y=18,z=1;const fingers=new Map(),pending=new Set();
 function paint(){world.style.transform='translate('+x+'px,'+y+'px) scale('+z+')';out.value=Math.round(z*100)+'%'}
 function edges(){
  const w=world.getBoundingClientRect(),rects=new Map();
  for(const [k,c] of nodes){const r=c.getBoundingClientRect();rects.set(k,{l:(r.left-w.left)/z,r:(r.right-w.left)/z,c:(r.top+r.height/2-w.top)/z})}
  for(const [path,e] of links){const a=rects.get(e.from),b=rects.get(e.to);let m=(a.r+b.l)/2;
   if(a.l===b.l){
    const right=e.kind==='artifact'||e.kind==='rework',start=right?a.r:a.l,end=right?b.r:b.l;
    const bend=start+(e.kind==='rework'?45:right?24:-24);
    path.setAttribute('d',`M${start} ${a.c} C${bend} ${a.c}, ${bend} ${b.c}, ${end} ${b.c}`);
   }else path.setAttribute('d','M'+a.r+' '+a.c+' C'+m+' '+a.c+', '+m+' '+b.c+', '+b.l+' '+b.c)}
 }
 function zoom(next,cx,cy){const v=Math.max(.18,Math.min(2.5,next));x=cx-(cx-x)*v/z;y=cy-(cy-y)*v/z;z=v;paint()}
 function fit(){z=Math.max(.18,Math.min(1.16,(field.clientWidth-32)/Math.max(1,world.offsetWidth),(field.clientHeight-60)/Math.max(1,world.offsetHeight)));x=(field.clientWidth-world.offsetWidth*z)/2;y=Math.max(12,(field.clientHeight-30-world.offsetHeight*z)/2);paint()}
 function focus(key){const c=nodes.get(key);if(!c)return false;
  for(const n of nodes.values())n.classList.toggle('pc-selected',n===c);
  const r=c.getBoundingClientRect(),wr=world.getBoundingClientRect();
  const cx=(r.left+r.width/2-wr.left)/z,cy=(r.top+r.height/2-wr.top)/z;
  z=Math.min(Math.max(1,z),1.15,Math.max(.18,(field.clientWidth-24)/c.offsetWidth));x=field.clientWidth/2-cx*z;y=field.clientHeight/2-cy*z;paint();c.focus({preventScroll:true});return true;
 }
 const controls=uiNode('div','pc-camera'),out=uiNode('output','');controls.append(stageButton('−',()=>zoom(z/1.2,field.clientWidth/2,field.clientHeight/2)),out,
  stageButton('＋',()=>zoom(z*1.2,field.clientWidth/2,field.clientHeight/2)),stageButton('适配',fit));
 controls.firstChild.setAttribute('aria-label','缩小');controls.children[2].setAttribute('aria-label','放大');field.append(controls);
 if(visibleTypes.size){
  const legend=uiNode('div','pc-sop-legend');legend.setAttribute('aria-label','工作流连线图例');
  for(const [type,label] of Object.entries(sopTypes)){
   if(visibleTypes.has(type))legend.append(uiNode('span','pc-sop-'+type,label));
  }
  field.append(legend);
 }
 field.addEventListener('wheel',e=>{e.preventDefault();const b=field.getBoundingClientRect();zoom(z*Math.exp(-Math.sign(e.deltaY)*.12),e.clientX-b.left,e.clientY-b.top)},{passive:false});
 field.addEventListener('pointerdown',e=>{
  if(e.button!==0)return;
  const face=e.target.closest('.pc-preview-face'),card=e.target.closest('.pc-node');
  if(!face&&e.target.closest(control+',.pc-camera'))return;
  fingers.set(e.pointerId,[e.clientX,e.clientY]);
  if(!face){e.preventDefault();if(e.isPrimary)(card||field).focus({preventScroll:true})}
  if(card&&fingers.size===1){
   // 保持抬起时的目标是卡片或预览按钮，浏览器才能派发原生 click / dblclick。
   pending.add(e.pointerId);(face||card).setPointerCapture(e.pointerId);return;
  }
  for(const id of fingers.keys())field.setPointerCapture(id);
  pending.clear();
 });
 field.addEventListener('pointermove',e=>{
  if(!fingers.has(e.pointerId))return;
  const before=[...fingers.values()],p=fingers.get(e.pointerId);
  if(pending.has(e.pointerId)){
   if(Math.hypot(e.clientX-p[0],e.clientY-p[1])<5)return;
   pending.delete(e.pointerId);field.setPointerCapture(e.pointerId);field.focus({preventScroll:true});
  }
  fingers.set(e.pointerId,[e.clientX,e.clientY]);
  if(fingers.size===1){x+=e.clientX-p[0];y+=e.clientY-p[1];paint()}
  else if(fingers.size===2){const after=[...fingers.values()],dist=a=>Math.hypot(a[0][0]-a[1][0],a[0][1]-a[1][1]),r=field.getBoundingClientRect();
   x+=(e.clientX-p[0])/2;y+=(e.clientY-p[1])/2;zoom(z*dist(after)/Math.max(1,dist(before)),(after[0][0]+after[1][0])/2-r.left,(after[0][1]+after[1][1])/2-r.top)}
 });
 field.onpointerup=field.onpointercancel=e=>{fingers.delete(e.pointerId);pending.delete(e.pointerId)};
 field.onlostpointercapture=e=>{if(e.target===field)fingers.delete(e.pointerId)};
 field.onkeydown=e=>{if(e.target.closest('button,select'))return;
  if(e.key.toLowerCase()==='f'){fit();e.preventDefault();return}
  const d={ArrowLeft:[55,0],ArrowRight:[-55,0],ArrowUp:[0,55],ArrowDown:[0,-55]}[e.key];if(d){e.preventDefault();x+=d[0];y+=d[1];paint()}};
 paint();edges();
 const resize=new ResizeObserver(()=>{if(field.isConnected&&field.clientWidth)edges()});resize.observe(world);resize.observe(field);
 return {focus,fit,dispose(){resize.disconnect();previews.dispose()},camera:()=>({x,y,z,selected:world.querySelector('.pc-selected')?.dataset.key}),restore(c){if(c){x=c.x;y=c.y;z=c.z;paint();nodes.get(c.selected)?.classList.add('pc-selected')}}};
}
