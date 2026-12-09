import { test, expect } from '@playwright/test';

function info(session, title) {
    return {
        session_id: session, title, model: 'demo-model', transport: 'openai',
        context: { messages: 3, turns: 2, last_input_tokens: 880 },
        usage: {
            turn: { calls: 1, input_tokens: 880, output_tokens: 120 },
            session: { calls: 2, input_tokens: 12100, output_tokens: 205, estimated_cost_usd: null },
            recent_outputs: [85, 120],
        },
        media: [{ id: 'video-1', kind: 'video', engine: 'kling', status: 'running' }],
    };
}

test('会话信息随新会话切换；迟到的统计不会覆盖当前会话', async ({ page }) => {
    await page.addInitScript(() => localStorage.setItem('ads.chat.fullscreen', '1'));
    await page.route('**/api/chat/sessions', route => route.request().method() === 'POST'
        ? route.fulfill({ json: { id: 'new' } }) : route.fallback());
    await page.route('**/api/chat/sessions?*', route => route.fulfill({ json: {
        sessions: [{ id: 'old', title: '原会话', message_count: 3 }],
    } }));
    let releaseOld;
    const delayed = new Promise(resolve => { releaseOld = resolve; });
    await page.route('**/api/chat/sessions/old/info', async route => {
        await delayed;
        await route.fulfill({ json: info('old', '不应显示的旧会话') });
    });
    await page.route('**/api/chat/sessions/new/info', route => route.fulfill({ json: info('new', '当前会话') }));
    await page.goto('/app', { waitUntil: 'domcontentloaded' });
    await expect(page.locator('#chatPanelSessionTitle')).toHaveText('原会话');
    const toggle = page.getByRole('button', { name: '会话信息', exact: true });
    const panel = page.getByRole('complementary', { name: '会话信息' });
    await toggle.click();
    await expect(panel).toContainText('正在读取会话信息');
    await expect(toggle).toHaveAttribute('aria-expanded', 'true');
    await page.locator('#newChatBtn').click();
    await expect(panel).toContainText('当前会话');
    releaseOld();
    await expect(panel).not.toContainText('不应显示的旧会话');
    await expect(panel).toContainText('视频 · kling');
    await expect(panel).toContainText('12,100');
    await expect(panel).toContainText('无法计算占用比例');

    const panelBox = await panel.boundingBox();
    const chatBox = await page.locator('#chatPanelBody').boundingBox();
    expect(chatBox.x + chatBox.width).toBeLessThanOrEqual(panelBox.x + 1);
    await page.setViewportSize({ width: 390, height: 780 });
    const narrow = await panel.boundingBox();
    expect(narrow.x).toBeGreaterThanOrEqual(0);
    expect(narrow.x + narrow.width).toBeLessThanOrEqual(391);
    await panel.getByRole('button', { name: '关闭会话信息' }).focus();
    await page.keyboard.press('Escape');
    await expect(panel).toBeHidden();
    await expect(toggle).toBeFocused();
});

test('项目右侧工作台显示本项目会话，切到工单对话时收起入口', async ({ page }) => {
    await page.addInitScript(() => {
        localStorage.setItem('ads.chat.fullscreen', '0');
        localStorage.setItem('ads.chat.lastProjectId', 'smoke-p');
        localStorage.setItem('ads.chat.lastSessionId', 'project-chat');
    });
    await page.route('**/api/projects/smoke-p/chat/sessions?*', route => route.fulfill({
        json: { sessions: [{ id: 'project-chat', title: '项目会话示例', message_count: 3 }] },
    }));
    await page.route('**/api/projects/smoke-p/chat/sessions/project-chat/info', route => route.fulfill({
        json: { ...info('project-chat', '项目会话示例'), directory: 'F:/ADS/Demo' },
    }));
    await page.goto('/app', { waitUntil: 'domcontentloaded' });
    const toggle = page.getByRole('button', { name: '会话信息', exact: true });
    const panel = page.getByRole('complementary', { name: '会话信息' });
    await expect(page.locator('.right-workbench #chatSessionInfoBtn')).toBeVisible();
    await toggle.click();
    await expect(panel).toContainText('F:/ADS/Demo');
    await page.locator('#chatModeJob').click();
    await expect(panel).toBeHidden();
    await expect(toggle).toBeHidden();
    await page.locator('#chatModeGlobal').click();
    await expect(toggle).toHaveAttribute('aria-expanded', 'false');
});
