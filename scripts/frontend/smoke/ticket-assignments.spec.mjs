import {test, expect} from '@playwright/test';

test('工单会话：异常提示、两个视图、被裁剪的接单记录与精确定位', async ({page})=>{
    const tid='TK-000001', action='skill_director_batch_gen', agent='SkillAgent', lid='LOG-dispatch';
    const t={id:tid,title:'分工测试',status:'blocked'};
    const assignment={ticket_id:tid,log_id:lid,agent,action,state:'blocked'};
    const msg={id:'call_resp',role:'assistant',type:'conversation',is_agent:true,content:'回复',agent_type:agent,
        action,assignments:[assignment],model:'fixture',duration_ms:318900,input_tokens:4,output_tokens:6};
    const ev={id:lid,is_event:true,event_type:'assign',agent_type:agent,summary:'接单开始处理',created_at:'2026-11-28T01:00:00'};
    await page.route('**/chat/tickets/conversations',r=>r.fulfill({json:{tickets:[{...t,messages:[msg]}]}}));
    await page.route('**/chat/ticket/*/conversations',r=>r.fulfill({json:{ticket:t,messages:[ev,msg]}}));
    await page.addInitScript(()=>localStorage.setItem('ads.chat.fullscreen','0'));
    await page.goto('/app');
    await page.locator('#projectGrid .project-open').first().click();
    await page.evaluate(async()=>{await (await import('/static/js/chat-sessions.js')).loadAllTicketConversations()});
    const panel=page.locator('#chatMessages .chat-thinking-panel');
    // Open the same dock and mode used by the project UI.
    if (!(await panel.isVisible())) {
        await page.locator('#col-pending .ticket-card').click();
        await page.getByRole('button',{name:'💬 AI 对话',exact:true}).click();
    }
    await page.evaluate(async()=>{await (await import('/static/js/chat-sessions.js')).loadAllTicketConversations()});
    await expect(panel.locator('.ta-step')).toContainText('批量生成视频片段');
    await panel.locator('.ta-summary').click();
    await expect(panel.locator('.ta-jump')).toBeHidden();
    await panel.locator('.ctp-header').click();
    await expect(panel.locator('.ta-alert')).toHaveText('1 阻塞');
    await panel.locator('.ctp-header').click();
    await panel.locator('.ta-summary').click();
    await panel.getByRole('button',{name:'↑ 定位接单'}).click();
    const target=page.locator('[data-log-id="LOG-dispatch"]');
    await expect(target).toBeFocused();
    await expect(target).toHaveClass(/ta-located/);
    await page.evaluate(async id=>{await (await import('/static/js/chat-sessions.js')).loadTicketConversations(id)},tid);
    await expect(panel.locator('.ta-jump')).toBeVisible();
    await expect(panel.locator('.ctp-meta')).toContainText('4→6 tokens');
    await panel.locator('.ta-jump').click();
    await expect(target).toBeFocused();
    await expect(target).toHaveCount(1);
});
