import { test, expect } from '@playwright/test';

const path = 'works/trial/video/片段01.mp4';
const ticket = {id:'TK-000001', project_id:'smoke-p', status:'director_clip_trial_ready',
    title:'审片回归', logs:[], artifacts:[], output_files:[path]};
const clip = {type:'confirm_video_gate', gate:'clip', title:'复核已有试片', _state:'pending',
    ticket_id:ticket.id, project_id:ticket.project_id, work_slug:'trial', preview_paths:[path], _message_id:'msg-1'};
const recovered = {...clip, reconcile_jobs:['AIGEN-example'], reuse_source:'TK-source', can_finish_trial:false};
const gateView = page => page.locator('#drawerSectionPendingGate');
async function openDrawer(page, initial, current) {
    const posts = [];
    await page.route(url => url.pathname === '/api/projects/smoke-p/tickets/TK-000001', r => r.fulfill({
        json:{...ticket, pending_gate:new URL(r.request().url()).searchParams.has('readonly') ? current() : initial},
    }));
    await page.route('**/api/tickets/*/video-gate', async r => {
        posts.push(r.request().postDataJSON());
        await r.fulfill({json:{ok:true}});
    });
    await page.addInitScript(() => localStorage.setItem('ads.chat.fullscreen','0'));
    await page.goto('/app');
    await page.locator('#projectGrid .project-open').first().click();
    await page.locator('#col-pending .ticket-card').click();
    await expect(gateView(page)).toBeVisible();
    return posts;
}

test('精简卡的确认只加载当前卡；旧任务核查可退出，空白不能提交，双击只写一次', async ({page}) => {
    const posts = await openDrawer(page, clip, () => recovered);
    const card = gateView(page);
    await card.getByRole('button',{name:'✅ 确认，继续'}).click();
    await card.getByRole('button',{name:'核查旧任务（1）'}).click();
    const note = card.getByLabel('供应商核查依据');
    const submit = card.getByRole('button',{name:'确认试片并同意补做缺片'});
    await expect(card).toContainText('AIGEN-example');
    await note.fill('   ');
    await expect(submit).toBeDisabled();
    await card.getByRole('button',{name:'返回试片，保留待审'}).click();
    await expect(card.locator('video')).toBeVisible();
    expect(posts).toHaveLength(0);
    await card.getByRole('button',{name:'核查旧任务（1）'}).click();
    await note.fill(' 离线测试样例 ');
    await submit.evaluate(button => { button.click(); button.click(); });
    await expect.poll(() => posts.length).toBe(1);
    expect(posts[0]).toEqual({action:'confirm',reason:'',recovery_note:'离线测试样例',message_id:'msg-1',work_slug:'trial',preview_paths:[path]});
});

test('只有预览或核查中更换了确认卡，旧点击和输入都不会批准新卡', async ({page}) => {
    let current = recovered;
    const posts = await openDrawer(page, null, () => current);
    const card = gateView(page);
    await card.getByRole('button',{name:'读取当前确认卡'}).click();
    await card.getByRole('button',{name:'核查旧任务（1）'}).click();
    await card.getByLabel('供应商核查依据').fill('旧卡的离线依据');
    current = {...recovered, _message_id:'msg-2', reconcile_jobs:['AIGEN-next']};
    await card.getByRole('button',{name:'确认试片并同意补做缺片'}).click();
    await expect(card.locator('.chat-action-card')).toHaveAttribute('data-message-id','msg-2');
    await card.getByRole('button',{name:'核查旧任务（1）'}).click();
    await expect(card.getByLabel('供应商核查依据')).toHaveValue('');
    await expect(card).toContainText('AIGEN-next');
    expect(posts).toHaveLength(0);
});

test('项目会话中的旧卡也校验当前待审节点，读取失败不提交', async ({page}) => {
    const posts = await openDrawer(page, recovered, () => recovered);
    await page.evaluate(async action => {
        const {appendChatBubble} = await import('/static/js/chat-compose.js');
        const host = document.createElement('div');
        host.id = 'history-card-fixture';
        document.querySelector('#drawerBody').prepend(host);
        appendChatBubble('assistant', action.title, null, action, [], [], [], host);
    }, {...clip, _message_id:'old-msg'});
    const card = page.locator('#history-card-fixture');
    await card.getByRole('button',{name:'✅ 确认，继续'}).click();
    await expect(card.locator('.chat-action-card')).toHaveAttribute('data-message-id','msg-1');
    await page.route('**/*readonly=true', r => r.fulfill({status:503,json:{detail:'工单暂不可读'}}));
    await card.getByRole('button',{name:'核查旧任务（1）'}).click();
    await expect(page.getByText('工单暂不可读',{exact:true}).first()).toBeVisible();
    await expect(card.getByLabel('供应商核查依据')).toBeHidden();
    expect(posts).toHaveLength(0);
});

for (const finish of [true, false]) {
    test(finish ? '试片测试仍能选择验收并结束' : '普通确认卡无需填写旧任务核查', async ({page}) => {
        const current = {...clip, can_finish_trial:finish};
        const posts = await openDrawer(page, clip, () => current);
        const card = gateView(page);
        await card.getByRole('button',{name:'✅ 确认，继续'}).click();
        if (finish) {
            expect(posts).toHaveLength(0);
            await card.getByRole('button',{name:'验收试片并结束测试'}).click();
        }
        await expect.poll(() => posts.length).toBe(1);
        expect(posts[0].action).toBe(finish ? 'finish_trial' : 'confirm');
        expect(posts[0].recovery_note).toBe('');
    });
}
