import { defineConfig } from '@playwright/test'
import base from './playwright.config'

export default defineConfig({
  ...base,
  testMatch: '**/tour.ts',
  timeout: 210000,
  use: { ...base.use, viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1, screenshot: 'off' },
})
