import { uiNode } from './dom/list-controls.js';
import { stageButton } from './canvas-stage.js';

// 主按钮直接定位；多条结果也可按名称选，不必逐个轮换。
export function canvasIndicators(targets,scope,selected,locate){
 const bar=uiNode('div','pc-signals'),picker=uiNode('div','pc-signal-list');
 bar.setAttribute('role','group');bar.setAttribute('aria-label',scope+'状态定位');
 picker.id='pcSignalList';picker.hidden=true;picker.setAttribute('role','group');
 let opened=null;
 function close(){if(opened)opened.setAttribute('aria-expanded','false');opened=null;picker.hidden=true;picker.replaceChildren()}
 for(const [field,name] of [['activity','处理中'],['warn','告警']]){
  const items=targets.filter(n=>n[field]),group=uiNode('div','pc-signal-group pc-signal-'+field);
  const jump=stageButton(name+' '+items.length,()=>{
   const index=items.findIndex(n=>n.key===selected());close();locate(items[(index+1)%items.length]);
  },'pc-signal');
  jump.disabled=!items.length;jump.title=scope+'：'+name+' '+items.length+' 个。'+(items.length>1?'连续点击可逐个定位。':'点击定位节点。');
  group.append(jump);
  if(items.length>1){
   const toggle=stageButton('▾',()=>{
    const same=opened===toggle;close();if(same)return;
    opened=toggle;toggle.setAttribute('aria-expanded','true');picker.setAttribute('aria-label',name+'节点');
    for(const n of items){
     const b=stageButton('',()=>{close();locate(n)},'pc-signal-item');
     const e=n.event,title=e?.stage_name?e.stage_name+' · '+n.title:n.title;
     const detail=e?[n[field],e.created_at?.replace('T',' ').slice(0,19),e.agent]:[n.kind,n[field],n.job?.id];
     b.append(uiNode('strong','',title),uiNode('small','',detail.filter(Boolean).join(' · ')));picker.append(b);
    }
    picker.hidden=false;picker.firstElementChild.focus();
   },'pc-signal-menu');
   toggle.setAttribute('aria-label','选择'+name+'节点');toggle.setAttribute('aria-controls',picker.id);toggle.setAttribute('aria-expanded','false');group.append(toggle);
  }
  bar.append(group);
 }
 bar.append(picker);
 bar.addEventListener('focusout',e=>{if(e.relatedTarget&&!bar.contains(e.relatedTarget))close()});
 bar.addEventListener('keydown',e=>{if(e.key==='Escape'&&opened){const previous=opened;close();previous.focus();e.stopPropagation()}});
 return bar;
}
