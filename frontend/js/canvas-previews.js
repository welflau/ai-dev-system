import { uiNode as el } from './dom/list-controls.js';
import { safePath, textFile } from './canvas-artifacts.js';

// 只为可见卡片的当前一项取样。视频仅临时解码一帧，不在画布保留播放器。
function videoPoster(url,signal){
 return new Promise((resolve,reject)=>{
  const v=document.createElement('video');v.muted=true;v.playsInline=true;v.preload='metadata';
  function finish(value){
   clearTimeout(timer);signal.removeEventListener('abort',abort);
   v.onloadedmetadata=v.onloadeddata=v.onseeked=v.onerror=null;v.removeAttribute('src');v.load();
   if(value)resolve(value);else reject(new Error('无可读视频帧'));
  }
  function frame(){
   if(!v.videoWidth||!v.videoHeight)return;
   try{const canvas=document.createElement('canvas'),scale=Math.min(1,360/v.videoWidth,220/v.videoHeight);
    canvas.width=Math.max(1,Math.round(v.videoWidth*scale));canvas.height=Math.max(1,Math.round(v.videoHeight*scale));
    canvas.getContext('2d').drawImage(v,0,0,canvas.width,canvas.height);finish(canvas.toDataURL('image/jpeg',.82));
   }catch{finish(null)}
  }
  const abort=()=>finish(null),timer=setTimeout(abort,10000);
  signal.addEventListener('abort',abort,{once:true});v.onerror=abort;
  v.onloadedmetadata=()=>{if(v.duration>0)v.currentTime=Math.min(.15,v.duration/2)};
  v.onseeked=frame;v.onloadeddata=()=>{if(!v.seeking)frame()};
  if(signal.aborted)abort();else v.src=url;
 });
}
async function excerpt(url,json,signal){
 const r=await fetch(url,{signal,headers:json?{}:{Range:'bytes=0-1535'}});
 if(!r.ok)throw new Error('不可读');
 if(json)return String((await r.json()).content||'').trim().slice(0,240)||'空文档';
 // 即使旧服务忽略 Range，也只消费开头的字节。
 const reader=r.body.getReader(),bytes=new Uint8Array(1536);let size=0;
 try{while(size<bytes.length){const {value,done}=await reader.read();if(done)break;
   const chunk=value.subarray(0,bytes.length-size);bytes.set(chunk,size);size+=chunk.length}
 }finally{await reader.cancel()}
 return new TextDecoder().decode(bytes.subarray(0,size)).trim().slice(0,240)||'空文档';
}
const keyOf=n=>n.path||n.asset?.id||n.preview||n.key;
function btn(label,run){const b=el('button','',label);b.type='button';b.onclick=run;return b}
export function createPreviews(field,{base,history,cache,positions,inspect}){
 const abort=new AbortController(),entries=new Map(),waiting=new Set(),pending=new Map();let running=0;
 const observer=new IntersectionObserver(changes=>{for(const change of changes){const item=entries.get(change.target);
  if(!item)continue;item.visible=change.isIntersecting;if(item.visible&&!item.started)waiting.add(item);else waiting.delete(item)}pump()},{root:field});
 function cached(key,load){
  if(cache.has(key))return Promise.resolve(cache.get(key));
  if(pending.has(key))return pending.get(key);
  const promise=load().then(result=>{if(!abort.signal.aborted){cache.set(key,result);if(cache.size>96)cache.delete(cache.keys().next().value)}return result}).finally(()=>pending.delete(key));
  pending.set(key,promise);return promise;
 }
 async function draw(item){
  const {face,n,rev}=item,show=v=>{if(rev===item.rev&&!abort.signal.aborted)face.replaceChildren(v)};
  const path=n.cover||n.path,raw=safePath(path)?base+'/git/file-raw?path='+encodeURIComponent(path):null;
  const content=n.asset?.has_content&&n.tid&&(!n.path||safePath(n.path))?base+'/canvas/tickets/'+encodeURIComponent(n.tid)+'/artifacts/'+encodeURIComponent(n.asset.id)+'?include_history='+history:null;
  try{
   if(raw&&(n.cover||n.media==='图片'||n.media==='视频')){
    const img=el('img','pc-thumbnail');img.draggable=false;img.alt=n.title+(n.media==='视频'?' · 视频封面':'');
    img.decoding='async';img.onerror=()=>show(el('span','pc-preview-fallback','图片不可读 · 查看登记'));
    img.src=n.media!=='视频'?raw:await cached('poster:'+raw+':'+(n.asset?.id||''),()=>videoPoster(raw,abort.signal));show(img);
   }else if(n.version||content||raw&&(textFile(n.path)||n.attachment?.text_preview)){
    const value=n.version?String(n.version.content||'空快照').trim().slice(0,240):
     await cached('text:'+(content||raw),()=>excerpt(content||raw,!!content,abort.signal));
    show(el('span','pc-preview-excerpt',value));
   }else show(el('span','pc-preview-fallback',n.media==='音频'?'♫  点击试听':n.preview?'↗  打开网页预览':(n.path?.split('.').at(-1)?.slice(0,12).toUpperCase()||'文件')+' · 查看产物'));
  }catch{show(el('span','pc-preview-fallback',n.media==='视频'?'封面不可读 · 打开视频':'无法预览 · 查看登记'))}
 }
 function pump(){while(!abort.signal.aborted&&running<3&&waiting.size){const item=waiting.values().next().value;waiting.delete(item);
  if(!item.visible||item.started)continue;item.started=true;running++;draw(item).finally(()=>{running--;pump()})}}
 function mount(card,before,n){
  const list=n.gallery||(n.path||n.asset||n.preview||n.version?[n]:[]);if(!list.length)return;
  const wrap=el('div','pc-previews'),face=btn('',()=>inspect(item.n)),caption=el('div','pc-preview-caption'),name=el('span',''),counter=el('small','');
  face.className='pc-preview-face';wrap.append(face,caption);caption.append(name);
  const item={face,index:Math.max(0,list.findIndex(v=>keyOf(v)===positions.get(n.key))),rev:0};entries.set(face,item);
  let choices;
  function select(delta){
   item.index=(item.index+delta+list.length)%list.length;item.n=list[item.index];item.rev++;item.started=false;
   if(delta)positions.set(n.key,keyOf(item.n));
   const value=item.n;name.textContent=value.title;name.title=value.path||value.title;if(choices){choices.value=String(item.index);choices.title=name.title}counter.textContent=(item.index+1)+'/'+list.length;
   face.dataset.media=value.media||value.kind||'';face.setAttribute('aria-label','预览：'+value.title);
   face.replaceChildren(el('span','pc-preview-fallback','加载预览…'));if(item.visible){waiting.add(item);pump()}
  }
  if(list.length>1){const prev=btn('‹',()=>select(-1)),next=btn('›',()=>select(1));
   choices=el('select','');choices.setAttribute('aria-label','选择产物预览');
   for(const [i,v] of list.entries()){const option=el('option','',v.title);option.value=String(i);option.title=v.path||v.title;choices.append(option)}
   choices.onchange=()=>select(Number(choices.value)-item.index);
   prev.setAttribute('aria-label','上一份产物');next.setAttribute('aria-label','下一份产物');caption.replaceChildren(choices,prev,counter,next)}
  select(0);card.insertBefore(wrap,before);observer.observe(face);
 }
 return {mount,dispose(){observer.disconnect();abort.abort();waiting.clear();entries.clear()}};
}
