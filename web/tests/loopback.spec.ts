// The same app, served by the real `trueredact ui`. Set PYTHON to the one of a fresh
// environment to test an installed wheel with the frontend inside it.
import { expect, test } from '@playwright/test'
import { spawn, type ChildProcess } from 'node:child_process'
import { createInterface } from 'node:readline'
import { checked, choose, drop, heading, pdf, primary, view } from './helpers'
import { python } from './setup'

let server: ChildProcess
let address: string

test.beforeAll(async () => {
  // -P keeps the folder of this test out of the places where Python looks for modules.
  const args = ['-P', '-m', 'trueredact.cli', 'ui', '--no-browser', '--max-file-size-mb', '1']
  server = spawn(python(), args, { stdio: ['ignore', 'pipe', 'inherit'] })
  for await (const line of createInterface({ input: server.stdout! })) {
    const found = /http:\/\/127\.0\.0\.1:\d+\/\?t=\S+/.exec(line)
    if (found) {
      address = found[0]
      break
    }
  }
  expect(address, 'trueredact ui printed no address').toBeTruthy()
})
test.afterAll(() => server.kill())

test('the same app works with the program on this computer', async ({ page }) => {
  const foreign: string[] = []
  const problems: string[] = []
  page.on('request', (request) => {
    const { host, pathname } = new URL(request.url())
    const own = request.url().startsWith('blob:') || host === new URL(address).host
    if (!own || pathname.includes('/engine/')) foreign.push(request.url())
  })
  page.on('console', (message) => {
    if (message.type() === 'error') problems.push(message.text())
  })
  page.on('pageerror', (error) => problems.push(String(error)))
  await page.goto(address)
  await choose(page, 'public/example.pdf')
  await expect(heading(page)).toHaveText('6 hidden words can still be read')
  await expect(page.locator('.page img')).toBeVisible()
  const download = page.waitForEvent('download')
  await primary(page).click()
  expect((await download).suggestedFilename()).toBe('example-fixed.pdf')
  await expect(page.locator('.close-up img')).toHaveCount(2)
  // The browser engine and the offline copy belong to the website only.
  expect(foreign).toEqual([])
  expect(
    await page.evaluate(async () => (await navigator.serviceWorker.getRegistrations()).length),
  ).toBe(0)
  expect(problems).toEqual([])
})

test('a file the program cannot check gets its own words', async ({ page }) => {
  await page.goto(address)
  await choose(page, pdf('encrypted'))
  await expect(heading(page)).toHaveText('This PDF has a password')
  await page.goto(address)
  await page.locator('input[type=file]').setInputFiles({
    name: 'large.pdf',
    mimeType: 'application/pdf',
    buffer: Buffer.alloc(20 * 1024 * 1024, '%PDF-'),
  })
  await expect(heading(page)).toHaveText('This file is too large to check here')
})

test('a newer file always replaces the one that is being checked', async ({ page }) => {
  await page.goto(address)
  for (let round = 0; round < 5; round++) {
    await choose(page, pdf('ten_pages'))
    await expect(view(page, 'checking')).toBeVisible()
    await drop(page, 'public/example.pdf')
    await expect(heading(page)).toHaveText('6 hidden words can still be read')
  }
})

test('cancel leads back to the start and the next file works', async ({ page }) => {
  await page.goto(address)
  await choose(page, pdf('ten_pages'))
  await page.getByRole('button', { name: 'Cancel' }).click()
  await expect(view(page, 'start')).toBeVisible({ timeout: 1000 })
  await checked(page, 'public/example.pdf')
  await expect(heading(page)).toHaveText('6 hidden words can still be read')
})

test('quit closes the program', async ({ page }) => {
  await page.goto(address)
  const closed = new Promise((resolve) => server.once('exit', resolve))
  await page.getByRole('button', { name: 'Quit TrueRedact' }).click()
  await expect(page.getByText('TrueRedact is closed.')).toBeVisible()
  expect(await closed).toBe(0)
})
