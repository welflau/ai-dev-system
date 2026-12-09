import { defineConfig } from '@playwright/test';

const baseURL = 'http://127.0.0.1:' + (process.env.ADS_SMOKE_PORT || 4179);
export default defineConfig({
    testDir: './smoke',
    use: { baseURL, headless: true, viewport: { width: 1440, height: 900 } },
    webServer: { command: 'node fixture-server.mjs', url: baseURL + '/app' },
});
