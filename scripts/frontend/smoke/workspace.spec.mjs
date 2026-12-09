import { test as base, expect } from '@playwright/test';

const test = base.extend({
    page: async ({ page }, use) => {
        const errors = [];
        page.on('pageerror', e => errors.push(e.message));
        await use(page);
        expect(errors).toEqual([]);
    },
});

test.beforeEach(async ({ page }, info) => {
    await page.addInitScript(fullscreen => localStorage.setItem('ads.chat.fullscreen', fullscreen), info.title.includes('聊天') ? '1' : '0');
    await page.goto('/app', { waitUntil: 'domcontentloaded' });
});

test('项目列表显示 API 返回的项目', async ({ page }) => {
    await expect(page.locator('#projectGrid .project-card')).toHaveText(/离线示例项目/);
    await expect(page.locator('#projectGrid .project-card')).toBeVisible();
});

test('项目库按可用宽度换列，长标题和展开标签不被截断，原图出错显示占位图', async ({ page }) => {
    const name = '带空格的项目 ' + 'LongName'.repeat(9);
    const projects = Array.from({length:19}, (_, i) => ({
        id:i === 0 ? 'smoke-p' : 'p-' + i, name:i ? '示例项目 ' + i : name, status:'active',
        traits:['engine:ue5','lang:cpp','lang:typescript','category:game'],
        description:'视口切换时仍可阅读的项目描述',
        preview_image:i === 0 ? '/missing-test-cover.jpg' : i === 1 ? '/static/assets/project-covers/comic.svg' : '',
    }));
    await page.route('**/api/projects', r => r.fulfill({json:{projects}}));
    await page.reload();
    const grid = page.locator('#projectGrid');
    const card = grid.locator('article').first();
    await expect(grid.locator('article')).toHaveCount(19);
    await expect(card.locator('img')).toHaveAttribute('src','/static/assets/project-covers/ridge.svg');
    await expect.poll(() => card.locator('img').evaluate(img => img.naturalWidth)).toBeGreaterThan(0);
    await expect(grid.locator('article').nth(1).locator('img')).toHaveAttribute('src',projects[1].preview_image);
    for (const [width, cols] of [[1440,4],[1200,3],[900,2],[390,1],[320,1]]) {
        await page.setViewportSize({width,height:760});
        await expect.poll(() => grid.evaluate(el => getComputedStyle(el).gridTemplateColumns.split(' ').length)).toBe(cols);
        const geometry = await card.evaluate(el => {
            const b = el.getBoundingClientRect(), img = el.querySelector('.project-card-cover').getBoundingClientRect();
            return { horizontal:img.right < b.right - 20, fits:[...el.querySelectorAll('.project-open,.project-chip,.project-more,.project-status')]
                .filter(n => n.getClientRects().length).every(n => {const r = n.getBoundingClientRect(); return r.left >= b.left && r.right <= b.right + 1 && r.bottom <= b.bottom;}),
                pageFits:document.documentElement.scrollWidth <= innerWidth };
        });
        expect(geometry).toEqual({horizontal:cols === 1,fits:true,pageFits:true});
    }
    const toggle = card.getByRole('button',{name:'展开其余 2 个标签'});
    await toggle.focus(); await page.keyboard.press('Enter');
    await expect(card.locator('.project-extra')).toContainText('Game');
    await expect(card.locator('.project-extra')).toBeVisible();
    await card.getByRole('button',{name:'收起其他标签'}).click();
    await expect(card.locator('.project-extra')).toBeHidden();
    await expect(page.locator('#projectListPage')).toBeVisible();
    await card.getByRole('button',{name,exact:true}).focus(); await page.keyboard.press('Enter');
    await expect(page.locator('#projectPage')).toBeVisible();
});

test('项目库组合筛选、搜索与名称排序，归档计数不随搜索改变', async ({ page }) => {
    const projects = [
        {id:'b',name:'Beta',status:'active',traits:['engine:ue5']},
        {id:'a',name:'Alpha',status:'archived',description:'镜头'},
        {id:'g',name:'Gamma',status:'archived',traits:['framework:react']},
    ];
    await page.route('**/api/projects', r => r.fulfill({json:{projects}}));
    await page.reload();
    const names = page.locator('#projectGrid .project-open');
    await expect(names).toHaveText(['Beta','Alpha','Gamma']);
    await page.getByRole('combobox',{name:'项目排序'}).selectOption('name');
    await expect(names).toHaveText(['Alpha','Beta','Gamma']);
    const archived = page.getByRole('button',{name:/已归档 2/});
    await archived.click();
    await page.getByRole('searchbox',{name:'搜索项目'}).fill('react');
    await expect(names).toHaveText(['Gamma']);
    await expect(archived).toHaveAttribute('aria-pressed','true');
    await page.getByRole('searchbox',{name:'搜索项目'}).fill('不存在');
    await expect(page.locator('#projectGrid')).toContainText('没有符合当前筛选条件的项目');
    await page.keyboard.press('Escape');
    await expect(names).toHaveText(['Alpha','Gamma']);
});

test('项目库首次读取时不显示零个项目，失败可重试，只有有效空列表才显示零', async ({ page }) => {
    let respond;
    const pending = new Promise(resolve => { respond = resolve; });
    await page.route('**/api/projects', async route => route.fulfill({ json: await pending }));
    await page.reload({ waitUntil: 'domcontentloaded' });
    const panel = page.locator('#globalPanel-projects');
    const status = panel.getByRole('status');
    const total = panel.locator('[data-project-filter="all"] span');
    const grid = panel.locator('#projectGrid');
    await expect(status).toHaveText('正在加载项目…');
    await panel.getByRole('searchbox').fill('项目');
    await expect(total).toHaveText('—');
    await expect(grid).toBeEmpty();
    respond({});
    await expect(status).toContainText('项目加载失败');
    await expect(total).toHaveText('—');
    await expect(grid).toBeEmpty();
    await page.route('**/api/projects', r => r.fulfill({json:{projects:[]}}));
    await panel.getByRole('button', {name:'重试'}).click();
    await expect(total).toHaveText('0');
    await expect(grid).toContainText('还没有项目');
    await expect(grid).toHaveAttribute('aria-busy', 'false');
    await expect(status).toBeHidden();
});

test('项目库返回列表时刷新失败仍能浏览和筛选，重试成功后换成最新列表', async ({ page }) => {
    const panel = page.locator('#globalPanel-projects');
    const names = panel.locator('.project-open');
    const total = panel.locator('[data-project-filter="all"] span');
    await expect(names).toHaveText(['离线示例项目']);
    await names.first().click();
    await page.route('**/api/projects', r => r.fulfill({status:503,json:{detail:'服务暂不可用'}}));
    await page.locator('#breadcrumb a').first().click();
    await expect(panel.getByRole('status')).toContainText('当前显示上次加载的项目列表');
    await expect(names).toHaveText(['离线示例项目']);
    await expect(total).toHaveText('1');
    const search = panel.getByRole('searchbox');
    await search.fill('不匹配');
    await expect(names).toHaveCount(0);
    await search.fill('离线');
    await expect(names).toHaveText(['离线示例项目']);
    await page.route('**/api/projects', r => r.fulfill({json:{projects:[
        {id:'new',name:'新的离线项目'}, {id:'other',name:'另一个项目'}
    ]}}));
    await panel.getByRole('button', {name:'重试'}).click();
    await expect(names).toHaveText(['新的离线项目']);
    await expect(total).toHaveText('2');
    await expect(panel.getByRole('status')).toBeHidden();
});

test('项目库请求一直没有完成时可在超时后重试', async ({ page }) => {
    await page.clock.install();
    await page.route('**/api/projects', () => {}); // 模拟已连接但服务端一直不返回。
    await page.reload({ waitUntil:'domcontentloaded' });
    const panel = page.locator('#globalPanel-projects');
    await expect(panel.getByRole('status')).toHaveText('正在加载项目…');
    await page.clock.fastForward(30_001);
    await expect(panel.getByRole('status')).toContainText('等待项目列表超时');
    await expect(panel.locator('[data-project-filter="all"] span')).toHaveText('—');
    await page.route('**/api/projects', r => r.fulfill({json:{projects:[{id:'ok',name:'超时后恢复'}]}}));
    await panel.getByRole('button', {name:'重试'}).click();
    await expect(panel.locator('.project-open')).toHaveText(['超时后恢复']);
});

test('项目列表恢复非全屏布局后，第一次点击即可打开右侧助手', async ({ page }) => {
    const toggle = page.locator('#topbarChatToggle');
    await expect(page.locator('#projectGrid .project-card')).toBeVisible();
    await expect(page.locator('#chatPanel')).toBeHidden();
    await expect(toggle).toHaveAttribute('aria-expanded', 'false');
    await toggle.click();
    await expect(page.locator('#chatInput')).toBeVisible();
    await expect(toggle).toHaveAttribute('aria-expanded', 'true');
});

test('首页操作能打开弹窗，再按带参数的按钮关闭', async ({ page }) => {
    await page.getByRole('button', { name: '+ 新建项目' }).click();
    const modal = page.locator('#createProjectModal');
    await expect(modal).toHaveCSS('opacity', '1');
    await expect(modal).toHaveCSS('pointer-events', 'auto');
    await modal.locator('button[data-ui-action="closeModal"]').first().click();
    await expect(modal).toHaveCSS('opacity', '0');
    await expect(modal).toHaveCSS('pointer-events', 'none');
});

test('从项目看板打开工单抽屉', async ({ page }) => {
    await page.locator('#projectGrid .project-card').click();
    await page.locator('#col-pending .ticket-card').click();
    await expect(page.locator('#drawerTitle')).toHaveText('检查工单抽屉');
    await expect(page.locator('#drawerBody')).toContainText('抽屉详情的独立样本文字');
    await expect(page.locator('#drawerBody')).toBeVisible();
});

test('全局聊天发送并显示流式答复', async ({ page }) => {
    await page.locator('#chatInput').fill('测试消息');
    await page.locator('#chatSendBtn').click();
    await expect(page.locator('#chatMessages .chat-msg.user').last()).toContainText('测试消息');
    await expect(page.locator('#chatMessages .chat-msg.assistant').last()).toContainText('离线已收到：测试消息');
});

async function mockAssistantHistory(page) {
    for (const [base, id, content] of [
        ['/api/chat', 'global-only', '仅属于全局的记录'],
        ['/api/projects/smoke-p/chat', 'project-only', '仅属于项目的记录'],
    ]) {
        await page.route('**' + base + '/sessions?*', r => r.fulfill({json:{sessions:[{id, title:content, message_count:1}]}}));
        await page.route('**' + base + '/sessions/' + id + '/messages', r => r.fulfill({json:{messages:[{role:'assistant', content}]}}));
    }
    await page.addInitScript(() => {
        localStorage.setItem('ads.shell.rightOpen', '1');
        localStorage.setItem('ads.shell.rightTab', 'chat');
    });
    await page.reload();
    await page.locator('#topbarChatToggle').click();
    await expect(page.locator('#chatMessages')).toContainText('仅属于全局的记录');
}

test('右侧助手进入项目、返回列表时分别显示各自的记录', async ({ page }) => {
    await mockAssistantHistory(page);
    await page.locator('#projectGrid .project-card').click();
    const messages = page.locator('#chatMessages');
    await expect(messages).toBeVisible();
    await expect(messages).toContainText('仅属于项目的记录');
    await expect(messages).not.toContainText('仅属于全局的记录');
    await page.locator('#breadcrumb a').first().click();
    await page.locator('#topbarChatToggle').click();
    await expect(messages).toContainText('仅属于全局的记录');
    await expect(messages).not.toContainText('仅属于项目的记录');
});

test('右侧助手进入项目时立即解绑尚未完成的全局回复', async ({ page }) => {
    await mockAssistantHistory(page);
    let release;
    const gate = new Promise(resolve => { release = resolve; });
    await page.route('**/api/chat/stream', async r => {
        await gate;
        await r.fulfill({contentType:'text/event-stream', body:'event: text_delta\ndata: {"delta":"迟到的全局回复"}\n\nevent: message_done\ndata: {}\n\n'});
    });
    const requested = page.waitForRequest('**/api/chat/stream');
    await page.locator('#chatInput').fill('全局发送中');
    await page.locator('#chatSendBtn').click();
    await requested;
    let releaseProject;
    const projectGate = new Promise(resolve => { releaseProject = resolve; });
    await page.route('**/api/projects/smoke-p/chat/stream', async r => {
        expect(r.request().postDataJSON().chat_session_id).toBe('project-only');
        await projectGate;
        await r.fulfill({contentType:'text/event-stream', body:'event: text_delta\ndata: {"delta":"本项目的新回复"}\n\nevent: message_done\ndata: {}\n\n'});
    });
    try {
        await page.locator('#projectGrid .project-card').click();
        await expect(page.locator('#chatMessages')).toContainText('仅属于项目的记录');
        await expect(page.locator('#chatMessages')).not.toContainText('全局');
        const sending = page.waitForRequest('**/api/projects/smoke-p/chat/stream');
        await page.locator('#chatInput').fill('在项目继续');
        await page.locator('#chatSendBtn').click();
        await sending;
        const finished = page.waitForResponse('**/api/chat/stream');
        release();
        await (await finished).finished();
        await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
        await expect(page.locator('#chatSendBtn')).toBeDisabled();
        await expect(page.locator('#chatTyping')).toBeVisible();
    } finally { release(); releaseProject(); }
    await expect(page.locator('#chatMessages')).toContainText('本项目的新回复');
    await expect(page.locator('#chatMessages')).not.toContainText('迟到的全局回复');
});

test('右栏关闭时进入空项目也清空上个工作区的消息', async ({ page }) => {
    await mockAssistantHistory(page);
    await page.route('**/api/projects/smoke-p/chat/sessions/project-only/messages', r => r.fulfill({json:{messages:[]}}));
    await page.route('**/api/projects/smoke-p/chat/history?*', r => r.fulfill({json:{messages:[{role:'assistant',content:'其他旧会话'}]}}));
    await page.locator('#topbarChatToggle').click();
    await page.evaluate(() => {
        localStorage.setItem('ads.shell.rightOpen', '0');
        document.getElementById('groupChatMessages').textContent = '旧群聊记录';
    });
    await page.locator('#projectGrid .project-card').click();
    await expect(page.locator('#chatMessages')).toBeHidden();
    await expect(page.locator('#chatMessages, #groupChatMessages')).toHaveText(['','']);
    await page.evaluate(async () => (await import('/static/js/shell.js')).adsShell.openRight({tab:'chat'}));
    await expect(page.locator('#chatMessages .chat-welcome-title')).toContainText('离线示例项目');
    await expect(page.locator('#chatMessages')).not.toContainText('其他旧会话');
});

test('已离开的项目返回历史时不能更改全局会话或标题', async ({ page }) => {
    await mockAssistantHistory(page);
    let release;
    const gate = new Promise(resolve => { release = resolve; });
    const pending = '**/api/projects/smoke-p/chat/sessions?limit=10';
    await page.route(pending, async r => {
        await gate;
        await r.fulfill({json:{sessions:[{id:'late-project-session'}]}});
    });
    const requested = page.waitForRequest(pending);
    await page.locator('#projectGrid .project-card').click();
    await requested;
    try {
        await page.locator('#breadcrumb a').first().click();
        await page.locator('#topbarChatToggle').click();
        await expect(page.locator('#chatMessages')).toContainText('仅属于全局的记录');
        const finished = page.waitForResponse(pending);
        release();
        await (await finished).finished();
        await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
        const id = await page.evaluate(async () => (await import('/static/js/state.js')).projectState.currentChatSessionId);
        expect(id).toBe('global-only');
        await expect(page.locator('#chatPanelSessionTitle')).toHaveText('仅属于全局的记录');
    } finally { release(); }
});

test('全屏分屏中选择项目会替换旧消息，切回全局能恢复原记录', async ({ page }) => {
    await mockAssistantHistory(page);
    const deleted = [];
    page.on('request', r => { if (r.method() === 'DELETE') deleted.push(r.url()); });
    await page.locator('#chatFullscreenBtn').click();
    await page.locator('#chatSplitBtn').click();
    await expect(page.locator('#split-msg-main')).toContainText('仅属于全局的记录');
    await page.locator('#chatPanelTitleArea').click();
    await page.locator('.ps-item').click();
    await expect(page.locator('#chatMessages')).toBeVisible();
    await expect(page.locator('#chatMessages')).toContainText('仅属于项目的记录');
    await expect(page.locator('#chatSplitContainer .chat-split-pane')).toHaveCount(0);
    await page.locator('#chatPanelTitleArea').click();
    await page.locator('.ps-global').click();
    await expect(page.locator('#chatMessages')).toContainText('仅属于全局的记录');
    expect(deleted).toEqual([]);
});

test('从项目工作台全屏切到另一项目，退出后看板与助手仍属于同一项目', async ({ page }) => {
    await mockAssistantHistory(page);
    await page.locator('#projectGrid .project-card').click();
    await expect(page.locator('#chatMessages')).toContainText('仅属于项目的记录');
    const other = {id:'other-p',name:'第二个项目',traits:[]};
    await page.route('**/api/projects', r => r.fulfill({json:{projects:[other]}}));
    await page.route('**/api/projects/other-p', r => r.fulfill({json:other}));
    await page.route('**/api/projects/other-p/chat/sessions?*', r => r.fulfill({json:{sessions:[{id:'other-session'}]}}));
    await page.route('**/api/projects/other-p/chat/sessions/other-session/messages', r => r.fulfill({json:{messages:[{role:'assistant',content:'第二个项目的记录'}]}}));
    await page.locator('#chatFullscreenBtn').click();
    await page.locator('#chatPanelTitleArea').click();
    await page.locator('.ps-item').click();
    await expect(page.locator('#chatMessages')).toContainText('第二个项目的记录');
    await page.locator('#chatFullscreenBtn').click();
    await expect(page.locator('#breadcrumb .bc-current')).toHaveText(other.name);
    await expect(page.locator('#chatMessages')).toBeVisible();
    await expect(page.locator('#chatMessages')).toContainText('第二个项目的记录');
});

test('自动化任务保留名称原文，删除后显示空列表，选择模型后关闭菜单', async ({ page }) => {
    const name = "Alice's <draft> & review";
    let deleted = false;
    await page.route('**/api/automation/tasks?**', route => route.fulfill({json: {
        tasks: deleted ? [] : [{id:'task-demo', project_id:'sample', name, enabled:1}],
    }}));
    await page.route('**/api/automation/tasks/task-demo', route => {
        expect(route.request().method()).toBe('DELETE');
        deleted = true;
        return route.fulfill({status:204});
    });
    await page.locator('#projectGrid .project-card').click();
    // 导航栏分组可折叠；使用现有导航入口进入这个面板。
    await page.locator('[data-tab="automation"]').first().dispatchEvent('click');
    await expect(page.locator('.automation-task-name')).toHaveText(name);
    const dialog = page.waitForEvent('dialog').then(async d => {
        expect(d.message()).toContain(name);
        await d.accept();
    });
    await page.getByRole('button', {name:'删除', exact:true}).filter({visible:true}).first().click();
    await dialog;
    await expect(page.locator('#automationTaskEmpty')).toBeVisible();
    await page.locator('#tab-automation button[data-ui-action="showAddAutomationModal"]').click();
    await page.locator('.automation-model-select').click();
    await page.locator('.automation-model-option').filter({hasText:'Sonnet'}).click();
    await expect(page.locator('#autoModelLabel')).toHaveText('Sonnet 4.6');
    await expect(page.locator('#autoModelDropdown')).toBeHidden();
});

test('缺陷卡片的动作只执行一次，详情可读可关闭', async ({ page }) => {
    let detailReads = 0;
    let starts = 0;
    const sample = {id:'sample-bug', title:"Alice's <issue> & review", description:'显示正文', priority:'high',
                    status:'open', created_at:'2026-11-27'};
    await page.route('**/api/projects/*/bugs', route => route.fulfill({json:{bugs:[sample]}}));
    await page.route('**/api/projects/*/bugs/sample-bug', route => {
        detailReads++;
        return route.fulfill({json:{bug:sample}});
    });
    await page.route('**/api/projects/*/bugs/sample-bug/start-fix', route => {
        starts++;
        return route.fulfill({json:{status:'ok'}});
    });
    await page.locator('#projectGrid .project-card').click();
    await page.locator('[data-tab="bugs"]').first().dispatchEvent('click');
    const card = page.locator('#bugList .bug-card');
    await expect(card.locator('.bug-card-title')).toHaveText(sample.title);
    await card.getByRole('button', {name:'开始修复'}).click();
    await expect.poll(() => starts).toBe(1);
    await card.locator('.bug-card-title').click();
    const modal = page.locator('#bugDetailModal');
    await expect(modal).toHaveCSS('pointer-events', 'auto', {timeout:2500});
    await expect(modal).toContainText(sample.title);
    expect(detailReads).toBe(1);
    await modal.getByRole('button', {name:'关闭', exact:true}).click();
    await expect(modal).toHaveCount(0);
});

test('路线图保留未关联需求的原文，在两种视图中均可展开到工单', async ({ page }) => {
    await page.locator('#projectGrid .project-card').click();
    await page.locator('[data-tab="roadmap"]').first().dispatchEvent('click');
    const gantt = page.locator('#roadmapGanttContainer');
    await expect(gantt.locator('.gantt-label title')).toHaveText("Alice's <plan> & review");
    await gantt.locator('.gantt-expand-icon').click();
    await expect(gantt.locator('.gantt-label-ticket')).toContainText('检查工单抽屉');
    await page.locator('#roadmapViewList').click();
    const list = page.locator('#roadmapListContainer');
    await expect(list.locator('.roadmap-list-title')).toHaveText("Alice's <plan> & review");
    await list.locator('.roadmap-list-header').click();
    await list.locator('.roadmap-ticket-row').click();
    await expect(page.locator('#drawerTitle')).toHaveText('检查工单抽屉');
});


test('需求操作传递原始标题，展开后的工单只打开一次', async ({ page }) => {
    const title = "Alice's <需求> & 第一行\\n第二行";
    const requirement = {id:"r-01", title, priority:"medium", status:"submitted", ticket_count:1};
    const ticket = {id:"TK-000001", title:"检查工单抽屉", status:"pending", priority:2};
    await page.route('**/api/projects/*/requirements', route => route.fulfill({json:{requirements:[requirement]}}));
    await page.route('**/api/projects/*/requirements/r-01', route => route.fulfill({json:{...requirement,tickets:[ticket]}}));
    await page.locator('#projectGrid .project-card').click();
    await page.locator('[data-tab="requirements"]').first().dispatchEvent('click');
    const list = page.locator('#requirementList');
    await expect(list.locator('.req-table-title')).toHaveText(title);
    const dialog = page.waitForEvent('dialog').then(async d => {
        expect(d.message()).toContain(title);
        await d.dismiss();
    });
    await list.locator('.req-delete-btn').click();
    await dialog;
    await list.locator('.req-expand-arrow').click();
    await list.locator('.req-sub-ticket-row').click();
    await expect(page.locator('#drawerTitle')).toHaveText('检查工单抽屉');
});

test('流水线展开只切换子任务，选择带引号的任务后才打开日志', async ({ page }) => {
    const requirement = {id:'req-pipeline', title:'离线流水线', status:'submitted', ticket_count:1};
    const job = {id:'job-"a\'b', title:'编译工作', status:'running', subtasks:[{title:'预检查', status:'pending'}]};
    await page.route('**/api/projects/*/requirements', r => r.fulfill({json:{requirements:[requirement]}}));
    await page.route('**/api/projects/*/requirements/req-pipeline/pipeline', r => r.fulfill({json:{
        requirement, stages:[{key:"dev's stage", name:'开发', jobs:[job]}],
    }}));
    await page.locator('#projectGrid .project-card').click();
    await page.locator('[data-tab="requirements"]').first().dispatchEvent('click');
    await page.locator('#requirementList .req-table-title').click();
    const card = page.locator('#pipelineStagesRow .pl-job-card');
    await expect(card).toHaveAttribute('data-job-id', job.id);
    const children = card.locator('.pl-job-subtasks');
    const expanded = await children.evaluate(n => n.classList.contains('expanded'));
    await card.locator('.pl-job-expand').click();
    expect(await children.evaluate(n => n.classList.contains('expanded'))).toBe(!expanded);
    await expect(page.locator('#pipelineJobLogPanel')).not.toHaveClass(/active/);
    await card.locator('.pl-job-name').click();
    await expect(page.locator('#jobLogTitle')).toHaveText(job.title);
    await expect(card).toHaveClass(/active/);
});

test('构建详情每次只读取一份记录，旧请求不能更改新抽屉', async ({ page }) => {
    const first = {id:'old', build_type:'ubt_compile', status:'running', branch:'旧分支'};
    const next = {id:'next', build_type:'ubt_compile', status:'success', branch:"Alice's <分支>"};
    let release;
    const delayed = new Promise(resolve => { release = resolve; });
    const counts = {old:0, next:0};
    await page.route('**/ci/builds?*', r => r.fulfill({json:{builds:[first,next]}}));
    await page.route('**/ci/builds/old', async r => {
        counts.old++;
        await delayed;
        await r.fulfill({json:{...first,raw_output_tail:'旧输出'}});
    });
    await page.route('**/ci/builds/next', r => {
        counts.next++;
        return r.fulfill({json:{...next,raw_output_tail:'新输出'}});
    });
    await page.locator('#projectGrid .project-card').click();
    await page.locator('[data-tab="cicd"]').first().dispatchEvent('click');
    const rows = page.locator('#cicdBuildHistory tbody tr');
    await expect(rows.nth(1)).toContainText(next.branch);
    await rows.first().getByRole('button',{name:'详情'}).click();
    await expect.poll(() => counts.old).toBe(1);
    await page.locator('#ciBuildDetailDrawer .btn-icon').click();
    await rows.nth(1).getByRole('button',{name:'详情'}).click();
    await expect(page.locator('#ciDetailBody')).toContainText('新输出');
    const response = page.waitForResponse('**/ci/builds/old');
    release();
    await (await response).finished();
    await expect(page.locator('#ciDetailBody')).toContainText('新输出');
    expect(counts).toEqual({old:1, next:1});
});

test('外部会话选择最近 30 天时发送天数，失败后保留原会话', async ({ page }) => {
    const session = {id:'ext-sample', title:'本地历史会话'};
    await page.route('**/external-sessions?*', r => r.fulfill({json:{roots:['fixture'], sessions:[session]}}));
    await page.route('**/external-sessions/cursor/ext-sample', r => r.fulfill({json:{...session, messages:[]}}));
    let received;
    await page.route('**/external-sessions/cursor/ext-sample/import', r => {
        received = r.request().postDataJSON();
        return r.fulfill({status:409, json:{detail:'离线拒绝写入'}});
    });
    await page.locator('#projectGrid .project-card').click();
    await page.locator('[data-tab="external-sessions"]').first().dispatchEvent('click');
    const button = page.locator('#esImportBtn');
    await button.click();
    const notice = page.waitForEvent('dialog').then(async d => {
        expect(d.message()).toContain('离线拒绝写入');
        await d.dismiss();
    });
    await page.locator('#esImportModal').getByRole('button',{name:'最近 30 天'}).click();
    await notice;
    expect(received).toEqual({scope:'last_days', days:30});
    await expect(page.locator('.es-session-header')).toContainText(session.title);
    await expect(button).toBeEnabled();
});

test('仓库目录加载失败后可重试，选择子文件按原始路径读取', async ({ page }) => {
    const dir = "Alice's folder";
    const name = 'file "A&B".txt';
    const repo = {key:'main', name:'样例仓库', source:'primary', vcs:'git'};
    let attempts = 0;
    await page.route('**/api/projects/*/repos', r => r.fulfill({json:{git:[repo], repos:[repo]}}));
    await page.route('**/repos/main/tree*', async r => {
        const path = new URL(r.request().url()).searchParams.get('path');
        if (!path) return r.fulfill({json:{entries:[{type:'directory',name:dir,path:dir,has_children:true}]}});
        expect(path).toBe(dir);
        if (++attempts === 1) return r.fulfill({status:503,json:{detail:'请重试'}});
        return r.fulfill({json:{entries:[{type:'file',name,path:dir+'/'+name}]}});
    });
    await page.route('**/git/file?*', r => {
        expect(new URL(r.request().url()).searchParams.get('path')).toBe(dir+'/'+name);
        return r.fulfill({json:{content:'子目录中的文件正文'}});
    });
    await page.locator('#projectGrid .project-card').click();
    await page.locator('[data-tab="repo"]').first().dispatchEvent('click');
    const folder = page.locator('#repoTree .tree-dir').first();
    await folder.click();
    await expect(page.locator('#repoTree .tree-load-error')).toContainText('请重试');
    await folder.click();
    await page.locator('#repoTree .tree-file').click();
    await expect(page.locator('#fileCodeWrap')).toContainText('子目录中的文件正文');
    expect(attempts).toBe(2);
});

test('工单历史重复打开后仍可展开上个版本', async ({ page }) => {
    const name = "Alice's <检查> & review";
    const artifacts = [
        {id:'old', name, type:'report', content:'第一版正文', created_at:'2026-11-25'},
        {id:'new', name, type:'report', content:'第二版正文', created_at:'2026-11-26'},
    ];
    await page.route('**/api/projects/*/tickets/TK-000001', async route => {
        const original = await route.fetch();
        await route.fulfill({json:{...await original.json(), artifacts}});
    });
    await page.locator('#projectGrid .project-card').click();
    await page.locator('#col-pending .ticket-card').click();
    const modal = page.locator('#artifactHistoryModal');
    for (let i = 0; i < 2; i++) {
        await page.locator('#drawerBody .artifact-history-btn').click();
        await expect(modal.locator('h3')).toContainText(name);
        const preview = modal.locator('.collapsible-preview');
        await expect(preview).toHaveText('第一版正文');
        await expect(preview).not.toHaveClass(/expanded/);
        await modal.locator('.collapsible-toggle').click();
        await expect(preview).toHaveClass(/expanded/);
        await modal.locator('[data-ui-action="closeModal"]').click();
        await expect(modal).toHaveCSS('pointer-events', 'none');
    }
});

test('OpenSpec 阶段产物区分重试事件与归档文件，并保留阶段树', async ({ page }) => {
    const log=(id,action,detail,stage)=>({id,ticket_id:'TK-000001',_tier:'primary',_type:'log',_stage:stage,
        _stage_name:stage,action,detail:JSON.stringify(detail),created_at:'2026-11-27T10:00:00',level:'info'});
    const logs=[log('a','openspec_apply_partial',{files:['src/view.ts'],evidence_id:'attempt1'},'开发'),
        log('c','complete',{openspec_evidence_id:'attempt1',git_commit:'abcdef1'},'开发'),
        log('v1','openspec_verify_failed',{rc:7,output:'缺少场景 · 第一次校验'},'校验'),
        log('v2','openspec_verify',{rc:0,output:'第二次校验通过'},'校验'),
        log('ar','openspec_archive',{},'归档')];
    await page.route('**/openspec/status',r=>r.fulfill({json:{initialized:true}}));
    await page.route('**/openspec/ticket/*/specs',r=>r.fulfill({json:{openspec_stage:'archived',files:{},location:'missing',
        archives:[{path:'openspec/changes/archive/2026-11-27-c-000001',files:{tasks:{path:'tasks.md',content:'- [x] A\n- [ ] B'},proposal:{path:'proposal.md',content:'已归档的提案'}}}]}}));
    await page.route('**/api/tickets/*/timeline',r=>r.fulfill({json:{timeline:logs,stage_groups:[]}}));
    await page.route('**/git/commit/abcdef1',r=>r.fulfill({json:{files:[{status:'M',path:'src/view.ts',patch:'@@\n+new content'}]}}));
    await page.locator('#projectGrid .project-card').click();
    await page.locator('#col-pending .ticket-card').click();
    const panel=page.locator('#openspecPanel'), tree=page.locator('#unifiedTimeline');
    await expect(tree.locator('.timeline-stage')).toHaveCount(3);
    await tree.locator('.timeline-stage-header').nth(1).click();
    await tree.locator('[data-log-id=v1]').getByRole('button',{name:'查看产物'}).click();
    await expect(panel).toContainText('退出码：7'); await expect(panel).toContainText('第一次校验');
    await page.locator('[data-spec-phase=verify]').click();
    await expect(panel).toContainText('退出码：0'); await expect(panel).not.toContainText('第一次校验');
    await page.locator('[data-spec-phase=apply]').click();
    await expect(panel).toContainText('实施部分完成'); await expect(panel).toContainText('1/2');
    await expect(panel.getByRole('button',{name:'src/view.ts'})).toBeVisible();
    await panel.getByRole('button',{name:/查看本次提交/}).click();
    await expect(panel.locator('.spec-commit')).toContainText('src/view.ts');
    await page.locator('[data-spec-phase=archive]').click();
    await expect(panel).toContainText('已归档的提案');
});

test('OpenSpec 工单有阶段但目录缺失时保留文件区，读取失败可重试', async ({ page }) => {
    let fails=true;
    await page.route('**/openspec/status',r=>r.fulfill({json:{initialized:true}}));
    await page.route('**/openspec/ticket/*/specs',r=>fails?r.fulfill({status:503,json:{detail:'离线'}}):
        r.fulfill({json:{openspec_stage:'proposed',files:{},archives:[],location:'missing'}}));
    await page.route('**/api/tickets/*/timeline',r=>r.fulfill({json:{timeline:[],stage_groups:[]}}));
    await page.locator('#projectGrid .project-card').click();
    await page.locator('#col-pending .ticket-card').click();
    const panel=page.locator('#openspecPanel');
    await expect(panel).toContainText('暂时无法读取');
    fails=false; await panel.getByRole('button',{name:'重新读取'}).click();
    await expect(panel).toContainText('当前工作目录未找到本单规范产物');
    await expect(panel).not.toContainText('本单暂无规范记录');
});

test('OpenSpec 历史加载后保留所选文件，并可来回切换', async ({ page }) => {
    let finishHistory;
    const waiting = new Promise(resolve => { finishHistory = resolve; });
    await page.route('**/openspec/ticket/*/specs', route => route.fulfill({json:{files:{
        proposal:{content:'提案正文'}, design:{content:'设计正文'},
    }}}));
    await page.route('**/openspec/ticket/*/spec-versions', async route => {
        await waiting;
        await route.fulfill({json:{versions:[{version:2,change_summary:'最新版'},{version:1,change_summary:'上次的记录'}]}});
    });
    await page.locator('#projectGrid .project-card').click();
    await page.locator('#col-pending .ticket-card').click();
    const tabs = page.locator('#openspecTabs'), content = page.locator('#openspecContent');
    try {
        await tabs.getByRole('button', {name:/Design/}).click();
        await expect(content).toContainText('设计正文');
    } finally { finishHistory(); }
    const history = tabs.getByRole('button', {name:/历史/});
    await expect(history).toBeVisible();
    await expect(tabs.locator('.active')).toContainText('Design');
    for (let i=0; i<2; i++) {
        await history.click();
        await expect(content).toContainText('上次的记录');
        await tabs.getByRole('button',{name:/Proposal/}).click();
        await expect(content).toContainText('提案正文');
    }
});

test('聊天流结束后草稿卡可取消，答复工具栏仍能下载', async ({ page }) => {
    const title = "Alice's <草稿> & review";
    await page.route('**/api/**/stream', route => {
        const event = (name, data) => 'event: ' + name + '\ndata: ' + JSON.stringify(data) + '\n\n';
        return route.fulfill({contentType:'text/event-stream', body:
            event('text_delta', {delta:'请检查工单草稿'}) +
            event('action', {type:'confirm_direct_ticket',title,description:'本次草稿'}) +
            event('message_done',{msg_id:'smoke-draft'})});
    });
    await page.locator('#chatInput').fill('起草');
    await page.locator('#chatSendBtn').click();
    const bubble = page.locator('#chatMessages .chat-msg.assistant').last();
    const card = bubble.locator('.chat-action-card[data-title]');
    await expect(card).toHaveAttribute('data-title', title);
    await expect(card).toHaveAttribute('data-message-id', 'smoke-draft');
    await card.getByRole('button',{name:/取消/}).click();
    await expect(bubble).toContainText('已取消');
    const download = page.waitForEvent('download');
    await bubble.getByTitle('下载为本地 Markdown 文件').click();
    expect((await download).suggestedFilename()).toMatch(/\.md$/);
});

test('群聊恢复后的黑板话题在移到侧栏后仍能展开', async ({ page }) => {
    const title = "上周的 '方案' & 修改";
    await page.route('**/api/projects/*/chat/sessions?**', route => route.fulfill({json:{sessions:[{id:'group1',source:'group'}]}}));
    await page.route('**/api/projects/*/chat/sessions/group1/messages', route => route.fulfill({json:{messages:[
        {kind:'utterance', role:'assistant', speaker:'DevAgent', content:'这是历史发言'},
    ]}}));
    await page.route('**/api/projects/*/chat/group/board?**', route => route.fulfill({json:{board:{topic_nodes:[
        {title,goal:{goal:'整理验收条件',acceptance_criteria:['已记录']}},
    ]}}}));
    await page.locator('#projectGrid .project-card').click();
    // 项目壳层会按用户工作台布局折叠聊天面板。
    await page.evaluate(async () => (await import('/static/js/shell.js')).adsShell.openRight({tab:'chat'}));
    await page.locator('#chatModeGroup').dispatchEvent('click');
    await expect(page.locator('#groupChatMessages .board-node')).toHaveCount(1);
    await page.locator('#chatFullscreenBtn').dispatchEvent('click');
    const node = page.locator('#groupBoardSidebar .board-node');
    await expect(node.locator('.board-node-title')).toContainText(title);
    await node.locator('.board-node-title').click();
    await expect(node.locator('.board-node-body')).toBeVisible();
    await expect(node).toContainText('整理验收条件');
    await node.locator('.board-node-title').click();
    await expect(node.locator('.board-node-body')).toBeHidden();
});

test('在时间轴回复日志时保留原始记录，并可从折叠阶段展开', async ({ page }) => {
    const id = "note-'a'&2";
    const log = (key, stage, agent) => ({id:key, _tier:'primary', _type:'log', _stage:stage, agent_type:agent,
        action:'assign', ticket_id:'TK-000001', level:'info', detail:'{}', created_at:'2026-11-26T08:00:01'});
    await page.route('**/api/tickets/TK-000001/timeline', route => route.fulfill({json:{
        timeline:[log(id,'plan','PlannerAgent'),log('note-3','develop','DevAgent')],
        stage_groups:['plan','develop'],
    }}));
    await page.locator('#projectGrid .project-card').click();
    await page.locator('#col-pending .ticket-card').click();
    const timeline = page.locator('#unifiedTimeline');
    const row = timeline.locator('.log-item').filter({hasText:'PlannerAgent'});
    if (!await row.count()) await timeline.locator('.timeline-stage-header').first().click();
    await row.locator('.log-comment-btn').click();
    const box = row.locator('.log-inline-comment-box');
    await expect(box).toBeVisible();
    await box.locator('textarea').fill('核对原记录');
    await box.getByRole('button',{name:'取消'}).click();
    await expect(box).toBeHidden();
    await expect(row).toHaveAttribute('data-log-id', id);
});

test('离线聊天从消息恢复，旧页面不参与渲染，代码与下载可操作', async ({ page }) => {
    const imageData = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+i7WQAAAAASUVORK5CYII=';
    await page.route('**/api/chat/sessions?**', r => r.fulfill({status:503,json:{detail:'离线'}}));
    await page.evaluate(imageData => localStorage.setItem('ai_dev_global_chat_v1', JSON.stringify({
        history:[
            {role:'user',content:[{type:'image',source:{type:'base64',media_type:'image/png',data:imageData}},{type:'text',text:'看一下这张图'}]},
            {role:'assistant',content:'```js\nline1\nline2\nline3\nline4\n```'},
        ],
        dom:'<div id="old-saved-dom">旧 HTML</div>',
    })), imageData);
    await page.reload({waitUntil:'domcontentloaded'});
    const messages = page.locator('#chatMessages');
    await expect(messages.locator('.chat-msg.user')).toContainText('看一下这张图');
    await expect(messages.locator('.chat-bubble-img')).toHaveAttribute('src','data:image/png;base64,'+imageData);
    await expect(page.locator('#old-saved-dom')).toHaveCount(0);
    const code = messages.locator('.code-file-card');
    await code.locator('.code-card-header').click();
    await expect(code.locator('.code-card-full')).toBeVisible();
    await expect(code.locator('.code-card-full')).toContainText('line4');
    const pending = page.waitForEvent('download');
    await messages.getByTitle('下载为本地 Markdown 文件').click();
    expect((await pending).suggestedFilename()).toMatch(/\.md$/);
});

test('工作台网页链接保留查询参数，地址栏支持回车、取消与后退', async ({ page }) => {
    const url = new URL('/example?a=one&b=two&',page.url()).href;
    const next = new URL('/example?next=2',page.url()).href;
    await page.route('**/example?**', route => route.fulfill({contentType:'text/html',body:'<p>本地网页</p>'}));
    await page.route('**/api/**/stream',route => route.fulfill({contentType:'text/event-stream',
        body:'event: text_delta\ndata: '+JSON.stringify({delta:'网页 '+url+'。 [知识条目](ads-kb:42)'})+'\n\nevent: message_done\ndata: {"msg_id":"url-demo"}\n\n'}));
    await page.locator('#projectGrid .project-card').click();
    await page.evaluate(async () => (await import('/static/js/shell.js')).adsShell.openRight({tab:'chat'}));
    await page.locator('#chatInput').fill('链接');
    await page.locator('#chatSendBtn').click();
    const message = page.locator('#chatMessages .chat-msg.assistant').last();
    await expect(message.locator('.chat-kb-link')).toHaveText('知识条目');
    const link = message.locator('.chat-url-link');
    await expect(link).toHaveAttribute('href',url);
    await link.click();
    const bar = page.locator('#mainWsWebUrlInput');
    await expect(bar).toHaveValue(url);
    await bar.fill(next); await bar.press('Escape'); await expect(bar).toHaveValue(url);
    await bar.fill(next); await bar.press('Enter'); await expect(page.locator('#mainWsWebFrame')).toHaveAttribute('src',next);
    await page.locator('#mainWsWebBack').click(); await expect(bar).toHaveValue(url);
});

test('模型选择卡按原名过滤与提交，页面不依赖内联事件属性', async ({ page }) => {
    const name = "demo's & model";
    let chosen;
    const list = [name, 'alpha', 'beta', 'gamma', 'delta', 'epsilon', 'last'];
    await page.route('**/api/commands/model', async route => {
        const args = route.request().postDataJSON().args;
        if (args) { chosen = args; return route.fulfill({json:{success:true}}); }
        return route.fulfill({json:{success:true,data:{type:'model_selector',models:list,current_model:'alpha'}}});
    });
    await page.evaluate(async () => (await import('/static/js/chat-panel.js')).toggleChatFullscreen(true));
    await page.locator('#chatInput').fill('/model'); await page.locator('#chatInput').press('Enter');
    const card = page.locator('.chat-model-selector-card');
    await card.locator('.model-card-filter').fill('demo');
    await expect(card.locator('.model-select-chip:visible')).toHaveCount(1);
    await card.locator('.model-select-chip:visible').click();
    await expect.poll(()=>chosen).toBe(name);
    await expect(card.locator('.model-card-current-badge')).toHaveText(name);
});


test('深链接加载按内容标记的模块，每个共享模块只执行一次', async ({ page }) => {
    const loaded = [], errors = [];
    page.on('response', response => {
        const url = new URL(response.url());
        if (url.pathname.startsWith('/static/') && /\.(?:m?js)$/.test(url.pathname)) {
            loaded.push({path:url.pathname, version:url.searchParams.get('v'), status:response.status()});
        }
    });
    page.on('pageerror', error => errors.push(error.message));
    await page.goto('/app/projects/smoke-p');
    await expect(page.getByText('离线示例项目', {exact:true}).first()).toBeVisible();
    expect(loaded.length).toBeGreaterThan(35);
    for (const asset of loaded) {
        expect(asset.status, asset.path).toBe(200);
        expect(asset.version, asset.path).toMatch(/^[0-9a-f]{16}$/);
    }
    const states = loaded.filter(asset => asset.path === '/static/js/state.js');
    expect(states).toHaveLength(1);
    expect(errors).toEqual([]);
});


test('各功能样式通过独立版本链接加载，保留主题、弹窗和抽屉的层叠顺序', async ({ page }) => {
    const sheets = await page.evaluate(() => [...document.styleSheets]
        .filter(sheet => sheet.href?.includes('/static/css/'))
        .map(sheet => ({ file: new URL(sheet.href).pathname.split('/').pop(),
                          version: new URL(sheet.href).searchParams.get('v'), rules: sheet.cssRules.length })));
    const names = sheets.map(s => s.file);
    expect(names[0]).toBe('theme.css');
    expect(names.indexOf('drawer.css')).toBeGreaterThan(names.indexOf('workspace.css'));
    expect(names.indexOf('timeline.css')).toBeGreaterThan(names.indexOf('drawer.css'));
    expect(sheets.every(sheet => /^[0-9a-f]{16}$/.test(sheet.version) && sheet.rules > 0)).toBe(true);
    await page.evaluate(() => document.documentElement.dataset.theme = 'light');
    const theme = await page.evaluate(() => getComputedStyle(document.documentElement).getPropertyValue('--bg').trim());
    expect(theme).not.toBe('#0f1117');
    await expect(page.locator('#createProjectModal')).toHaveCSS('pointer-events', 'none');
});
