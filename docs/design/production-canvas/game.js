// Offline, read-only snapshot. IDs for saved views are separate from ADS object IDs.
'use strict';
const $ = id => document.getElementById(id);
const project = 'PRJ-20261110-46e015', redo = 'TK-20261128-572764';
const oldReq = 'REQ-20261110-a8d042', newReq = 'REQ-20261128-2379c9';
const shots = '../../screenshots/20261128-webracing-';
const archive = '../../20261128_01_WebRacing3D工单重做验收.html';
const short = id => id.split('-').at(-1);
const oldId = tail => 'TK-20261110-' + tail;
const rows = [
 ['48b6af','初始化项目脚手架与技术栈','已部署',[]],
 ['c4c38e','构建 3D 环形赛道场景','阻塞',['48b6af']],
 ['de9d1d','实现玩家赛车与第三人称跟随视角','已部署',['48b6af']],
 ['6fd2a6','实现基础车辆物理系统','待处理',['c4c38e','de9d1d']],
 ['b321fc','实现计时与圈数系统','待处理',['c4c38e','de9d1d']],
 ['662fb6','实现基础游戏 UI','待处理',['6fd2a6','b321fc']]
];
const tickets = Object.fromEntries(rows.map(([id,name,status,deps])=>[oldId(id),{name,status,deps:deps.map(oldId)}]));
tickets[redo]={name:'WebRacing3D 重做：可驾驶的 3D 山谷环赛与单圈计时',status:'已部署',deps:[]};
const scopes = {project:'项目总览',[oldReq]:'核心玩法验证',[newReq]:'独立工单'};
const titleOf = id => scopes[id] || (id===redo?'山谷环赛重做':tickets[id].name);
const belongs = id => id===redo?newReq:oldReq;
const esc = v => String(v).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const btn = (name,act,key,primary=false) => '<button data-act="'+act+'" data-key="'+esc(key)+'"'+(act==='toggle'?' aria-expanded="'+expanded.has(key)+'"':'')+(primary?' class="primary"':'')+'>'+esc(name)+'</button>';
const go = (id,label='进入子画布')=>btn(label,'scope',id,true);
const info = (id,label='查看依据')=>btn(label,'detail',id);
const buildId='build:9f204e54c1ac0391';
const details = {
 source:['开发与修复','工单提交 · '+redo,'这四次源码提交属于同一张工单。提交记录说明改了什么，不能据此计算游戏发布了几版。',['51bd3a1 · 接通游戏入口','d18e174 · 修正过门结算与成绩持久化','de23ff2 · 修复窄屏开局布局与遮挡','3776d54 · 修正测试文件里的坐标类型']],
 recovery:['检查点恢复','CP-20261128-9ef7e1','曾从本工单检查点恢复测试文件及笔记（2d74e9d），游戏源码未被覆盖。留档能证明这次恢复，不能给每个阶段补造运行批次。'],
 tests:['源码验证','工单自动测试 + 独立过线复验','最终源码通过类型检查，工单的 7 项测试全部通过。另用生产物理独立复验中心、左、右三种车道，均在穿过可见标线时结算。'],
 [buildId]:['已核验的 Web 构建','HTML SHA-256 前缀 · 9f204e54c1ac0391','TestAgent 完成 Vite 构建。验收时在临时目录重新构建，开发预览的 HTML 和生产资源逐字节一致。',['脚本入口：assets/index-BfmehXGl.js','来源工单：'+redo,'下方截图是对构建的验证证据，不是构建本身。']],
 acceptance:['产品验收与部署','ProductAgent · 195285a','第一次验收遗漏了之前的源码变更。补齐本工单的源码清单和五条命令记录后，再次验收为 9/10，通过；最终由 DeployAgent 置为已部署。'],
 auto:['H5 自动试玩留档','TestAgent · f0a4dd3','本工单提交中的开赛前截图。它证明自动试玩留下了这个画面；驾驶和完赛表现另看独立复验。',null,'ticket-h5'],
 desktop:['桌面驾驶复验','独立验收 · 桌面','在工单开发预览中用键盘驾驶、过检查点、完赛和重置时留存的画面。不是 TestAgent 自动截图。',null,'desktop'],
 mobile:['手机触控复验','独立验收 · 390 × 844','竖屏使用双指同时给油和转向，复验窄屏布局。与桌面复验指向同一份已核验构建。',null,'mobile']
};
let scope='project', expanded=new Set(), views=new Map(), layout, worldW=0,worldH=0;
let camera={x:0,y:0,z:1},drag=null;
const compact=matchMedia('(max-width:760px)');
const node=(id,cap,name,desc,actions,extra={})=>({id,cap,name,desc,actions,...extra});
const edge=(a,b,label,kind='dep')=>({a,b,label,kind});
const oldNodes=Object.keys(tickets).filter(id=>id!==redo);
const requirementCard=(id,ids)=>{
 const open=expanded.has(id),isOld=id===oldReq;
 return node(id,'需求 / '+short(id),titleOf(id),isOld?'6 张工单 · 2 已部署 / 1 阻塞 / 3 待处理':'1 张重做工单 · 已部署',
   btn(open?'收起摘要':'展开摘要','toggle',id)+go(id),{accent:isOld?'#edc494':'#97dcd2',list:open?ids.map(k=>[titleOf(k),tickets[k].status]):null});
};
const cardForTicket=(id,focus=false)=>{
 const t=tickets[id];return node(id,'工单 / '+short(id),titleOf(id),t.status+' · '+(id===redo?'整体验收工单':('登记前置 '+t.deps.length+' 张')),focus?info(id,'工单信息'):go(id,'进入工单'),{accent:t.status==='阻塞'?'#f3cb93':t.status==='已部署'?'#b6e99f':'#a7b6ca'});
};
const buildCard=()=>node(buildId,'交付产物 / BUILD','可玩的 Web 构建','HTML 指纹 · 9f204e54c1ac0391',info(buildId,'查看构建来源'),{img:'desktop',alt:'验收时的桌面驾驶画面',accent:'#8bd9d3'});
const gallery=()=>node('gallery','验收证据 / CAPTURES','三张试玩截图','1 张工单自动截图，2 张独立复验。',info('auto','自动留档')+info('desktop','桌面')+info('mobile','手机'),{accent:'#c2b2ef'});
function ownerOf(id){return Object.hasOwn(tickets,id)?id:[buildId,'source','tests','gallery','acceptance'].includes(id)?redo:null}
let located=null;
const panel=createTicketLocator({projectName:'WebRacing3D',tickets:Object.fromEntries(Object.entries(tickets).map(([id,t])=>[id,{...t,group:titleOf(belongs(id))}])),locate(id,from){
 const dest=from||{scope:belongs(id),node:id};openScope(dest.scope);
 const target=$('nodes').querySelector('[data-id="'+dest.node+'"]');if(!target)return;
 $('nodes').querySelector('.located-node')?.classList.remove('located-node');located={scope,node:dest.node};target.classList.add('located-node');
 if(compact.matches)target.scrollIntoView({block:'center'});else{camera.z=limit(Math.min(Math.max(.9,camera.z),($('scene').clientHeight-28)/target.offsetHeight));camera.x=$('scene').clientWidth/2-(target.offsetLeft+target.offsetWidth/2)*camera.z;camera.y=$('scene').clientHeight/2-(target.offsetTop+target.offsetHeight/2)*camera.z;paintCamera()}
 target.focus({preventScroll:true});$('foot').textContent='已定位：'+target.querySelector('h3').textContent;
}});
$('boardOpen').onclick=()=>panel.open(Object.hasOwn(tickets,scope)?scope:scope===oldReq?oldNodes[0]:redo);
function locateTicket(nodeId){
 const owner=ownerOf(nodeId);if(!owner)return;
 const n=layout.cols.flat().find(item=>item.id===nodeId);panel.open(owner,{scope,node:nodeId,label:n.name});
}
function model(){
 if(scope==='project')return {level:'01 / PROJECT',title:'项目总览',hint:'展开需求看工单摘要；进入子画布看依赖和交付。',foot:'归属线连接需求；右侧只列此次重做核验的构建。',widths:[174,281,245],
  cols:[[node(project,'项目 / ROOT','WebRacing3D','2 个需求分组，共 7 张工单。','')],[requirementCard(oldReq,oldNodes),requirementCard(newReq,[redo])],[buildCard()]],
  edges:[edge(project,oldReq,'包含','owns'),edge(project,newReq,'包含','owns'),edge(newReq,buildId,'1 单交付','output')]};
 if(scope===oldReq)return {level:'02 / REQUIREMENT',title:'核心玩法验证',hint:'箭头从前置工单指向依赖它的工单。两条路径会合时仍是同一张工单。',foot:'6 张真实工单 · 8 条登记依赖 · 2026.11.28 快照',widths:[179,185,180,172],
  cols:[[oldNodes[0]],[oldNodes[1],oldNodes[2]],[oldNodes[3],oldNodes[4]],[oldNodes[5]]].map(col=>col.map(k=>cardForTicket(k))),
  edges:oldNodes.flatMap(id=>tickets[id].deps.map(k=>edge(k,id,'前置')))};
 if(scope===newReq)return {level:'02 / REQUIREMENT',title:'独立工单',hint:'数据库将重做单挂在此需求下。它延续原型目标，未登记为旧工单的子单或依赖。',foot:'工单 → 可玩构建 → 试玩证据',widths:[219,245,225],cols:[[cardForTicket(redo)],[buildCard()],[gallery()]],edges:[edge(redo,buildId,'交付','output'),edge(buildId,'gallery','经试玩','evidence')]};
 if(scope===redo)return {level:'03 / TICKET',title:'山谷环赛重做',hint:'同一工单的执行与交付。此图按验收留档整理；未登记的运行编号不补造。',foot:'源码提交 ≠ 游戏版本　·　桌面和手机截图验证同一构建',widths:[210,225,228],
  cols:[[node('source','开发 / DevAgent','开发与修复','入口、物理、窄屏与测试类型经历多次修正。',info('source','看 4 次源码提交')+info('recovery','看恢复记录'))],
  [node('tests','验证 / TEST','源码与过线验证','类型检查通过 · 工单测试 7/7。',info('tests')),buildCard()],
  [node('acceptance','验收 / ProductAgent','验收通过 · 已部署','补齐证据后，产品验收 9/10。',info('acceptance')),gallery()]],
  edges:[edge('source','tests','验证','evidence'),edge('source',buildId,'构建','output'),edge('tests','acceptance','作依据','evidence'),edge(buildId,'gallery','经试玩','evidence')]};
 const before=tickets[scope].deps,after=oldNodes.filter(k=>tickets[k].deps.includes(scope));
 const cols=[...(before.length?[before.map(k=>cardForTicket(k))]:[]),[cardForTicket(scope,true)],...(after.length?[after.map(k=>cardForTicket(k))]:[])];
 return {level:'03 / TICKET',title:titleOf(scope),hint:'聚焦此工单的一跳依赖。未载入该单的运行和产物留档。',foot:'前置 '+before.length+' 张 · 后续 '+after.length+' 张',widths:cols.map(()=>215),cols,edges:[...before.map(k=>edge(k,scope,'前置')),...after.map(k=>edge(scope,k,'前置'))]};
}
function setChrome(){
 const path=scope==='project'?['project']:scopes[scope]?['project',scope]:['project',belongs(scope),scope];
 $('crumbs').innerHTML=path.map((k,i)=>'<button data-act="scope" data-key="'+k+'" '+(k===scope?'aria-current="page"':'')+'>'+esc(titleOf(k))+'</button>').join('<span aria-hidden="true">›</span>');
 const row=(id,depth,icon,count='')=>'<button class="treeRow '+depth+(scope===id?' active':'')+'" data-act="scope" data-key="'+id+'" '+(scope===id?'aria-current="page"':'')+'><span aria-hidden="true">'+icon+'</span>'+esc(titleOf(id))+'<span class="count">'+count+'</span></button>';
 $('tree').innerHTML=row('project','','▦')+[oldReq,newReq].map(id=>row(id,'sub',path.includes(id)?'▾':'›',id===oldReq?'6':'1')+(path.includes(id)?(id===oldReq?oldNodes:[redo]).map(k=>row(k,'leaf','·')).join(''):'')).join('');
 $('level').textContent=layout.level;$('title').textContent=layout.title;$('hint').textContent=layout.hint;$('foot').textContent=layout.foot;
}
function paintCamera(){if(compact.matches)return;$('world').style.transform='translate('+camera.x+'px,'+camera.y+'px) scale('+camera.z+')';$('pct').textContent=Math.round(camera.z*100)+'%'}
const limit=v=>Math.max(.34,Math.min(1.7,v));
function fit(){const s=$('scene');camera.z=limit(Math.min((s.clientWidth-28)/worldW,(s.clientHeight-46)/worldH,1.18));camera.x=(s.clientWidth-worldW*camera.z)/2;camera.y=(s.clientHeight-24-worldH*camera.z)/2;paintCamera()}
function draw(reset=false){
 layout=model();setChrome();
 const flat=layout.cols.flat(), names=Object.fromEntries(flat.map(n=>[n.id,n.name]));
 $('nodes').innerHTML=flat.map(n=>{
  const relText={'包含':'归属','1 单交付':'来源需求','前置':'前置工单','交付':'来源工单','经试玩':'验证的构建','验证':'验证对象','构建':'来自','作依据':'验收依据'};
  const incoming=layout.edges.filter(e=>e.b===n.id).map(e=>relText[e.label]+'：'+esc(names[e.a])).join('；');
  const actions=n.actions+(ownerOf(n.id)?btn('定位到工单','ticket',n.id):'');
  return '<article tabindex="-1" class="node'+(located?.scope===scope&&located.node===n.id?' located-node':'')+'" data-id="'+n.id+'" style="--accent:'+(n.accent||'#c1f2a9')+'"><div class="cap">'+esc(n.cap)+'</div><h3>'+esc(n.name)+'</h3><p>'+esc(n.desc)+'</p>'+(n.img?'<img class="shot" src="'+shots+n.img+'.png" alt="'+esc(n.alt)+'">':'')+(n.list?'<ul>'+n.list.map(([k,s])=>'<li>'+esc(k)+' <span>'+esc(s)+'</span></li>').join('')+'</ul>':'')+(actions?'<div class="buttons">'+actions+'</div>':'')+'<div class="rel">'+incoming+'</div></article>';
 }).join('');
 if(compact.matches)return;
 const pos={},gap=70,pad=12,vgap=22;
 const cols=layout.cols.map((col,i)=>col.map(n=>{const el=$('nodes').querySelector('[data-id="'+n.id+'"]');el.style.width=layout.widths[i]+'px';return {el,id:n.id,w:layout.widths[i],h:el.offsetHeight}}));
 const heights=cols.map(col=>col.reduce((a,b)=>a+b.h,0)+(col.length-1)*vgap),maxH=Math.max(...heights);
 let x=pad;cols.forEach((col,i)=>{let y=pad+(maxH-heights[i])/2;col.forEach(p=>{p.x=x;p.y=y;pos[p.id]=p;p.el.style.left=x+'px';p.el.style.top=y+'px';y+=p.h+vgap});x+=layout.widths[i]+gap});
 worldW=x-gap+pad;worldH=maxH+pad*2;
 $('world').style.width=worldW+'px';$('world').style.height=worldH+'px';
 const colors={dep:'#acbbc8',owns:'#8f9e98',output:'#91cec3',evidence:'#c1afd9'};
 $('edges').setAttribute('width',worldW);$('edges').setAttribute('height',worldH);
 $('edges').innerHTML='<defs>'+Object.entries(colors).map(([key,c])=>'<marker id="arrow-'+key+'" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="6" markerHeight="6" orient="auto"><path fill="'+c+'" d="M0 0L8 4L0 8Z"/></marker>').join('')+'</defs>'+layout.edges.map(e=>{
  const a=pos[e.a],b=pos[e.b],sx=a.x+a.w,ex=b.x-2;
  const siblings=layout.edges.filter(r=>r.a===e.a),inputs=layout.edges.filter(r=>r.b===e.b);
  const sy=a.y+a.h*(siblings.indexOf(e)+1)/(siblings.length+1),ey=b.y+b.h*(inputs.indexOf(e)+1)/(inputs.length+1),mx=(sx+ex)/2,my=(sy+ey)/2;
  const label=scope!==oldReq;
  return '<path d="M'+sx+' '+sy+' C '+mx+' '+sy+', '+mx+' '+ey+', '+ex+' '+ey+'" fill="none" stroke="'+colors[e.kind]+'" stroke-width="1.6" '+(e.kind==='owns'?'stroke-dasharray="3 3"':'')+' marker-end="url(#arrow-'+e.kind+')"/>'+(label?'<text x="'+mx+'" y="'+(my-5)+'" fill="'+colors[e.kind]+'" stroke="#141a1c" stroke-width="4" paint-order="stroke" text-anchor="middle" font-size="10">'+e.label+'</text>':'');
 }).join('');
 if(reset)fit();else paintCamera();
}
function openScope(next){
 if(next===scope)return;
 const trigger=document.activeElement;
 views.set(scope,{camera:{...camera},scroll:window.scrollY,key:trigger?.dataset.key,act:trigger?.dataset.act});
 scope=next;const saved=views.get(scope);if(saved)camera={...saved.camera};draw(!saved);
 const focus=(saved?.key&&Array.from($('nodes').querySelectorAll('button')).find(el=>el.dataset.key===saved.key&&el.dataset.act===saved.act))||$('crumbs').lastElementChild;
 focus.focus({preventScroll:true});window.scrollTo(0,saved?.scroll||0);
}
function showDetail(id){
 const t=tickets[id];
 const [name,ref,desc,lines,img]=details[id]||[t.name,id,'状态：'+t.status+'。归属需求：'+belongs(id)+'。已登记的工单依赖见所在需求画布。'];
 $('detailBody').innerHTML='<h2>'+esc(name)+'</h2><div class="ref">'+esc(ref)+'</div><p>'+esc(desc)+'</p>'+(lines?'<ul>'+lines.map(l=>'<li>'+esc(l)+'</li>').join('')+'</ul>':'')+(img?'<img src="'+shots+img+'.png" alt="'+esc(name)+'">':'')+(!t?'<p>'+ (scope!==redo?btn('查看工单执行图','source',redo,true)+'　':'')+'<a href="'+archive+'" target="_blank" rel="noopener">阅读验收记录 ↗</a></p>':'');
 $('detail').showModal();
}
document.addEventListener('click',e=>{const el=e.target.closest('[data-act]');if(!el)return;const {act,key}=el.dataset;
 if(act==='scope')openScope(key);
 if(act==='detail')showDetail(key);
 if(act==='ticket')locateTicket(key);
 if(act==='source'){$('detail').close();openScope(key)}
 if(act==='toggle'){expanded.has(key)?expanded.delete(key):expanded.add(key);draw(true);$('nodes').querySelector('[data-act="toggle"][data-key="'+key+'"]').focus({preventScroll:true})}
});
$('close').onclick=()=>$('detail').close();
function zoom(by,x=$('scene').clientWidth/2,y=$('scene').clientHeight/2){const nz=limit(camera.z*by);camera.x=x-(x-camera.x)*nz/camera.z;camera.y=y-(y-camera.y)*nz/camera.z;camera.z=nz;paintCamera()}
$('minus').onclick=()=>zoom(1/1.18);$('plus').onclick=()=>zoom(1.18);$('fit').onclick=fit;
const scene=$('scene');scene.addEventListener('wheel',e=>{if(compact.matches)return;e.preventDefault();const r=scene.getBoundingClientRect();zoom(e.deltaY<0?1.1:1/1.1,e.clientX-r.left,e.clientY-r.top)},{passive:false});
scene.onpointerdown=e=>{if(compact.matches||e.button!==0||e.target.closest('.node'))return;drag={x:e.clientX-camera.x,y:e.clientY-camera.y};scene.setPointerCapture(e.pointerId)};
scene.onpointermove=e=>{if(drag){camera.x=e.clientX-drag.x;camera.y=e.clientY-drag.y;paintCamera()}};
scene.onpointerup=scene.onpointercancel=scene.onlostpointercapture=()=>{drag=null};
scene.onkeydown=e=>{if(e.target!==scene||compact.matches)return;if(e.key.toLowerCase()==='f')fit();else if(['ArrowUp','ArrowDown','ArrowLeft','ArrowRight'].includes(e.key)){e.preventDefault();camera.x+=({ArrowLeft:40,ArrowRight:-40}[e.key]||0);camera.y+=({ArrowUp:40,ArrowDown:-40}[e.key]||0);paintCamera()}};
let resizeFrame;window.addEventListener('resize',()=>{cancelAnimationFrame(resizeFrame);resizeFrame=requestAnimationFrame(()=>{views.clear();draw(true)})});draw(true);
