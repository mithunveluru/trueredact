// The same app, served by the real `trueredact ui`. Set PYTHON to the one of a fresh
// environment to test an installed wheel with the frontend inside it.
import { expect, test } from '@playwright/test'
import { spawn, type ChildProcess } from 'node:child_process'
import { createInterface } from 'node:readline'
import { answerTime, checked, choose, drop, heading, pdf, primary, view } from './helpers'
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
  const calls: string[] = []
  page.on('request', (request) => {
    const call = /api\/(open|cancel).*/.exec(request.url())
    if (call) calls.push(call[0])
  })
  await page.goto(address)
  await choose(page, pdf('ten_pages'))
  await page.getByRole('button', { name: 'Cancel' }).click()
  await expect(view(page, 'start')).toBeVisible({ timeout: 1000 })
  await checked(page, 'public/example.pdf')
  await expect(heading(page)).toHaveText('6 hidden words can still be read')
  // A cancel names its file, so it cannot stop the next one.
  expect(calls.sort()).toEqual(['api/cancel?file=1', 'api/open?file=1', 'api/open?file=2'])
})

test('a fixed copy shows how far it is and can be cancelled', async ({ page }) => {
  await page.goto(address)
  await checked(page, pdf('sixty_pages'))
  const bar = page.getByRole('progressbar')
  await primary(page).click()
  await expect.poll(async () => Number(await bar.getAttribute('aria-valuenow'))).toBeGreaterThan(5)
  const time = answerTime(page, 'main[data-view=result]:not(:has([role=progressbar]))')
  await page.getByRole('button', { name: 'Cancel' }).click()
  const ms = await time
  console.log(`cancel of a fix answered in ${Math.round(ms)} ms`)
  expect(ms).toBeLessThan(1000)
  // The program opens the file again, so pages and a second try work.
  await page.getByRole('button', { name: 'Next page' }).click()
  await expect(page.locator('.page img')).toBeVisible()
  const download = page.waitForEvent('download')
  await primary(page).click()
  await download
  await expect(view(page, 'fixed')).toBeVisible()
})

test('a page that is too heavy says so here too', async ({ page }) => {
  await page.goto(address)
  await checked(page, pdf('heavy'))
  await page.getByRole('button', { name: 'Next page' }).click()
  await expect(page.getByText('There is too much on this page to show it.')).toBeVisible()
})

test('the pages to read speak about the program, not about the website', async ({ page }) => {
  const problems: string[] = []
  page.on('console', (message) => {
    if (message.type() === 'error') problems.push(message.text())
  })
  await page.goto(address)
  await page.getByRole('link', { name: 'Privacy' }).click()
  const info = page.locator('main[data-info]')
  await expect(info).toContainText('The check runs in the TrueRedact program on this computer.')
  await expect(info).not.toContainText('inside your browser')
  await expect(info).not.toContainText('GitHub')
  await page.getByRole('link', { name: 'What this check cannot do' }).click()
  await expect(page.getByText('Up to 1 MB and 500 pages.')).toBeVisible()
  await page.getByRole('link', { name: 'Back to the checker' }).click()
  await checked(page, 'public/example.pdf')
  await page.reload()
  await expect(view(page, 'start')).toBeVisible()
  expect(problems).toEqual([])
})

test('closing the page closes the file', async ({ page, request }) => {
  await page.goto(address)
  const token = await page.locator('meta[name="trueredact-token"]').getAttribute('content')
  await checked(page, 'public/example.pdf')
  const ask = async () =>
    (
      await request.get(new URL('api/result', address).href, {
        headers: { 'X-TrueRedact-Token': token! },
      })
    ).status()
  expect(await ask()).toBe(200)
  await page.goto('about:blank')
  await expect.poll(ask, { timeout: 5000 }).toBe(409)
})

test('a page the browser brings back checks its file again', async ({ page }) => {
  await page.goto(address)
  await checked(page, 'public/example.pdf')
  // Browsers under test do not keep pages, so they are told what a kept page is told.
  const tell = (name: string) =>
    page.evaluate(
      (type) => window.dispatchEvent(new PageTransitionEvent(type, { persisted: true })),
      name,
    )
  const closed = page.waitForResponse(/api\/cancel/)
  await tell('pagehide')
  await closed
  await tell('pageshow')
  await expect(view(page, 'checking')).toBeVisible()
  await expect(heading(page)).toHaveText('6 hidden words can still be read')
  await primary(page).click()
  await expect(view(page, 'fixed')).toBeVisible()
})

test('the licences come with the program', async ({ page }) => {
  await page.goto(address)
  await page.getByRole('link', { name: 'Licences' }).click()
  await expect(page.getByText('THIRD PARTY NOTICES FOR TRUEREDACT')).toBeVisible()
})

test('quit closes the program', async ({ page }) => {
  await page.goto(address)
  const closed = new Promise((resolve) => server.once('exit', resolve))
  await page.getByRole('button', { name: 'Quit TrueRedact' }).click()
  await expect(page.getByText('TrueRedact is closed.')).toBeVisible()
  expect(await closed).toBe(0)
})
