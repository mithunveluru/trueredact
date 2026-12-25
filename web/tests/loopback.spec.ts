import { expect, test } from '@playwright/test'
import { spawn, type ChildProcess } from 'node:child_process'
import { createServer, type AddressInfo } from 'node:net'
import { choose, heading, pdf, primary, view } from './helpers'
import { python } from './setup'

let server: ChildProcess
let address: string

test.beforeAll(async () => {
  const port = await new Promise<number>((resolve) => {
    const probe = createServer().listen(0, '127.0.0.1', () => {
      const { port } = probe.address() as AddressInfo
      probe.close(() => resolve(port))
    })
  })
  address = `http://127.0.0.1:${port}/`
  server = spawn(python(), ['tests/loopback_server.py', 'dist', String(port), 'one-time-token'], {
    stdio: 'inherit',
  })
  await expect
    .poll(() =>
      fetch(address).then(
        (r) => r.ok,
        () => false,
      ),
    )
    .toBe(true)
})
test.afterAll(() => server.kill())

test('the same app works with the program on this computer', async ({ page }) => {
  const engine: string[] = []
  page.on('request', (request) => {
    if (request.url().includes('/engine/')) engine.push(request.url())
  })
  await page.goto(address)
  await choose(page, 'public/example.pdf')
  await expect(heading(page)).toHaveText('6 hidden words can still be read')
  await expect(page.locator('.page img')).toBeVisible()
  const download = page.waitForEvent('download')
  await primary(page).click()
  expect((await download).suggestedFilename()).toBe('example-fixed.pdf')
  await expect(page.locator('.close-up img')).toHaveCount(2)

  await page.getByRole('button', { name: 'Check another file' }).click()
  await expect(view(page, 'start')).toBeVisible()
  await choose(page, pdf('encrypted'))
  await expect(heading(page)).toHaveText('This PDF has a password')

  // The browser engine and the offline copy belong to the website only.
  expect(engine).toEqual([])
  expect(
    await page.evaluate(async () => (await navigator.serviceWorker.getRegistrations()).length),
  ).toBe(0)

  await page.getByRole('button', { name: 'Quit TrueRedact' }).click()
  await expect(page.getByText('TrueRedact is closed.')).toBeVisible()
})
