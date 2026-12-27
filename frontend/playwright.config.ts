import { defineConfig } from '@playwright/test'
const baseURL = process.env.DOCLENS_E2E_URL || 'http://127.0.0.1:8171'
if (!/^http:\/\/127\.0\.0\.1:\d+$/.test(baseURL)) throw Error('Разрешён только локальный стенд')
export default defineConfig({
  testDir: 'e2e',
  fullyParallel: false,
  workers: 1,
  forbidOnly: true,
  timeout: 90000,
  reporter: 'line',
  use: {
    baseURL,
    locale: 'ru-RU',
    timezoneId: 'Europe/Moscow',
    viewport: { width: 1440, height: 900 },
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
    ...(process.env.DOCLENS_BROWSER
      ? { launchOptions: { executablePath: process.env.DOCLENS_BROWSER } }
      : {}),
  },
})
