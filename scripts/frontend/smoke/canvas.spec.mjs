import { test, expect } from '@playwright/test';
import { readFileSync } from 'node:fs';

test('工单、阶段和产物卡按来源预览：真实视频封面、文本摘录、缺失文件及点击播放',async({page})=>{
    const video=readFileSync(new URL('./fixtures/canvas-red.webm',import.meta.url));
    const artifacts=[{id:'I',path:'shots/scene.svg',name:'角色参考'},
        {id:'V',path:'shots/clip.webm',name:'片段'},{id:'D',path:'docs/script.md',name:'分镜脚本'}];
    const ticket={id:'T',title:'第一集',requirement_id:'R',status:'done',artifact_count:3,preview_items:artifacts};
    const events=[{id:'e',action:'complete',stage:'trial',stage_name:'试生成',files:artifacts.map(a=>a.path)}];
    await page.route('**/canvas?**',r=>r.fulfill({json:new URL(r.request().url()).searchParams.has('ticket_id')
        ?{ticket,events,artifacts,files:[],previews:[],jobs:[{id:'J',engine:'H3',status:'done',result_path:'shots/moved.webm'}]}
        :{project:{id:'smoke-p',name:'漫剧'},requirements:[{id:'R',title:'需求'}],tickets:[ticket]}}));
    const paths=[];
    await page.route('**/git/file-raw?*',r=>{
        const path=new URL(r.request().url()).searchParams.get('path');paths.push(path);
        if(path.endsWith('.svg'))return r.fulfill({contentType:'image/svg+xml',body:'<svg xmlns="http://www.w3.org/2000/svg" width="20" height="20"><rect width="20" height="20" fill="green"/></svg>'});
        if(path==='shots/clip.webm')return r.fulfill({contentType:'video/webm',body:video});
        if(path.endsWith('.md'))return r.fulfill({contentType:'text/plain',body:'# 第一幕\n弗罗多走出家门。'});
        return r.fulfill({status:404,body:''});
    });
    await page.addInitScript(()=>localStorage.setItem('ads.chat.fullscreen','0'));
    await page.goto('/app');await page.locator('.project-open').first().click();await page.locator('[data-tab="canvas"]').click();
    const c=page.locator('#tab-canvas'),card=k=>c.locator('[data-key="'+k+'"]'),project=card('project:smoke-p');
    await expect.poll(()=>project.locator('img').evaluateAll(imgs=>imgs[0]?.naturalWidth)).toBe(20);
    expect(paths).not.toContain('shots/clip.webm');
    await project.getByRole('button',{name:'下一份产物'}).click();
    const poster=project.locator('img');
    await expect(poster).toHaveAttribute('src',/^data:image\/jpeg/);
    await expect.poll(()=>poster.evaluate(i=>{
        if(!i.naturalWidth)return false;const c=document.createElement('canvas'),ctx=c.getContext('2d');
        ctx.drawImage(i,0,0);const [r,g,b]=ctx.getImageData(3,3,1,1).data;return r>200&&g<40&&b<40;
    })).toBe(true);
    await expect(c.locator('video')).toHaveCount(0);
    const box=await project.locator('.pc-preview-face').boundingBox();
    const before=await c.locator('.pc-world').getAttribute('style');
    await page.mouse.move(box.x+18,box.y+20);await page.mouse.down();await page.mouse.move(box.x+55,box.y+36,{steps:4});await page.mouse.up();
    await expect(c.locator('.pc-world')).not.toHaveAttribute('style',before);await expect(page.locator('dialog[open]')).toHaveCount(0);
    await project.getByRole('button',{name:'预览：片段'}).click();
    await expect.poll(()=>page.locator('dialog video').evaluate(v=>v.readyState)).toBeGreaterThan(1);
    await page.getByRole('button',{name:'关闭',exact:true}).last().click();
    await project.getByRole('combobox',{name:'选择产物预览'}).selectOption({label:'分镜脚本'});await expect(project.locator('.pc-preview-face')).toContainText('弗罗多走出家门');
    await card('req:R').getByText('进入需求').click();await card('ticket:T').getByText('进入工作流').click();
    for(const k of ['stage:trial','event:e','file:shots/clip.webm','job:J'])await expect(card(k).locator('.pc-preview-face')).toBeAttached();
    await card('stage:trial').getByRole('button',{name:'下一份产物'}).click();
    await expect(card('stage:trial').locator('img')).toHaveAttribute('src',/^data:image\/jpeg/);
    await card('job:J').locator('.pc-preview-face').scrollIntoViewIfNeeded();
    await expect(card('job:J').locator('.pc-preview-face')).toContainText('封面不可读');
});

test('执行轮廓跟随真实状态，在原视角停止；任务独立完成也停止',async({page})=>{
    const ticket={id:'T1',title:'生成第一幕',status:'pending',requirement_id:'R1',artifact_count:1};
    const job={id:'J1',engine:'视频引擎',status:'running'};
    const events=[{id:'e1',action:'complete',stage:'script',to_status:'script_done',exact:true},
        {id:'e2',action:'assign',stage:'director_clip_trial',to_status:'director_clip_trial_in_progress',exact:true}];
    await page.route('**/canvas?**',r=>r.fulfill({json:new URL(r.request().url()).searchParams.has('ticket_id')
        ?{ticket,events,jobs:[job],artifacts:[],files:[],previews:[]}
        :{project:{id:'smoke-p',name:'漫剧项目'},requirements:[{id:'R1',title:'第一幕',status:'in_progress'},
            {id:'R2',title:'第二幕',status:'in_progress'}],tickets:[ticket],attachments:[{name:'原稿',path:'docs/原稿.md',requirements:[]}]}}));
    await page.addInitScript(()=>{
        localStorage.setItem('ads.chat.fullscreen','0');
        window.EventSource=class extends EventTarget {
            constructor(url){super();if(url.endsWith('/projects/smoke-p/events'))window.projectFeedFixture=this}
            close(){}
        };
    });
    const signal=()=>page.evaluate(to=>window.projectFeedFixture.dispatchEvent(new MessageEvent('ticket_status_changed',
        {data:JSON.stringify({ticket_id:'T1',to})})),ticket.status);
    await page.goto('/app',{waitUntil:'domcontentloaded'});
    await page.locator('.project-open').first().click();await page.locator('[data-tab="canvas"]').click();
    const canvas=page.locator('#tab-canvas'),working=canvas.locator('.pc-working');
    const card=key=>canvas.locator('[data-key="'+key+'"]');
    await expect(card('req:R1')).toBeVisible();await expect(working).toHaveCount(0);
    ticket.status='director_clip_trial_in_progress';await signal();
    await expect(card('req:R1').locator('.pc-activity')).toHaveText('1 张工单处理中');
    await expect(card('project:smoke-p')).toHaveClass(/pc-working/);await expect(working).toHaveCount(2);
    await expect(canvas.getByRole('button',{name:'处理中 1',exact:true})).toBeEnabled();
    const segment=card('req:R1').locator('.pc-activity-ring rect');
    const motions=()=>segment.evaluate(e=>e.getAnimations().map(a=>a.animationName));
    await page.emulateMedia({reducedMotion:'no-preference'});expect(await motions()).toEqual(['pc-trace']);
    await page.emulateMedia({reducedMotion:'reduce'});expect(await motions()).toEqual([]);
    await expect(card('req:R1').locator('.pc-activity')).toBeVisible();
    await card('req:R1').getByText('进入需求').click();
    await expect(card('ticket:T1')).toHaveClass(/pc-working/);
    await page.clock.install();await card('ticket:T1').getByText('进入工作流').click();
    await expect(card('stage:director_clip_trial')).toHaveClass(/pc-working/);
    await expect(card('stage:script')).not.toHaveClass(/pc-working/);
    await expect(card('job:J1')).toHaveClass(/pc-working/);
    await expect(canvas.getByRole('button',{name:'处理中 3',exact:true})).toBeEnabled();
    await canvas.getByRole('button',{name:'选择处理中节点'}).click();
    await canvas.locator('.pc-signal-item').filter({hasText:'视频引擎'}).click();
    await expect(card('job:J1')).toHaveClass(/pc-selected/);
    job.status='done';await page.clock.fastForward(15100);
    await expect(card('job:J1')).not.toHaveClass(/pc-working/);
    await expect(card('stage:director_clip_trial').getByText('收起记录')).toBeVisible();
    const camera=()=>canvas.locator('.pc-world').evaluate(e=>e.style.transform),before=await camera();
    ticket.status='director_clip_trial_ready';await signal();
    await expect(working).toHaveCount(0);await expect(card('ticket:T1')).toContainText('待确认');
    await expect(canvas.getByRole('button',{name:'处理中 0',exact:true})).toBeDisabled();
    await expect(card('event:e2')).toBeVisible();expect(await camera()).toBe(before);
});

test('总览一键跳到阻塞工单，折叠不漏告警，点选告警自动展开、居中',async({page})=>{
    const ticket={id:'T',title:'试生成',status:'blocked',requirement_id:'R',artifact_count:0};
    const events=[{id:'e1',stage:'trial',stage_name:'试生成',action:'接口超时',created_at:'2026-11-28T01:00',level:'warn'},
        {id:'e2',stage:'review',stage_name:'评审',action:'accept',created_at:'2026-11-28T02:00',level:'info'}];
    await page.route('**/canvas?**',r=>r.fulfill({json:new URL(r.request().url()).searchParams.has('ticket_id')
        ?{ticket,events,jobs:[{id:'J',engine:'H3',status:'tracking_lost'}],artifacts:[],files:[],previews:[]}
        :{project:{id:'smoke-p',name:'漫剧'},requirements:[{id:'R',title:'第一集'}],tickets:[ticket]}}));
    await page.addInitScript(()=>{
        localStorage.setItem('ads.chat.fullscreen','0');
        window.EventSource=class extends EventTarget {
            constructor(url){super();if(url.endsWith('/projects/smoke-p/events'))window.projectFeedFixture=this}
            close(){}
        };
    });
    await page.goto('/app');await page.locator('.project-open').first().click();await page.locator('[data-tab="canvas"]').click();
    const c=page.locator('#tab-canvas'),at=k=>c.locator('[data-key="'+k+'"]'),alerts=n=>c.getByRole('button',{name:'告警 '+n,exact:true});
    await alerts(1).click();await expect(at('ticket:T')).toHaveClass(/pc-selected/);
    await expect(at('ticket:T').locator('.pc-alert-label')).toHaveText('阻塞');
    await expect(c.getByRole('button',{name:'收起记录'})).toHaveCount(2);
    await expect(at('event:e2')).toBeAttached();await expect(alerts(3)).toBeEnabled();
    await at('stage:trial').getByText('收起记录').click();await expect(at('event:e1')).toHaveCount(0);
    events.push({id:'e3',stage:'review',action:'校验异常',level:'error',created_at:'2026-11-28T03:00'});
    await page.evaluate(()=>window.projectFeedFixture.dispatchEvent(new MessageEvent('log_added',{data:JSON.stringify({ticket_id:'T',level:'error',action:'校验异常'})})));
    await expect(alerts(4)).toBeEnabled();await expect(at('event:e1')).toHaveCount(0);
    await page.setViewportSize({width:430,height:840});
    await c.getByRole('button',{name:'选择告警节点'}).click();
    await expect(c.locator('.pc-signal-item')).toHaveCount(4);
    await c.locator('.pc-signal-item').filter({hasText:'接口超时'}).click();
    await expect(at('event:e1')).toHaveClass(/pc-selected/);await expect(at('stage:trial').getByText('收起记录')).toBeAttached();
    const box=await at('event:e1').boundingBox(),field=await c.locator('.pc-field').boundingBox();
    expect(Math.abs(box.x+box.width/2-field.x-field.width/2)).toBeLessThan(2);
    expect(Math.abs(box.y+box.height/2-field.y-field.height/2)).toBeLessThan(2);
    await alerts(4).click();await expect(at('ticket:T')).toHaveClass(/pc-selected/);
});

test('从标题或空白处平移不选中文字，松开后仍可操作节点',async({page})=>{
    const title='拖动画布时不应选中这段需求标题';
    await page.route('**/canvas?**',r=>r.fulfill({json:{
        project:{id:'smoke-p',name:'项目'},requirements:[{id:'R',title}],tickets:[],attachments:[]
    }}));
    await page.addInitScript(()=>localStorage.setItem('ads.chat.fullscreen','0'));
    await page.goto('/app',{waitUntil:'domcontentloaded'});
    await page.locator('.project-open').first().click();
    await page.locator('[data-tab="canvas"]').click();
    const field=page.locator('#tab-canvas .pc-field'),node=field.locator('[data-key="req:R"]');
    await expect(node.locator('h4')).toHaveText(title);
    const world=field.locator('.pc-world'),heading=await node.locator('h4').boundingBox();
    const viewport=await field.boundingBox(),selection=()=>page.evaluate(()=>window.getSelection().toString());
    async function pan(x,y,dx,dy){
        const before=await world.boundingBox();
        await page.mouse.move(x,y);await page.mouse.down();
        await page.mouse.move(x+dx,y+dy,{steps:6});
        expect(await selection()).toBe('');
        await page.mouse.up();
        expect(await selection()).toBe('');
        const after=await world.boundingBox();
        expect(after.x-before.x).toBeCloseTo(dx,0);
        expect(after.y-before.y).toBeCloseTo(dy,0);
    }
    await pan(heading.x+3,heading.y+heading.height/2,42,25);
    await pan(viewport.x+8,viewport.y+8,30,15);
    const before=await world.boundingBox();
    await page.keyboard.press('ArrowRight');
    expect((await world.boundingBox()).x).toBeLessThan(before.x);
    await node.getByRole('button',{name:'进入需求'}).click();
    await expect(page.getByRole('navigation',{name:'画布路径'}).locator('[aria-current]')).toHaveText(title);
});

test('新需求事件更新总览；子画布保持范围并可定位并列的新需求',async({page})=>{
    const requirements=[{id:'R1',title:'已有需求'}];
    await page.route('**/canvas?**',r=>r.fulfill({json:{
        project:{id:'smoke-p',name:'项目'},requirements,tickets:[],attachments:[]
    }}));
    await page.route('**/projects/smoke-p/chat/sessions?*',r=>r.fulfill({json:{sessions:[{id:'session',title:'项目会话',message_count:1}]}}));
    await page.route('**/projects/smoke-p/chat/sessions/session/messages',r=>r.fulfill({json:{messages:[{
        role:'assistant',content:'请确认',action_data:JSON.stringify({type:'confirm_requirement',title:'右栏创建',description:'离线样例'})
    }]}}));
    await page.addInitScript(()=>{
        localStorage.setItem('ads.chat.fullscreen','0');
        localStorage.setItem('ads.shell.rightOpen','1');
        localStorage.setItem('ads.shell.rightTab','chat');
        window.EventSource=class extends EventTarget {
            constructor(url){super();if(url.endsWith('/projects/smoke-p/events'))window.projectFeedFixture=this}
            close(){}
        };
    });
    await page.goto('/app',{waitUntil:'domcontentloaded'});
    await page.locator('.project-open').first().click();
    await page.locator('[data-tab="canvas"]').click();
    const canvas=page.locator('#tab-canvas'),req=id=>canvas.locator('[data-key="req:'+id+'"]');
    async function created(id,title){
        requirements.push({id,title});
        await page.evaluate(data=>window.projectFeedFixture.dispatchEvent(new MessageEvent('requirement_created',{data:JSON.stringify(data)})),{id,title});
    }
    await expect(req('R1')).toBeVisible();
    await canvas.getByRole('button',{name:'放大',exact:true}).click();
    const camera=()=>canvas.locator('.pc-world').evaluate(e=>e.style.transform);
    const original=await camera();
    await created('R2','第二个需求');
    await expect(req('R2')).toContainText('第二个需求');
    expect(await camera()).toBe(original);
    await req('R1').getByText('进入需求').click();
    await created('R3','聊天中创建的需求');
    const path=canvas.getByRole('navigation',{name:'画布路径'});
    await expect(path.locator('[aria-current]')).toHaveText('已有需求');
    await expect(req('R3')).toHaveCount(0);
    await path.getByRole('button',{name:'查看新需求'}).click();
    await expect(req('R3')).toHaveClass(/pc-selected/);
    await expect(canvas.locator('[data-key^="req:"]')).toHaveCount(3);

    // 当前页确认成功，即使 SSE 没到，回执也应更新画布并提供精确定位。
    await page.route('**/chat/confirm-create-requirement',r=>{
        const title=r.request().postDataJSON().title;
        requirements.push({id:'R4',title});
        return r.fulfill({json:{type:'requirement_created',requirement_id:'R4',title}});
    });
    const draft=page.locator('.chat-confirm-card').filter({hasText:'右栏创建'});
    await draft.getByRole('button',{name:'✅ 确认创建'}).click();
    await expect(req('R4')).toBeVisible();
    await expect(req('R3')).toHaveClass(/pc-selected/);
    await draft.getByRole('button',{name:'在画布定位'}).click();
    await expect(req('R4')).toHaveClass(/pc-selected/);
    await expect(path.locator('[aria-current]')).toHaveText('右栏创建');
});

test('从第一次 Verify 定位到工单看到失败记录，反查仍回到同一次事件', async ({page}) => {
    const pid='smoke-p', tid='TK-000001', req='R';
    const ticket={id:tid,title:'检查工单抽屉',status:'pending',requirement_id:req,artifact_count:0};
    const records=['openspec_verify_failed','openspec_verify'].map((action,i)=>({
        id:'verify-'+i,action,ticket_id:tid,project_id:pid,_stage:'review',_stage_name:'审核',
        created_at:'2026-11-28T10:0'+i+':00Z',_type:'log',_tier:'primary',_stage_exact:true,
        _detail:{rc:i?0:1,output:i?'retry passed':'first failed'},level:i?'info':'warning'
    }));
    await page.route('**/canvas?**',r=>r.fulfill({json:new URL(r.request().url()).searchParams.has('ticket_id')?
        {ticket,events:records.map(e=>({...e,stage:e._stage,stage_name:e._stage_name})),artifacts:[],files:[],jobs:[],previews:[]}:
        {project:{id:pid,name:'离线示例项目'},requirements:[{id:req,title:'验收'}],tickets:[ticket]}}));
    await page.route('**/tickets/'+tid+'/timeline',r=>r.fulfill({json:{timeline:records,stage_groups:[]}}));
    await page.addInitScript(()=>localStorage.setItem('ads.chat.fullscreen','0'));
    await page.goto('/app',{waitUntil:'domcontentloaded'});
    await page.locator('.project-open').first().click();
    await page.locator('[data-tab="canvas"]').click();
    const canvas=page.locator('#tab-canvas');
    await canvas.getByText('进入需求').click();
    await canvas.getByText('进入工作流').click();
    await expect(canvas.getByText('收起记录')).toBeVisible();
    const first=canvas.locator('[data-key="event:verify-0"]');
    await first.getByText('定位到工单').click();
    const evidence=page.locator('#openspecPanel .spec-evidence');
    await expect(evidence).toContainText('所选事件：规范校验失败');
    await expect(evidence).toContainText('first failed');
    await evidence.getByText('定位到画布').click();
    await expect(first).toHaveClass(/pc-selected/);

    const path=canvas.getByRole('navigation',{name:'画布路径'});
    const world=canvas.locator('.pc-world');
    const transform=()=>world.evaluate(el=>el.style.transform);
    const initial=await transform();
    await canvas.getByRole('button',{name:'放大',exact:true}).click();
    await canvas.locator('.pc-field').press('ArrowRight');
    const saved=await transform();
    expect(saved).not.toEqual(initial);
    const breadcrumb=container=>container.getByRole('navigation',{name:'工单来源'});
    const locate=()=>first.getByRole('button',{name:'定位到工单'}).click();
    const checkReturn=async()=>{
        await expect(path.locator('[aria-current]')).toHaveText('检查工单抽屉 · 工作流');
        await expect(first).toHaveClass(/pc-selected/);
        await expect(canvas.getByText('收起记录')).toBeVisible();
        await expect.poll(transform).toBe(saved);
    };

    await locate();
    await breadcrumb(page.locator('#drawerBody')).getByRole('button',{name:'返回画布'}).click();
    await checkReturn();

    await locate();
    await expect(breadcrumb(page.locator('#drawerBody'))).toBeVisible();
    await page.getByRole('button',{name:'隐藏右侧面板'}).click();
    await breadcrumb(page.locator('#tab-board')).getByRole('button',{name:'返回画布'}).click();
    await checkReturn();
});

test('从回收站工单返回画布保留历史范围和视角',async({page})=>{
    const pid='smoke-p', req='R';
    const ticket={id:'TK-000002',title:'历史工单',status:'trashed',previous_status:'done',requirement_id:req,artifact_count:0};
    await page.route('**/canvas?**',r=>{
        const params=new URL(r.request().url()).searchParams;
        return r.fulfill({json:params.has('ticket_id')?
            {ticket,events:[],artifacts:[],files:[],jobs:[],previews:[]}:
            {project:{id:pid,name:'离线示例项目'},requirements:[{id:req,title:'历史需求'}],
                tickets:params.get('include_history')==='true'?[ticket]:[]}});
    });
    await page.route('**/ticket-trash',r=>r.fulfill({json:{tickets:[ticket]}}));
    await page.addInitScript(()=>localStorage.setItem('ads.chat.fullscreen','0'));
    await page.goto('/app',{waitUntil:'domcontentloaded'});
    await page.locator('.project-open').first().click();
    await page.locator('[data-tab="canvas"]').click();
    const canvas=page.locator('#tab-canvas');
    const tools=canvas.getByRole('button',{name:'画布工具'});
    const history=canvas.getByRole('checkbox',{name:'包含回收站'});
    await tools.click();
    await history.click();
    await expect(canvas.getByText('1 张工单 · 0 条产物登记')).toBeVisible();
    await canvas.getByText('进入需求').click();
    const card=canvas.locator(`[data-key="ticket:${ticket.id}"]`);
    await card.getByRole('button',{name:'展开工作流'}).click();
    const transform=()=>canvas.locator('.pc-world').evaluate(el=>el.style.transform);
    const initial=await transform();
    await canvas.getByRole('button',{name:'放大',exact:true}).click();
    await canvas.locator('.pc-field').press('ArrowRight');
    const saved=await transform();
    expect(saved).not.toEqual(initial);

    await card.getByRole('button',{name:'定位到工单'}).click();
    const trash=page.getByRole('dialog',{name:'工单回收站'});
    await expect(trash.locator('.canvas-trash-entry.canvas-located')).toContainText(ticket.title);
    await trash.getByRole('navigation',{name:'工单来源'}).getByRole('button',{name:'返回画布'}).click();
    await expect(trash).toBeHidden();
    await expect(canvas.getByRole('navigation',{name:'画布路径'}).locator('[aria-current]')).toHaveText('历史需求');
    await expect(card.getByRole('button',{name:'收起工作流'})).toBeVisible();
    await expect.poll(transform).toBe(saved);
    await tools.click();
    await expect(history).toBeChecked();
});
