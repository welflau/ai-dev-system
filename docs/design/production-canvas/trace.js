'use strict';
// This is one fictional project. Both directions resolve against the same node/edge set.
const pid='DEMO-recent-project';
const records=new Map([
 ['req/REQ-01',['需求','恢复上次打开的项目','需求详情','启动工作台时，用户可以回到上次打开的项目。']],
 ['ticket/TK-01',['工单','保存并恢复最近项目','工单详情','本单负责保存项目标识并在下次启动时恢复。打开原工单可以阅读完整执行记录。']],
 ['definition/sop-v1-review',['SOP 定义','交付 SOP v1 · 代码评审','SOP 定义快照','此示例保存了执行时采用的 v1 阶段定义。从这里可以查哪些执行实际用了它。']],
 ['run/RUN-08',['执行','代码评审 · 本次执行','工单时间轴 · 执行详情','这轮执行下记录了两次规范校验。规范事件是本次执行的证据；SOP 阶段与 Verify 是两种对象。']],
 ['revision/SPEC-v2',['OpenSpec 规范版本','恢复项目规范 · v2','工单规范面板 · 版本快照','本示例的两次校验均明确记录引用这个快照。它们有不同结果，但没有因此生成两版规范。']],
 ['event/LOG-17',['OpenSpec 事件','第一次 Verify · 失败','工单规范面板 · 指定时间轴事件','规范校验退出码 1：本次工作区缺少所需变更文件。该失败保留自己的事件编号。']],
 ['event/LOG-23',['OpenSpec 事件','第二次 Verify · 通过','工单规范面板 · 指定时间轴事件','补齐工作区文件后重试，规范校验退出码 0。此次结果不代表功能测试或产品验收通过。']],
 ['output/OUT-17',['产物','第一次校验输出','工单产物 · 已保存的输出摘录','保存的是第一次失败的检查输出；没有记录显示第二次校验使用了这份输出。']]
]);
// source, target, source's outgoing label, target's incoming label, evidence shown in both directions.
const edges=[
 ['req/REQ-01','ticket/TK-01','包含工单','所属需求','工单的需求 ID'],
 ['ticket/TK-01','run/RUN-08','实际执行','所属工单','执行的工单 ID'],
 ['definition/sop-v1-review','run/RUN-08','被执行采用','采用的阶段定义','执行保存的模板修订与阶段键'],
 ['ticket/TK-01','revision/SPEC-v2','登记规范版本','所属工单','本单的规范版本记录'],
 ...['event/LOG-17','event/LOG-23'].flatMap(id=>[
  ['run/RUN-08',id,'有规范事件','所属执行','事件的执行 ID'],
  ['revision/SPEC-v2',id,'被校验引用','校验引用的版本','事件保存的规范快照引用']]),
 ['event/LOG-17','output/OUT-17','产出','来自事件','输出保存的事件 ID']
];
const groupNames=['需求','工单','SOP 定义','执行','OpenSpec 规范版本','OpenSpec 事件','产物'];
const url=(mode,id)=>'#'+pid+'/'+mode+'/'+id;
const link=(href,cls,label)=>{const a=document.createElement('a');a.href=href;a.className=cls;a.textContent=label;return a};
const el=(tag,cls,text)=>{const v=document.createElement(tag);if(cls)v.className=cls;if(text)v.textContent=text;return v};
const start='event/LOG-17',view=document.querySelector('#view');
function draw(){
 const route=location.hash.slice(1).split('/'),mode=route[1]||'record',id=route.slice(2).join('/')||start;
 const valid=!location.hash||(route[0]===pid&&['record','canvas'].includes(route[1])&&records.has(route.slice(2).join('/')));
 const nav=document.querySelector('#pick');nav.replaceChildren();
 for(const group of groupNames){
  nav.append(el('small','',group));for(const [k,r] of records)if(r[0]===group){
   const a=link(url('record',k),'',r[1]);if(valid&&k===id)a.setAttribute('aria-current','true');nav.append(a);
  }
 }
 view.replaceChildren();if(!valid){view.append(el('h2','','未找到这条记录'),el('p','muted','此示例没有该项目或记录。不会自动改为最新一次。'),link(url('record',start),'jump','打开示例入口'));return}
 const [type,name,source,body]=records.get(id),canvas=mode==='canvas';
 view.append(el('p','crumb','示例项目　›　'+(canvas?'画布　›　所选节点':source)));
 const obj=el('article','object');obj.append(el('small','kicker',canvas?'CANVAS / 高亮节点':'RECORD / 业务原记录'),el('h2','',name),el('p','',body),el('div','oid',type+'　·　'+id),link(url(canvas?'record':'canvas',id),'jump',canvas?'打开原记录 ↗':'在画布定位 →'));view.append(obj);
 const boxes=el('div','cols');
 if(canvas){
  for(const [index,title] of [[1,'来源与归属'],[0,'关联执行、引用与产出']]){
   const related=edges.filter(e=>e[index]===id),box=el('section','box');box.append(el('h3','',title+' · '+related.length));
   if(!related.length)box.append(el('small','','示例中没有登记此方向的关系。'));
   for(const e of related){const peer=e[1-index],a=link(url('canvas',peer),'relitem','');a.append(el('b','',e[index===1?3:2]),el('span','',records.get(peer)[1]),el('small','','依据：'+e[4]));box.append(a)}boxes.append(box)
  }
 }else{
  const b=el('section','box full');b.append(el('h3','','业务入口说明'),el('small','','「在画布定位」将展开当前对象的一跳关系。反向打开原记录仍使用上方同一个标识。可用浏览器后退返回之前查看的对象。'));boxes.append(b)
 }view.append(boxes);
}
window.addEventListener('hashchange',()=>{draw();view.setAttribute('tabindex','-1');view.focus({preventScroll:true});if(matchMedia('(max-width:760px)').matches)view.scrollIntoView({block:'start'})});draw();
