import { expect, test } from '@playwright/test';

const batch = [
    { tool: 'Bash', args_hint: 'git status', result: 'clean tree' },
    { tool: 'functions.exec_command', args_hint: 'npm test', result: '{"exit_code":2,"stderr":"test failed"}' },
    { tool: 'apply_patch', args_hint: 'src/game.ts', result: 'updated' },
    { tool: 'mcp__ads__get_ticket_status', args_hint: 'TK-1' },
];

test.beforeEach(async ({ page }) => {
    await page.addInitScript(() => localStorage.setItem('ads.chat.fullscreen', '1'));
    await page.goto('/app', { waitUntil: 'domcontentloaded' });
});

test('历史记录按连续活动收起，展开后可看命令输出并保留文字先后', async ({ page }) => {
    await page.evaluate(async steps => {
        const { appendChatBubble } = await import('/static/js/chat-compose.js');
        const events = steps.map(step => ({ type: 'tool', ...step }));
        events.push({ type: 'thinking', text: '下一步核对文件' }, { type: 'tool', tool: 'read_file', args_hint: 'README.md' });
        appendChatBubble('assistant', '已执行', null, null, [], [], [{ round: 1, events }]);
    }, batch);
    const panel = page.locator('.crp-rounds-panel').last();
    const header = panel.getByRole('button', { name: /思考与执行.*1 轮 · 5 步/ });
    await expect(header).toHaveAttribute('aria-expanded', 'false');
    await expect(panel.locator('.crp-rounds-body')).toBeHidden();
    await header.focus();
    await page.keyboard.press('Enter');
    await expect(header).toHaveAttribute('aria-expanded', 'true');
    const round = panel.getByRole('button', { name: /第 1 轮/ });
    await round.click();
    await expect(round).toHaveAttribute('aria-expanded', 'false');
    await expect(panel.locator('.crp-round-body')).toBeHidden();
    await round.click();
    await expect(round).toHaveAttribute('aria-expanded', 'true');
    const groups = panel.locator('.chat-activity-group');
    await expect(groups).toHaveCount(2);
    await expect(groups.nth(0).locator('summary')).toContainText('运行了命令 ×2 · 编辑了文件 · 调用了工具');
    await expect(groups.nth(0).locator('summary')).toContainText('1 失败');
    await expect(groups.nth(1).locator('summary')).toContainText('读取了文件');
    const order = await panel.locator('.crp-round-body').evaluate(el => [...el.children].map(node => node.className.split(' ')[0]));
    expect(order).toEqual(['chat-activity-group', 'crp-round-thinking', 'chat-activity-group']);
    await expect(groups.nth(0).getByText('git status', { exact: true })).toBeHidden();
    await groups.nth(0).locator('summary').focus();
    await page.keyboard.press('Enter');
    await expect(groups.nth(0).getByText('src/game.ts', { exact: true })).toBeVisible();
    const result = groups.nth(0).getByRole('button', { name: '查看工具结果' }).first();
    await expect(groups.nth(0).getByText('clean tree', { exact: true })).toBeHidden();
    await result.click();
    await expect(result).toHaveAttribute('aria-expanded', 'true');
    await expect(groups.nth(0).getByText('clean tree', { exact: true })).toBeVisible();
});

test('流式活动按任务 ID 接收同名工具结果，失败单独标记', async ({ page }) => {
    const event = (name, data) => `event: ${name}\ndata: ${JSON.stringify(data)}\n\n`;
    await page.route('**/api/chat/stream', route => route.fulfill({ contentType: 'text/event-stream', body: [
        event('round_start', { round: 1 }),
        event('tool_start', { tool: 'Bash', task_id: 'first', input: { command: 'git status' } }),
        event('tool_start', { tool: 'Bash', task_id: 'second', input: { command: 'npm test' } }),
        event('tool_start', { tool: 'Edit', input: { file_path: 'src/game.ts' } }),
        event('tool_done', { tool: 'Bash', task_id: 'first', result: 'clean tree' }),
        event('tool_done', { tool: 'Bash', task_id: 'second', result: '{"exit_code":2}' }),
        event('text_delta', { delta: '已检查' }),
        event('message_done', { reply: '已检查' }),
    ].join('') }));
    await page.locator('#chatInput').fill('检查活动分组');
    await page.locator('#chatInput').press('Enter');
    await expect(page.getByText('已检查', { exact: true })).toBeVisible();
    const panel = page.locator('.crp-rounds-panel').last();
    const header = panel.getByRole('button', { name: /思考与执行.*1 轮 · 3 步/ });
    await expect(header).toHaveAttribute('aria-expanded', 'false');
    await header.click();
    await expect(panel.getByRole('button', { name: /第 1 轮/ })).toHaveAttribute('aria-expanded', 'true');
    const group = panel.locator('.chat-activity-group');
    await expect(group.locator('summary')).toContainText('1 失败 · 1 未确认');
    await group.locator('summary').click();
    await expect(group.locator('[data-task-id="first"]')).toHaveClass(/ctp-step-done/);
    await expect(group.locator('[data-task-id="second"]')).toHaveClass(/ctp-step-error/);
    await expect(group.getByText('未收到结果', { exact: true })).toBeVisible();
});
