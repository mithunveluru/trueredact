import { expect, test, type Request } from '@playwright/test'
import { readFileSync } from 'node:fs'
import { drop, heading, primary, recordAnswers, view, ready } from './helpers'

test.use({ serviceWorkers: 'allow' })

test('one action gives the answer and one more the fixed copy', async ({ page, browserName }) => {
  await page.goto('./')
  await drop(page, 'public/example.pdf', 'letter to the board.pdf')
  await expect(heading(page)).toHaveText('6 hidden words can still be read')

  const download = page.waitForEvent('download')
  await primary(page).click()
  // The app asks for the name with spaces. The WebKit of Playwright writes them as underscores.
  expect((await download).suggestedFilename()).toBe(
    browserName === 'webkit' ? 'letter_to_the_board-fixed.pdf' : 'letter to the board-fixed.pdf',
  )
  await expect(page.getByText('letter to the board-fixed.pdf')).toBeVisible()
  await expect(heading(page)).toHaveText('Checked again. The hidden text is gone.')
  const fixed = readFileSync(await (await download).path(), 'latin1')
  expect(fixed.startsWith('%PDF-')).toBe(true)
})

test('a fixed copy that is checked again has nothing hidden', async ({ page }) => {
  await page.goto('./')
  await drop(page, 'public/example.pdf')
  const download = page.waitForEvent('download')
  await primary(page).click()
  const path = await (await download).path()
  await expect(view(page, 'fixed')).toBeVisible()
  await drop(page, path, 'again.pdf')
  await expect(heading(page)).toHaveText('No hidden text found')
})

test('nothing about the file is in any request', async ({ page, context, baseURL }) => {
  const requests: Request[] = []
  context.on('request', (request) => requests.push(request))
  await page.goto('./')
  const size = String(readFileSync('public/example.pdf').length)
  await drop(page, 'public/example.pdf', 'very-private-name.pdf')
  await expect(view(page, 'result')).toBeVisible()
  await page.getByRole('button', { name: 'Show all' }).click()
  await primary(page).click()
  await expect(view(page, 'fixed')).toBeVisible()

  expect(requests.length).toBeGreaterThan(5)
  for (const request of requests) {
    const url = request.url()
    if (!url.startsWith('blob:')) expect(new URL(url).origin).toBe(new URL(baseURL!).origin)
    expect(request.method()).toBe('GET')
    expect(request.postData()).toBeNull()
    const sent = decodeURIComponent(url) + JSON.stringify(request.headers())
    for (const secret of ['very-private-name', 'Keller', 'Okafor', '18,400', size]) {
      expect(sent).not.toContain(secret)
    }
  }
})

test('the page and its worker cannot reach another site', async ({ page, browserName }) => {
  await page.goto('./')
  await ready(page)
  const attempt = () =>
    fetch('https://example.com/', { mode: 'no-cors' }).then(
      () => 'sent',
      () => 'blocked',
    )
  const blocked = page.evaluate(
    () =>
      new Promise((resolve) => {
        document.addEventListener('securitypolicyviolation', (event) =>
          resolve(event.effectiveDirective),
        )
      }),
  )
  expect(await page.evaluate(attempt)).toBe('blocked')
  expect(await blocked).toBe('connect-src')
  // Playwright can look inside workers in Chromium and Firefox.
  if (browserName !== 'webkit') expect(await page.workers()[0]!.evaluate(attempt)).toBe('blocked')
})

test('the second visit works without a connection', async ({ page, context, browserName }) => {
  await recordAnswers(page)
  await page.goto('./')
  await ready(page)
  await page.evaluate(async () => {
    await navigator.serviceWorker.ready
  })
  await context.setOffline(true)
  // WebKit in Playwright fails each offline navigation itself, before the service worker.
  if (browserName !== 'webkit') await page.reload()
  await drop(page, 'public/example.pdf')
  await expect(heading(page)).toHaveText('6 hidden words can still be read')
  await primary(page).click()
  await expect(view(page, 'fixed')).toBeVisible()
})
