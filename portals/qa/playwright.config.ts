import path from 'node:path'
import { defineConfig, devices } from '@playwright/test'

const outputDir = process.env.OTC_QA_OUTPUT_DIR
  ? path.resolve(process.env.OTC_QA_OUTPUT_DIR)
  : path.resolve('.artifacts/test-results')

export default defineConfig({
  testDir: './tests',
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: 30_000,
  expect: { timeout: 7_500 },
  forbidOnly: true,
  outputDir,
  reporter: [['line']],
  use: {
    ...devices['Desktop Chrome'],
    actionTimeout: 7_500,
    navigationTimeout: 15_000,
    screenshot: 'off',
    trace: 'off',
    video: 'off',
  },
  projects: [
    {
      name: 'admin-chromium',
      testMatch: /admin\.spec\.ts/,
      use: { baseURL: process.env.OTC_ADMIN_QA_ORIGIN ?? 'http://127.0.0.1:4173' },
    },
    {
      name: 'client-chromium',
      testMatch: /client(-trading)?\.spec\.ts/,
      use: { baseURL: process.env.OTC_CLIENT_QA_ORIGIN ?? 'http://127.0.0.1:4174' },
    },
  ],
})
