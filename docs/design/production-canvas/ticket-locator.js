// Read-only board shared by the two design previews; the caller owns canvas navigation.
function createTicketLocator({projectName, tickets, locate}) {
 const d=document.createElement('dialog');
 d.className='locator-panel';d.setAttribute('aria-label','工单面板');
 d.innerHTML='<div class="lp-top"><strong>工单面板</strong><button type="button" aria-label="关闭工单面板">×</button></div><p class="lp-project"></p><div class="lp-grid"><nav class="lp-list" aria-label="项目工单位置"></nav><section class="lp-info"><span class="lp-type">当前选中的工单</span><h2></h2><p class="lp-id"></p><p class="lp-status"></p><button class="lp-jump" type="button">定位到画布</button><p class="lp-target"></p></section></div>';
 document.body.append(d);
 const q=s=>d.querySelector(s),list=q('.lp-list');q('.lp-project').textContent=projectName+' · 设计预览';
 let selected=null,from=null;
 const rows=new Map(),groups=new Map();
 for(const [id,t] of Object.entries(tickets)){
  if(!groups.has(t.group)){const box=document.createElement('div'),h=document.createElement('b');h.textContent=t.group;box.append(h);list.append(box);groups.set(t.group,box)}
  const b=document.createElement('button');b.type='button';b.textContent=t.name;b.dataset.ticket=id;
  b.onclick=()=>{if(selected!==id)from=null;select(id)};groups.get(t.group).append(b);rows.set(id,b);
 }
 function select(id){
  selected=id;const t=tickets[id];
  for(const [k,b] of rows){if(k===id)b.setAttribute('aria-current','true');else b.removeAttribute('aria-current')}
  q('h2').textContent=t.name;q('.lp-id').textContent=id;q('.lp-status').textContent=t.status+' · '+t.group;
  q('.lp-target').textContent=from?'画布目标：'+from.label:'画布目标：这张工单';
  rows.get(id).scrollIntoView({block:'nearest',inline:'nearest'});
 }
 q('.lp-top button').onclick=()=>d.close();
 q('.lp-jump').onclick=()=>{d.close();locate(selected,from)};
 return {open(id,origin=null){if(!rows.has(id))return;from=origin;d.showModal();select(id);rows.get(id).focus({preventScroll:true})}};
}
