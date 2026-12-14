import { test, expect } from '@playwright/test';

async function openChat(page) {
    await page.addInitScript(() => localStorage.setItem('ads.chat.fullscreen', '1'));
    const entries = [['long', '长会话', 20], ['short', '短会话', 2], ['split', '分屏会话', 6]];
    await page.route(/\/api\/chat\/sessions(?:\?.*)?$/, route => route.fulfill({ json: {
        sessions: entries.map(([id, title, count]) => ({ id, title, message_count: count * 2 })),
    } }));
    for (const [id, title, count] of entries) {
        await page.route(`**/api/chat/sessions/${id}/messages`, route => route.fulfill({ json: {
            messages: Array.from({ length: count }, (_, index) => [
                { role: 'user', content: `${title}提问 ${index + 1}` },
                { role: 'assistant', content: `${title}回复 ${index + 1}\n\n${'这里是用于检查滚动位置的长回复。'.repeat(90)}` },
            ]).flat(),
        } }));
    }
    await page.goto('/app', { waitUntil: 'domcontentloaded' });
    await expect(page.locator('#chatPanelSessionTitle')).toHaveText('长会话');
}

function railIn(container) {
    return container.getByRole('navigation', { name: '问答快捷导航' });
}

async function expectAtTurn(messages, index) {
    await expect.poll(() => messages.evaluate((element, turn) => {
        const question = element.querySelectorAll('.chat-msg.user')[turn];
        return Math.round(question.getBoundingClientRect().top - element.getBoundingClientRect().top);
    }, index)).toBe(12);
}

test('长会话可预览、跳转和用键盘定位，切换到短会话时隐藏导航', async ({ page }) => {
    await openChat(page);
    const rail = railIn(page);
    const markers = rail.getByRole('button');
    const preview = rail.locator('..').locator('.chat-turn-preview');
    const messages = page.locator('#chatMessages');
    await expect(markers).toHaveCount(20);
    await expect.poll(() => messages.evaluate(el => el.scrollHeight - el.scrollTop - el.clientHeight)).toBeLessThanOrEqual(2);
    await markers.nth(7).hover();
    await expect(preview).toContainText('长会话提问 8');
    await expect(preview).toContainText('长会话回复 8');
    await expect(preview).toContainText('8 / 20');
    const railBounds = await rail.boundingBox();
    const previewBounds = await preview.boundingBox();
    const markerBounds = await markers.nth(7).boundingBox();
    const markerY = markerBounds.y + markerBounds.height / 2;
    const gapX = (railBounds.x + railBounds.width + previewBounds.x) / 2;
    await page.mouse.move(gapX, markerY, { steps: 8 });
    await expect(preview).toBeVisible();
    await page.mouse.move(previewBounds.x + 60, markerY, { steps: 8 });
    await expect(preview).toContainText('长会话提问 8');
    await page.mouse.move(0, 0);
    await expect(preview).toBeHidden();
    await markers.nth(7).hover();
    await preview.click();
    await expectAtTurn(messages, 7);
    await expect(markers.nth(7)).toHaveAttribute('aria-current', 'step');
    await expect(preview).toBeHidden();
    await markers.nth(7).click();
    await expectAtTurn(messages, 7);
    await expect(markers.nth(7)).toHaveAttribute('aria-current', 'step');

    await page.mouse.move(0, 0);
    await page.keyboard.press('ArrowDown');
    await expect(markers.nth(8)).toBeFocused();
    await expect(preview).toContainText('9 / 20');
    await page.keyboard.press('Enter');
    await expectAtTurn(messages, 8);
    await page.keyboard.press('Escape');
    await expect(preview).toBeHidden();
    await messages.evaluate(el => { el.scrollTop = el.scrollHeight; });
    await expect(markers.last()).toHaveAttribute('aria-current', 'step');

    await page.locator('#chatHistoryBtn').click();
    await page.locator('#chatHistoryList .chat-history-item').filter({ hasText: '短会话' }).click();
    await expect(messages.getByText('短会话提问 2', { exact: true })).toBeVisible();
    await expect(rail).toBeHidden();
    await page.locator('#chatHistoryBtn').click();
    await page.locator('#chatHistoryList .chat-history-item').filter({ hasText: '长会话' }).click();
    await expect(markers).toHaveCount(20);
    await markers.nth(7).hover();
    await expect(preview).toContainText('长会话提问 8');
});

test('分屏导航只滚动所属聊天区', async ({ page }) => {
    await openChat(page);
    await page.locator('#chatSplitBtn').click();
    const panes = page.locator('.chat-split-pane');
    await expect(panes).toHaveCount(2);
    const [left, right] = [panes.first(), panes.last()];
    const leftRail = railIn(left);
    const rightRail = railIn(right);
    await right.getByTitle('历史对话').click();
    await page.locator('#splitHistoryPicker .chat-history-item').filter({ hasText: '分屏会话' }).click();
    await expect(leftRail.getByRole('button')).toHaveCount(20);
    await expect(rightRail.getByRole('button')).toHaveCount(6);
    const scrollBefore = await left.locator('.chat-messages').evaluate(el => el.scrollTop);
    await rightRail.getByRole('button').nth(1).hover();
    const preview = right.locator('.chat-turn-preview');
    await expect(preview).toContainText('分屏会话提问 2');
    await preview.click();
    await expectAtTurn(right.locator('.chat-messages'), 1);
    expect(await left.locator('.chat-messages').evaluate(el => el.scrollTop)).toBe(scrollBefore);
});
