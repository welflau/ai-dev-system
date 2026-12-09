import { expect, test } from '@playwright/test';

async function checkWidth(panel, expected) {
    await expect.poll(async () => Math.abs((await panel.boundingBox()).width - expected)).toBeLessThanOrEqual(1);
}

async function dragTo(page, handle, targetX, onMove) {
    const edge = await handle.boundingBox();
    const y = edge.y + edge.height * 0.72;
    await page.mouse.move(edge.x + edge.width / 2, y);
    await page.mouse.down();
    await page.mouse.move(targetX, y, { steps: 5 });
    await onMove();
    await page.mouse.up();
}

test('项目库的聊天栏跟手拖动，窗口变窄时仍限制在页面的三分之二', async ({ page }) => {
    await page.setViewportSize({ width: 1560, height: 900 });
    await page.addInitScript(() => localStorage.setItem('ads.chat.fullscreen', '0'));
    await page.goto('/app', { waitUntil: 'domcontentloaded' });
    const handle = page.getByRole('separator', { name: '调整 AI 助手宽度' });
    if (!(await handle.isVisible())) await page.locator('#topbarChatToggle').click();
    await expect(handle).toBeVisible();
    const panel = page.locator('#chatPanel');
    await dragTo(page, handle, 3, () => checkWidth(panel, 1040));
    await expect(page.locator('body')).not.toHaveClass(/side-panel-resizing/);
    const library = await page.locator('#projectListPage').boundingBox();
    const chat = await panel.boundingBox();
    expect(library.x + library.width).toBeCloseTo(chat.x, 0);

    await page.setViewportSize({ width: 390, height: 780 });
    await checkWidth(panel, 260);
    await handle.press('Home');
    await checkWidth(panel, 195);
    await handle.press('End');
    await checkWidth(panel, 260);
});

test('项目工作台可拖到相同上限，并保留拖拽宽度偏好', async ({ page }) => {
    await page.setViewportSize({ width: 1560, height: 900 });
    await page.addInitScript(() => {
        localStorage.setItem('ads.chat.fullscreen', '0');
        localStorage.setItem('ads.chat.lastProjectId', 'smoke-p');
        localStorage.setItem('ads.shell.rightOpen', '1');
    });
    await page.goto('/app', { waitUntil: 'domcontentloaded' });
    const handle = page.getByRole('separator', { name: '调整右侧工作台宽度' });
    const panel = page.locator('#rightWorkbench');
    await expect(handle).toBeVisible();
    await checkWidth(panel, 520);
    await dragTo(page, handle, 3, () => checkWidth(panel, 1040));
    await expect.poll(() => page.evaluate(() => localStorage.getItem('ads.shell.rightWidth'))).toBe('1040');

    await page.setViewportSize({ width: 690, height: 780 });
    await checkWidth(panel, 460);
    const right = await panel.boundingBox();
    expect(right.x + right.width).toBeCloseTo(690, 0);
    const edge = await handle.boundingBox();
    expect(Math.abs(edge.x + edge.width / 2 - right.x)).toBeLessThanOrEqual(1);

    await page.setViewportSize({ width: 1560, height: 900 });
    await page.reload({ waitUntil: 'domcontentloaded' });
    await expect(handle).toBeVisible();
    await checkWidth(panel, 1040);
});
