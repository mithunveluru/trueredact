import { defineConfig, devices } from '@playwright/test'

const PORT = 4180
// Set to test a site that is already online, such as the deployed one.
const live = process.env.TRUEREDACT_URL

const phone = { viewport: { width: 360, height: 740 }, hasTouch: true }
const desktop = { viewport: { width: 1280, height: 860 } }
// Things that are the same at each size run once per browser.
const ONCE = /(parity|loopback)\.spec/
const CHROMIUM_ONLY = /measure\.spec/

export default defineConfig({
  testDir: 'tests',
  globalSetup: './tests/setup.ts',
  fullyParallel: false,
  workers: Number(process.env.WORKERS ?? 3),
  forbidOnly: !!process.env.CI,
  retries: 0,
  timeout: 300_000,
  // How long the engine may take to start on a busy machine. Promises about speed are
  // checked with their own numbers.
  expect: { timeout: 120_000 },
  reporter: [['list']],
  use: {
    baseURL: live ?? `http://127.0.0.1:${PORT}/trueredact/`,
    acceptDownloads: true,
    locale: 'en-US',
    // A service worker hides requests from page.route. path.spec.ts turns it on.
    serviceWorkers: 'block',
  },
  projects: [
    {
      name: 'chromium',
      use: { ...devices['Desktop Chrome'], ...desktop },
      testIgnore: CHROMIUM_ONLY,
    },
    {
      name: 'chromium-phone',
      use: { ...devices['Pixel 7'], ...phone },
      testIgnore: [ONCE, CHROMIUM_ONLY],
    },
    {
      name: 'firefox',
      use: { ...devices['Desktop Firefox'], ...desktop },
      testIgnore: CHROMIUM_ONLY,
    },
    {
      name: 'firefox-phone',
      use: { ...devices['Desktop Firefox'], ...phone },
      testIgnore: [ONCE, CHROMIUM_ONLY],
    },
    {
      name: 'webkit',
      use: { ...devices['Desktop Safari'], ...desktop },
      testIgnore: CHROMIUM_ONLY,
    },
    {
      name: 'webkit-phone',
      use: { ...devices['iPhone 15'], viewport: phone.viewport },
      testIgnore: [ONCE, CHROMIUM_ONLY],
    },
    {
      name: 'measure',
      use: { ...devices['Desktop Chrome'], ...desktop },
      testMatch: CHROMIUM_ONLY,
    },
  ],
  webServer: live
    ? undefined
    : {
        command: `node tests/serve.mjs ${PORT}`,
        url: `http://127.0.0.1:${PORT}/trueredact/`,
        reuseExistingServer: !process.env.CI,
      },
})
