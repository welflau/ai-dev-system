import {test,expect} from '@playwright/test';

test('测试 Light AI 不启动工单；手动继续只提交一次',async({page})=>{
    let healthy=false,resumed=0,checks=0;
    await page.route('**/tickets/TK-000001',async r=>{
        const resp=await r.fetch(),t=await resp.json();
        await r.fulfill({json:{...t,status:resumed?'director_clip_trial_done':'blocked',
            provider_pause:resumed?null:{pause_id:'pause-1',stage:'director_batch_gen_in_progress',message:'Light AI 拒绝凭据',can_resume:true}}});
    });
    await page.route('**/lightai-pause/check?*',r=>{++checks;return r.fulfill({json:{status:healthy?'ok':'error',message:healthy?'已连接':'HTTP 401'}})});
    await page.route('**/lightai-pause/resume?*',async r=>{
        expect(r.request().method()).toBe('POST');
        expect(new URL(r.request().url()).searchParams.get('pause_id')).toBe('pause-1');
        ++resumed;await r.fulfill({json:{new_status:'director_clip_trial_done',message:'已恢复'}});
    });
    await page.addInitScript(()=>localStorage.setItem('ads.chat.fullscreen','0'));
    await page.goto('/app');
    await page.locator('#projectGrid .project-open').first().click();
    await page.locator('[data-tab="board"]').first().click();
    await page.locator('#col-pending .ticket-card').first().click();
    const card=page.locator('#drawerSectionBlocked');
    const start=card.getByRole('button',{name:'继续工作流'}),check=card.getByRole('button',{name:'测试连接'});
    await expect(start).toBeDisabled();
    await check.click();await expect(card.getByRole('status')).toContainText('401');
    await expect(start).toBeDisabled();
    healthy=true;
    await check.click();await expect(start).toBeEnabled();expect(resumed).toBe(0);expect(checks).toBe(2);
    await start.click();await expect(card).toHaveCount(0);expect(resumed).toBe(1);
});
