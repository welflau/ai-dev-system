// 评审样本。唯一可选的网络读取是用户明确点播原片；不连接编排器。
'use strict';
const $=s=>document.querySelector(s), NS='http://www.w3.org/2000/svg';
const el=(tag,cls='',txt='')=>Object.assign(document.createElement(tag),{className:cls,textContent:txt});
const svg=(tag,attrs)=>{const n=document.createElementNS(NS,tag);for(const [k,v] of Object.entries(attrs))n.setAttribute(k,v);return n;};
const action=(name,fn,cls='back')=>{const n=el('button',cls,name);n.type='button';n.onclick=fn;return n;};
const pic=(src,alt)=>Object.assign(el('img'),{src:'media/'+src+'.jpg',alt});
const info=(title,meta,desc,record,extra={})=>({title,meta,desc,record,...extra});
const data={
 work:info('视频简报：全稿研读与四段结构设计','工单 / 历史工作包','此工单已在回收站，保留两段实际落盘的视频。','TK-20261128-7fb926',{act:'work'}),
 original:info('弗罗多的自述','MD / 原始输入','八章及尾声的扩写稿，随原需求导入项目。','docs/Design/弗罗多·巴金斯的自述_扩写版.md'),
 brief:info('四幕制片简报','JSON / 项目要求','四段中文有声动态漫剧，16:9。计划要求的画幅和时长不等于交付文件的实测值。','video_brief.json'),
 script:info('旁白与分镜','MD / 已有归档','第四段旁白经历打回、修订和确认；片段表另有工单索引。','旁白.md · 片段表.md',{act:'versions'}),
 ref:info('角色与物件','PNG / 3 张参考图','弗罗多、山姆和至尊魔戒。每份文件各有索引；是否用于某次生成要看当次的输入记录。','refs/characters/',{thumbs:['frodo-baggins','samwise-gamgee','the-one-ring'],act:'refs'}),
 prompts:info('逐镜提示词','MD / 4 段','四段各有提示词文件；没有不可变输入快照时，只能查看工作包现稿。','prompts/片段01.md … 片段04.md'),
 one:info('01　夏尔与托付','MP4 / 10.04 s','首段已落盘，可点播 ADS 项目里的原文件。图中是原片第 5 秒的画面。','ART-20261128-e50dcd',{image:'clip01',act:'clip',i:1}),
 two:info('02　踏上旅途','MP4 / 10.04 s','第二段已落盘，有画面和音轨。它是不同片段，并非首段的第二个版本。','ART-20261128-5f7592',{image:'clip02',act:'clip',i:2}),
 issue:info('03　火山的抉择','执行记录 / 未交付','可灵首次返回审核拒绝。另一次请求的本地跟踪中断，云端结果未知。没有可点播的第三段。','AIGEN-20261128-8884be · AIGEN-20261128-75dd9e',{style:'warning'}),
 last:info('04　离别与西渡','计划 / 尚未提交','已有文字分镜，尚无片段 04 的视频文件。','四幕片段表',{style:'muted'}),
 master:info('整片交付','计划 / 暂无成片','计划四段，实际落盘两段；不将两段时长相加当作成片。','尚无 video_master',{style:'muted'}),
 frodo:info('弗罗多','PNG / 角色图','工作包角色图，预览采用原图的缩小副本。','ART-20261128-d85dc5',{image:'frodo-baggins',act:'img'}),
 sam:info('山姆','PNG / 角色图','工作包角色图，原件保留在 refs/characters/。','ART-20261128-729dfa',{image:'samwise-gamgee',act:'img'}),
 ring:info('至尊魔戒','PNG / 物件图','工作包物件图，原件保留在 refs/characters/。','ART-20261128-dbfd43',{image:'the-one-ring',act:'img'}),
 old:info('旁白 · 归档稿','ARCHIVE / 可读快照','第四幕写的是「独自西渡」。这份旧正文仍可读。','archive/20261128-021256/旁白.md',{style:'revision',act:'diff'}),
 review:info('打回后修订','REVIEW / 工单事件','原票有 video_gate_reject、video_gate_retry 以及后续 video_gate_confirm。归档文件与现稿可直接比较。','TK-20261128-7fb926 · director_script',{style:'revision',act:'diff'}),
 current:info('旁白 · 工作包现稿','CURRENT / 当前文件','第四幕改为「与甘道夫、比尔博西渡」。现稿是本次核对时的文件，不代表永久封存。','旁白.md',{style:'revision',act:'diff'}),
 alias:info('简报重复登记','索引 / 旧正文未证实','两条索引指向同一个 video_brief.json。单靠两次登记不能画成两版，也不能拿现在的文件冒充旧版。','ART-20261128-c022f6 · ART-20261128-3d175d',{style:'muted'}),
 unknown:info('输入版本未记录','证据缺口','已有角色图和逐镜提示词，但旧生成记录没有绑定每一份输入的版本 ID。此处不画实际使用连线。','未登记 input_revision_ids',{style:'muted'}),
 job1:info('可灵 · 首段生成','RUN / 已返回文件','任务结果路径指向工作包片段 01；复核记录核对了产物索引副本与工作包 MP4 的散列。','AIGEN-20261128-b0247d'),
 job2:info('可灵 · 第二段生成','RUN / 已返回文件','任务结果路径指向工作包片段 02；复核记录核对了产物索引副本与工作包 MP4 的散列。','AIGEN-20261128-5e079b'),
};
const G=(id,title,k,items,x,y)=>({id,title,k,items,x,y});
const views={
 ticket:{note:'工单位置 · 历史工作包及已登记片段',groups:[G('package','制片工单','TICKET',['work'],0,35),G('outputs','已有产物','OUTPUTS',['one','two'],281,35)],edges:[]},
 flow:{note:'工作流 · 按制片环节分组，同一工单可以跨越多个阶段', groups:[
 G('prep','剧本与分镜','01 / DEVELOPMENT',['original','brief','script'],0,12),
 G('visual','美术与提示词','02 / LOOK DEVELOPMENT',['ref','prompts'],281,12),
 G('shots','片段生成','03 / PRODUCTION',['one','two','issue'],562,12),
 G('out','后续交付','04 / DELIVERY',['last','master'],843,12)],edges:[['prep','visual','order'],['visual','shots','order'],['shots','out','planned']]},
 assets:{note:'产物 · 按媒介分组，点缩略图检查原件与出处',groups:[
 G('docs','文档','01 / DOCUMENTS',['original','script','prompts'],0,12),
 G('refs','图片','02 / REFERENCES',['frodo','sam','ring'],281,12),
 G('film','视频','03 / CLIPS',['one','two'],562,12)],edges:[]},
 versions:{note:'版本关系 · 旁白可比较；重复登记不自动生成版本',groups:[
 G('earlier','旧稿','01 / ARCHIVE',['old'],0,35),G('gate','审阅','02 / REVIEW',['review'],281,35),
 G('latest','修订结果','03 / REVISION',['current'],562,35),G('notv','缺少快照的例子','INDEX ONLY',['alias'],281,235)],
 edges:[['earlier','gate','order'],['gate','latest','order'],['earlier','latest','revision']]},
};
for(const i of [1,2])views['trace'+i]={note:'来源追溯 · 实线只连接已核对的任务和文件',groups:[
 G('gap','输入证据','01 / INPUTS',['unknown'],0,35),G('job','执行实例','02 / EXECUTION',['job'+i],281,35),
 G('result','输出文件','03 / OUTPUT',[i===1?'one':'two'],562,35)],edges:[['job','result','actual']]};
const mainLabels={ticket:'工单位置',flow:'工作流',assets:'产物',versions:'版本关系',trace1:'片段 01 来源',trace2:'片段 02 来源'};
let view='flow',selected='one',z=1,tx=0,ty=0,pan=null,fitMode=true,bounds;
const pos={}, boxes=new Map(),tiles=new Map(), viewport=$('#viewport'),world=$('#world');
const historyId='TK-20261128-7fb926',linkedToTicket=new Set(['work','brief','script','ref','prompts','one','two','issue','frodo','sam','ring','old','review','current','alias','job1','job2']);
const panel=createTicketLocator({projectName:'弗罗多自述',tickets:{[historyId]:{name:data.work.title,group:'回收站 · 历史工单',status:'已删除（只读）'}},locate(_tid,from){
 const v=from?.view||'ticket',id=from?.node||'work';
 if(view!==v)setView(v,id);else select(id);
 $('#detail').classList.remove('open');const b=tiles.get(id);if(!b)return;
 const a=viewport.getBoundingClientRect(),r=b.getBoundingClientRect();fitMode=false;tx+=a.left+a.width/2-r.left-r.width/2;ty+=a.top+a.height/2-r.top-r.height/2;transform();
 b.focus({preventScroll:true});$('#viewNote').textContent='已定位：'+data[id].title;
}});
$('#boardOpen').onclick=()=>panel.open(historyId);
function locateTicket(id){panel.open(historyId,{view,node:id,label:data[id].title})}
function groupOf(id){return views[view].groups.find(g=>g.id===id||g.items.includes(id));}
function brief(id){const d=data[id];return d.meta.split(' / ')[1]||d.meta;}
function tile(id){
 const d=data[id],b=action('',()=>select(id,true),'tile '+(d.style||''));b.dataset.node=id;
 if(d.image && (id!=='two'||view!=='flow'))b.append(pic(d.image,''));
 if(d.thumbs){const t=el('div','thumbs');d.thumbs.forEach(s=>t.append(pic(s,'')));b.append(t);}
 b.append(el('span','tmark',d.meta.split(' / ')[0]),el('b','',d.title),el('small','',brief(id)));tiles.set(id,b);
 if(!linkedToTicket.has(id))return b;
 const wrap=el('div','tile-wrap');wrap.append(b,action('定位到工单',()=>locateTicket(id),'tile-jump'));return wrap;
}
function setView(v,id,focusSelected=false){
 view=v;selected=id||({flow:'one',assets:'frodo',versions:'current',trace1:'one',trace2:'two'})[v];
 $('#detail').classList.remove('open');$('#query').value='';$('#hits').hidden=true;
 document.querySelectorAll('#tabs button').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.view===(v.startsWith('trace')?'assets':v==='ticket'?'flow':v))));
 const host=$('#groups');host.replaceChildren();boxes.clear();tiles.clear();
 for(const g of views[v].groups){
  const p=(pos[v]||={})[g.id]||={x:g.x,y:g.y};
  const b=el('section','group'+(g.id==='out'?' planned':''));Object.assign(b.style,{left:p.x+'px',top:p.y+'px'});
  const h=el('div','ghead'),t=action('',()=>select(g.id,true),'grp-title');t.append(el('span','gnum',g.k),el('b','gtitle',g.title));
  const grip=el('button','grip','⠿');grip.title='拖动分组';grip.setAttribute('aria-label','拖动'+g.title);grip.dataset.grip=g.id;
  h.append(t,grip);b.append(h);g.items.forEach(id=>b.append(tile(id)));host.append(b);boxes.set(g.id,b);
 }
 const legend=$('#legend');legend.replaceChildren();const keys=v==='versions'?[['','审阅顺序'],['rev','修订关系']]:v==='flow'?[['','流程顺序'],['planned','计划后续']]:v.startsWith('trace')?[['','已核实产出']]:[];
 for(const [cls,txt] of keys){const s=el('span');s.append(el('i','sample '+cls),document.createTextNode(txt));legend.append(s);}
 $('#viewNote').textContent=views[v].note;draw();fit(true);select(selected,focusSelected);
}
function select(id,open=false){
 selected=id;for(const [k,b] of tiles){b.classList.toggle('chosen',k===id);b.setAttribute('aria-pressed',String(k===id));}
 for(const [k,b] of boxes)b.classList.toggle('chosen',k===id);
 const g=groupOf(id),d=data[id]||info(g.title,'环节 / '+mainLabels[view],g.items.map(n=>data[n].title).join('、'),'工作包环节分组');
 const a=$('#detail');a.replaceChildren();if(open)a.classList.add('open');
 const top=el('div','aside-head');top.append(el('b','','节点详情'),el('span','','INSPECTOR'),action('收起',()=>a.classList.remove('open'),'detail-close'));a.append(top,el('div','over',d.meta),el('h2','',d.title),el('span','tag',d.style==='muted'?'计划或证据待补':g.title));
 if(d.image||d.thumbs){const im=pic(d.image||d.thumbs[0],d.title);im.className='hero';a.append(im,el('div','caption',d.act==='clip'?'原片截帧 · 00:05':'项目原图 · 缩略预览'));}
 a.append(el('p','',d.desc));const actions=el('div','insact');
 if(d.act==='work')actions.append(action('展开制片工作流',()=>setView('flow','one'),'action'));
 if(d.act==='clip'){actions.append(action('▷ 播放原片',()=>play(d.i),'action'));
  if(!view.startsWith('trace'))actions.append(action('追溯来源 ↗',()=>setView('trace'+d.i,id)));
 }
 if(d.act==='img')actions.append(action('放大图片',()=>picture(id),'action'));
 if(d.act==='refs')actions.append(action('查看 3 张图片',()=>setView('assets','frodo'),'action'));
 if(d.act==='versions')actions.append(action('查看版本关系',()=>setView('versions','current'),'action'));
 if(d.act==='diff')actions.append(action('对比两份正文',compare,'action'));
 if(view.startsWith('trace'))actions.append(action('返回产物',()=>setView('assets',view==='trace1'?'one':'two')));
 a.append(actions);
 const sec=el('section','sect');sec.append(el('h3','','来源记录'));const dl=el('dl');
 for(const [k,val] of [['归属','历史制片工单 #7fb926'],['依据',d.record],...(d.act==='clip'?[['规格','1928 × 1076 · 24 fps · 有声']]:[])])dl.append(el('dt','',k),el('dd','',val));
 sec.append(dl);a.append(sec);
 if(!data[id]){const children=el('div','insact');for(const n of g.items)children.append(action(data[n].title,()=>select(n,true)));a.append(children);}
 const e=el('section','sect');e.append(el('h3','','关系说明'),el('p','notice',view==='flow'?'连线表示制作先后。查看具体文件的「追溯来源」，才能判断某次执行实际使用或产出了什么。':view==='versions'?'旧稿有归档正文。现稿是工作包文件；两次索引登记不能代替两份可读快照。':view.startsWith('trace')?'只画有结果路径和产物核对记录的输出边。缺失的历史输入版本保留为空。':'同一组只表示媒介相同，不表示文件互相派生。'));a.append(e);
}
function modal(title){$('#dialogTitle').textContent=title;const body=$('#dialogBody');body.replaceChildren();$('#dialog').showModal();return body;}
function compare(){const body=modal('版本对照 · 第四幕旁白');body.append(el('p','','同一位置的原文摘录。只高亮这次修订中发生改变的词。'));const row=el('div','diff');
 for(const [title,part,cap] of [['归档稿','独自','archive/20261128-021256/旁白.md'],['工作包现稿','与甘道夫、比尔博','旁白.md']]){const col=el('article'),p=el('p','','在灰港，我把夏尔交给山姆，');p.append(el('mark','',part),document.createTextNode('西渡。'));col.append(el('b','',title),p,el('small','caption',cap));row.append(col);}body.append(row);}
function picture(id){const d=data[id];modal(d.title+' · 参考图').append(pic(d.image,d.title),el('p','','来自原始工单的图片；此设计预览使用压缩副本。'));}
function play(i){const b=modal('片段 0'+i+' · 工单原片'),p=el('p','','正在读取本机 ADS 的原片。预览不会提交云端任务。'),v=el('video');v.poster='media/clip0'+i+'.jpg';v.controls=true;v.playsInline=true;v.preload='metadata';
 v.addEventListener('loadedmetadata',()=>p.textContent='ADS 原文件 · '+v.duration.toFixed(2)+' 秒 · 含音轨');
 v.addEventListener('error',()=>p.textContent='当前无法连接本机 8000 服务或文件不可读；显示的是保存的第 5 秒截帧。');
 b.append(v,p);v.src='http://127.0.0.1:8000/api/projects/PRJ-20261128-c09a24/git/file-raw?path='+encodeURIComponent('works/视频简报-全稿研读与四段结构设计-2026-11-28/video/片段0'+i+'.mp4');}
$('#closeDialog').onclick=()=>$('#dialog').close();$('#dialog').addEventListener('close',()=>$('#dialogBody').replaceChildren());
$('#help').onclick=()=>modal('如何浏览这张画布').append(el('p','','拖动空白处平移，滚轮或 ＋ / − 缩放，按 F 或 ⛶ 查看全图。也可以用方向键平移，Tab 与回车选择节点。'),el('p','','拖动环节标题旁的 ⠿ 可以调整位置。「重排」恢复当前视图的布局。点击缩略图中的位置可跳转。'),el('p','','试试：片段 01 → 追溯来源；旁白与分镜 → 查看版本关系 → 对比两份正文。演示中的布局只保留在当前页面。'));

function draw(){
 const wires=$('#wires');wires.replaceChildren();const defs=svg('defs',{});wires.append(defs);
 const colors={order:'#83bcb1',actual:'#9ad8be',planned:'#818c87',revision:'#b5a0ed'};
 for(const [name,color] of Object.entries(colors)){const m=svg('marker',{id:'arrow-'+name,viewBox:'0 0 8 8',refX:7,refY:4,markerWidth:6,markerHeight:6,orient:'auto'});m.append(svg('path',{d:'M0 0 L8 4 L0 8 Z',fill:color}));defs.append(m);}
 const rect=id=>{const b=boxes.get(id),p=pos[view][id];return {x:p.x,y:p.y,w:b.offsetWidth,h:b.offsetHeight};};
 for(const [from,to,kind] of views[view].edges){
  const a=rect(from),b=rect(to),reverse=kind==='revision';
  const x=reverse?a.x+a.w/2:a.x+a.w,y=a.y+(reverse?0:36),x2=reverse?b.x+b.w/2:b.x,y2=b.y+(reverse?0:36),k=Math.max(22,Math.abs(x2-x)*.47);
  const path=reverse?`M${x} ${y} C${x} ${Math.min(y,y2)-62} ${x2} ${Math.min(y,y2)-62} ${x2} ${y2-2}`:`M${x} ${y} C${x+k} ${y} ${x2-k} ${y2} ${x2-2} ${y2}`;
  wires.append(svg('path',{d:path,fill:'none',stroke:colors[kind],'stroke-width':2,'stroke-dasharray':kind==='planned'?'4 5':'none','marker-end':'url(#arrow-'+kind+')'}));
 }
 const values=[...boxes.keys()].map(rect);bounds={x:Math.min(...values.map(r=>r.x)),y:Math.min(...values.map(r=>r.y))-(view==='versions'?52:0),right:Math.max(...values.map(r=>r.x+r.w)),bottom:Math.max(...values.map(r=>r.y+r.h))};map();
}
const bound=(v,l,h)=>Math.min(h,Math.max(l,v));
function transform(){world.style.transform=`translate(${tx}px,${ty}px) scale(${z})`;$('#pct').textContent=Math.round(z*100)+'%';viewport.style.backgroundPosition=tx+'px '+ty+'px';map();}
function focusGroup(id){const g=groupOf(id);if(!g)return;const b=boxes.get(g.id),p=pos[view][g.id];tx=viewport.clientWidth/2-(p.x+b.offsetWidth/2)*z;ty=viewport.clientHeight/2-(p.y+b.offsetHeight/2)*z;transform();}
function fit(initial=false){if(!bounds)return;const w=viewport.clientWidth,h=viewport.clientHeight,b=bounds;
 const exact=bound(Math.min((w-44)/(b.right-b.x),(h-105)/(b.bottom-b.y)),.20,1.45);
 z=initial?Math.min(1.13,Math.max(w<480?.87:.78,exact)):exact;
 tx=w/2-(b.x+b.right)*z/2;ty=(h-14)/2-(b.y+b.bottom)*z/2;fitMode=true;
 if(initial && (b.right-b.x)*z>w+16){focusGroup(selected);}else transform();
}
function scaleTo(next,x=viewport.clientWidth/2,y=viewport.clientHeight/2){const n=bound(next,.20,2.2);tx=x-(x-tx)*n/z;ty=y-(y-ty)*n/z;z=n;fitMode=false;transform();}
let mm;
function map(){if(!bounds)return;const m=$('#map'),b=bounds;const l=Math.min(b.x,-tx/z),t=Math.min(b.y,-ty/z),r=Math.max(b.right,(viewport.clientWidth-tx)/z),bot=Math.max(b.bottom,(viewport.clientHeight-ty)/z);
 const s=Math.min(120/Math.max(1,r-l),56/Math.max(1,bot-t));mm={s,x:64-(l+r)*s/2,y:32-(t+bot)*s/2};m.replaceChildren();
 for(const [id,n] of boxes){const p=pos[view][id];m.append(svg('rect',{x:p.x*s+mm.x,y:p.y*s+mm.y,width:n.offsetWidth*s,height:n.offsetHeight*s,rx:1,fill:'#758a7d'}));}
 m.append(svg('rect',{x:-tx/z*s+mm.x,y:-ty/z*s+mm.y,width:viewport.clientWidth/z*s,height:viewport.clientHeight/z*s,fill:'#b6f0a115',stroke:'#c1f2a9','stroke-width':1}));}
$('#mini').onclick=e=>{const s=$('#map'),matrix=s.getScreenCTM();if(!matrix)return;const p=new DOMPoint(e.clientX,e.clientY).matrixTransform(matrix.inverse());if(e.detail===0){fit();return;}tx=viewport.clientWidth/2-(p.x-mm.x)/mm.s*z;ty=viewport.clientHeight/2-(p.y-mm.y)/mm.s*z;fitMode=false;transform();};
document.querySelectorAll('#tabs button').forEach(b=>b.onclick=()=>{const v=b.dataset.view;setView(v,views[v].groups.some(g=>g.items.includes(selected))?selected:undefined);});
$('#plus').onclick=()=>scaleTo(z*1.18);$('#minus').onclick=()=>scaleTo(z/1.18);$('#fit').onclick=()=>fit();
$('#reset').onclick=()=>{delete pos[view];setView(view,selected);};
viewport.addEventListener('wheel',e=>{e.preventDefault();const r=viewport.getBoundingClientRect();scaleTo(z*Math.exp(-bound(e.deltaY,-150,150)*.0025),e.clientX-r.left,e.clientY-r.top);},{passive:false});
const fingers=new Map();let pinch=null;
const pinchInfo=()=>{const [a,b]=[...fingers.values()],r=viewport.getBoundingClientRect();return {x:(a.x+b.x)/2-r.left,y:(a.y+b.y)/2-r.top,len:Math.max(1,Math.hypot(a.x-b.x,a.y-b.y))};};
viewport.addEventListener('pointerdown',e=>{
 if(e.button!==0||e.target.closest('.canvas-foot,#mini'))return;
 if(e.pointerType==='touch'){fingers.set(e.pointerId,{x:e.clientX,y:e.clientY});if(fingers.size===2){pinch=pinchInfo();pan=null;for(const id of fingers.keys())viewport.setPointerCapture(id);return;}}
 const grip=e.target.closest('[data-grip]')?.dataset.grip;if(!grip&&e.target.closest('.group'))return;
 viewport.setPointerCapture(e.pointerId);viewport.focus({preventScroll:true});pan={id:e.pointerId,x:e.clientX,y:e.clientY,grip};viewport.classList.add('panning');
});
viewport.addEventListener('pointermove',e=>{
 if(fingers.has(e.pointerId))fingers.set(e.pointerId,{x:e.clientX,y:e.clientY});
 if(pinch&&fingers.size===2){const q=pinchInfo();tx+=q.x-pinch.x;ty+=q.y-pinch.y;scaleTo(z*q.len/pinch.len,q.x,q.y);pinch=q;return;}
 if(!pan||pan.id!==e.pointerId)return;const dx=e.clientX-pan.x,dy=e.clientY-pan.y;pan.x=e.clientX;pan.y=e.clientY;fitMode=false;
 if(pan.grip){const p=pos[view][pan.grip],b=boxes.get(pan.grip);p.x+=dx/z;p.y+=dy/z;b.style.left=p.x+'px';b.style.top=p.y+'px';draw();}
 else{tx+=dx;ty+=dy;transform();}
});
function end(e){fingers.delete(e.pointerId);if(fingers.size<2)pinch=null;if(pan?.id===e.pointerId)pan=null;viewport.classList.remove('panning');}
viewport.addEventListener('pointerup',end);viewport.addEventListener('pointercancel',end);
viewport.addEventListener('keydown',e=>{if(e.key.toLowerCase()==='f'){e.preventDefault();fit();return;}const dirs={ArrowLeft:[60,0],ArrowRight:[-60,0],ArrowUp:[0,60],ArrowDown:[0,-60]};if(dirs[e.key]){e.preventDefault();fitMode=false;tx+=dirs[e.key][0];ty+=dirs[e.key][1];transform();}});
function results(){
 const q=$('#query').value.trim().toLowerCase(),hits=$('#hits');hits.replaceChildren();hits.hidden=!q;if(!q)return;
 const found=Object.entries(data).filter(([,d])=>(d.title+d.meta+d.record).toLowerCase().includes(q)).slice(0,8);
 if(!found.length)hits.append(el('small','','未找到节点'));
 for(const [id,d]of found)hits.append(action(d.title,()=>{const v=groupOf(id)?view:Object.keys(views).find(k=>views[k].groups.some(g=>g.items.includes(id)));setView(v,id,true);z=Math.max(z,.9);focusGroup(id);},''));
}
$('#query').oninput=results;$('#query').onkeydown=e=>{if(e.key==='Enter')$('#hits button')?.click();if(e.key==='Escape')$('#hits').hidden=true;};document.addEventListener('pointerdown',e=>{if(!e.target.closest('.search'))$('#hits').hidden=true;});
window.addEventListener('resize',()=>{if(fitMode)fit(true);else transform();});
setView('flow');
