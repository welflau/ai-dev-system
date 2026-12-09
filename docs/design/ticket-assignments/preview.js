'use strict';
const sel=s=>document.querySelector(s),all=s=>Array.from(document.querySelectorAll(s));
let width=matchMedia('(max-width:720px)').matches?360:520,mode=width===360?'after':'compare',state='expanded',inner='expanded';
const labels={head:'展开或收起原思考条',summary:'展开或收起任务分工',jump:'定位本次接单记录',event:'返回任务分工'};
function render(focusKey){
 sel('#before').hidden=mode==='after';sel('#after').hidden=mode==='before';
 sel('#pair').className='pair'+(mode==='compare'?'':' single')+(width===360?' narrow':'');
 all('[data-width]').forEach(b=>b.setAttribute('aria-pressed',String(+b.dataset.width===width)));
 all('[data-mode]').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.mode===mode)));
 sel('#original').src='states/'+width+'-original.png';sel('#proposed').src='states/'+width+'-'+state+'.png';
 const host=sel('#hits');host.replaceChildren();
 for(const [key,rect] of Object.entries(CAPTURE_MAP[width+'-'+state])){
  if(key==='event'&&state!=='located')continue;
  const btn=document.createElement('button');btn.className='hot';btn.dataset.key=key;btn.title=btn.ariaLabel=labels[key];
  if(key==='head'||key==='summary')btn.setAttribute('aria-expanded',String(key==='head'?state!=='folded':state!=='compact'));
  const [x,y,w,h]=rect;Object.assign(btn.style,{left:x+'%',top:y+'%',width:w+'%',height:h+'%'});
  btn.onclick=()=>{
   if(key==='head'){if(state==='folded')state=inner;else{inner=state==='compact'?'compact':'expanded';state='folded'}}
   if(key==='summary')state=state==='compact'?'expanded':'compact';
   if(key==='jump')state='located';if(key==='event')state='expanded';
   sel('#feedback').textContent=({expanded:'已展开任务分工',compact:'分工明细已收起',folded:'思考条已收起，保留 1 阻塞提示',located:'已定位：11 月 29 日 02:46，SkillAgent 接单'})[state];
   render(key==='jump'?'event':key==='event'?'jump':key);
  };
  host.append(btn);
 }
 if(focusKey)host.querySelector('[data-key="'+focusKey+'"]')?.focus({preventScroll:true});
}
all('[data-mode]').forEach(b=>b.onclick=()=>{mode=b.dataset.mode;render()});
all('[data-width]').forEach(b=>b.onclick=()=>{width=+b.dataset.width;render()});render();
