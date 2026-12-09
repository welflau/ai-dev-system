const projects = [
 ['WebRacing3D','浏览器端的 3D 竞速游戏','HTML5 TS Game','race'],
 ['TombRaiderComic','古墓探险题材的漫画与分镜','Video','tomb'],
 ['OG_D','Unreal 场景与玩法开发','UE5 C++ TS Game','ridge'],
 ['PhaserGame','基于 Phaser 的像素平台游戏','Phaser TS HTML5 Game','pixel'],
 ['Bagins','角色背包与物品管理','TS','pack'],
 ['ComicAI','漫画生成与分镜编辑工具','React FastAPI TS JS Python','comic'],
 ['tiktok clone','短视频信息流原型','Git','none',true],
 ['GASP-LMM','角色动作与动画匹配实验','UE5 C++ Game','rig'],
 ['MyFlappy','轻量横版飞行游戏','HTML5 Game','pixel'],
 ['OG','Unreal 项目开发工作区','UE5 C++ TS Game','ridge'],
 ['TestFPS','第一人称控制与场景测试','UE5 C++ Game','none',true],
 ['claude code','命令行开发工具实验','Git','none'],
 ['TestGame','游戏机制验证工程','UE5 C++ TS Game','rig',true],
 ['Bigbanana Ai Director','影像创作与镜头编排工具','React TS Python','comic'],
 ['FPS Shooter Demo','第一人称游戏原型','UE5 C++ Game','ridge'],
 ['ThunderStrike','街机游戏机制实验','HTML5 Phaser JS Game','pixel'],
 ['JumpGame','跳跃玩法与关卡设计','HTML5 Phaser TS','pixel'],
 ['TestTPS','第三人称运动测试','UE5 C++','rig'],
 ['jizhang','个人记账与数据面板','React FastAPI TS JS Python','none']
].map(([name,summary,tags,art,archived],i)=>({name,summary,tags:tags.split(' '),art,archived:!!archived,id:i+1}));
const $=id=>document.getElementById(id);
document.querySelectorAll('[data-i]').forEach(el=>el.innerHTML=ico(el.dataset.i));
const filters=[['all','全部项目'],['active','进行中'],['archive','已归档']];
let mode='all', alpha=false;
const count=f=>projects.filter(p=>f==='all'||p.archived===(f==='archive')).length;
function render(){
 const list=projects.filter(p=>(mode==='all'||p.archived===(mode==='archive'))&&(p.name+' '+p.summary+' '+p.tags.join(' ')).toLowerCase().includes($('search').value.trim().toLowerCase()));
 if(alpha) list.sort((a,b)=>a.name.localeCompare(b.name,'en',{sensitivity:'base'}));
 document.querySelector('.filters').innerHTML=filters.map(([f,n])=>'<button class="filter '+(mode===f?'active':'')+'" data-filter="'+f+'" aria-pressed="'+(mode===f)+'">'+n+' <span class="count">'+count(f)+'</span></button>').join('');
 $('grid').innerHTML=list.map(p=>{
  const extra=p.tags.length-2;
  return '<article class="card"><div class="cover '+(p.art==='none'?'fallback':'')+'">'+cover(p.art,p.id)+'<span class="plate">P / '+String(p.id).padStart(2,'0')+'</span></div><div class="body"><div class="title-row"><button class="project-link" data-project="'+p.id+'">'+p.name+'</button><span class="arrow">'+ico('arrow',14)+'</span></div><p class="summary">'+p.summary+'</p><div class="card-footer"><div class="tags">'+p.tags.slice(0,2).map(tag=>'<span class="chip">'+tag+'</span>').join('')+(extra>0?'<button class="more" data-extra="'+p.id+'" aria-controls="extra-'+p.id+'" aria-expanded="false" aria-label="展开 '+extra+' 个其他标签">+'+extra+'</button>':'')+'</div><span class="status '+(p.archived?'archived':'')+'"><i class="dot"></i>'+(p.archived?'已归档':'进行中')+'</span></div>'+(extra>0?'<div class="all-tags" id="extra-'+p.id+'" hidden>更多标签：'+p.tags.slice(2).join(' · ')+'</div>':'')+'</div></article>';
 }).join('');
 $('empty').hidden=list.length>0;
}
function dialog(title,copy,tags=[]){$('dlgTitle').textContent=title;$('dlgCopy').textContent=copy;$('dlgTags').innerHTML=tags.map(t=>'<span class="chip">'+t+'</span>').join('');$('details').showModal();}
document.addEventListener('click',e=>{
 const b=e.target.closest('button');if(!b)return;
 if(b.dataset.filter){mode=b.dataset.filter;render();document.querySelector('[data-filter="'+mode+'"]').focus({preventScroll:true});}
 if(b.dataset.extra){const el=$('extra-'+b.dataset.extra);el.hidden=!el.hidden;b.setAttribute('aria-expanded',!el.hidden);b.setAttribute('aria-label',el.hidden?'展开其他标签':'收起其他标签');}
 if(b.dataset.project){const p=projects[Number(b.dataset.project)-1];dialog(p.name,p.summary+'。正式工作台中，点击这张卡片即可进入该项目。',p.tags);}
 if(b.dataset.demo) dialog(b.dataset.demo,'这里是项目库的布局预览。此入口仅展示在当前窗口宽度下的位置。');
});
$('search').addEventListener('input',render);$('sort').onclick=()=>{alpha=!alpha;$('sort').setAttribute('aria-pressed',alpha);$('sortText').textContent=alpha?'名称 A–Z':'项目编号';render();};
$('close').onclick=()=>$('details').close();$('details').onclick=e=>{if(e.target===$('details'))$('details').close();};render();
