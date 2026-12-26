import { expect, test } from '@playwright/test'
import {
  breakEngine,
  choose,
  drop,
  heading,
  inEveryLook,
  pdf,
  primary,
  ready,
  view,
} from './helpers'

test('a file dropped before the engine is ready is held and then checked', async ({ page }) => {
  let release = () => {}
  const held = new Promise<void>((resolve) => (release = resolve))
  await page.route('**/python_stdlib.zip', async (route) => {
    await held
    await route.continue()
  })
  await page.goto('./')
  await drop(page, pdf('fake_redacted'))
  await expect(page.getByText('Your file is waiting and starts on its own.')).toBeVisible()
  await expect(page.locator('.engine-line')).toHaveText(/[\d.]+ of [\d.]+ MB/)
  release()
  await expect(heading(page)).toHaveText('1 hidden word can still be read')
})

test('a visitor who saves data downloads the engine only with a file', async ({ page }) => {
  await page.addInitScript(() =>
    Object.defineProperty(navigator, 'connection', { value: { saveData: true } }),
  )
  const engine: string[] = []
  page.on('request', (request) => {
    if (request.url().includes('/engine/')) engine.push(request.url())
  })
  await page.goto('./')
  await expect(page.locator('.engine-line')).toHaveText(/downloads when you choose a file/)
  await page.waitForTimeout(5000)
  expect(engine).toEqual([])
  await drop(page, pdf('fake_redacted'))
  await expect(view(page, 'result')).toBeVisible()
  expect(engine.length).toBeGreaterThan(0)
})

test('nothing moves under a finger while the engine loads', async ({ page }) => {
  await page.addInitScript(() => {
    const seen = new Set<number>()
    ;(window as unknown as { heights: Set<number> }).heights = seen
    const look = () => {
      const line = document.querySelector('.engine-line')
      if (line) seen.add(line.getBoundingClientRect().height)
      requestAnimationFrame(look)
    }
    requestAnimationFrame(look)
  })
  for (const code of ['en', 'fr', 'de']) {
    await page.goto('./')
    await page.getByRole('combobox').selectOption(code)
    await expect(page.locator('html')).toHaveAttribute('lang', code)
    await ready(page)
    const heights = await page.evaluate(() => [
      ...(window as unknown as { heights: Set<number> }).heights,
    ])
    expect(heights, code).toHaveLength(1)
    await page.reload()
  }
})

test('a finished download says that the checker is starting', async ({ page }) => {
  // How long each text stands there, measured in the page.
  await page.addInitScript(() => {
    const times: Record<string, number> = {}
    ;(window as unknown as { times: typeof times }).times = times
    let last = performance.now()
    let text = ''
    const look = () => {
      const now = performance.now()
      if (text) times[text] = (times[text] ?? 0) + now - last
      last = now
      text = document.querySelector('.engine-line')?.textContent ?? ''
      requestAnimationFrame(look)
    }
    requestAnimationFrame(look)
  })
  await page.goto('./')
  await ready(page)
  const times = await page.evaluate(
    () => (window as unknown as { times: Record<string, number> }).times,
  )
  console.log(times)
  const full = Object.entries(times).filter(([text]) => /([\d.]+) of \1 MB/.test(text))
  for (const [text, ms] of full) expect(ms, text).toBeLessThan(700)
  expect(times['Starting the checker']).toBeGreaterThan(0)
})

test('a long start shows that it goes on', async ({ page }) => {
  // The library arrives late, long after the last byte was counted.
  await breakEngine(page, 'import time as _time\n_time.sleep(6)')
  await page.goto('./')
  await choose(page, pdf('fake_redacted'))
  const line = page.locator('main:not([hidden]) .engine-line')
  const bar = page.getByRole('progressbar')
  await expect(line).toHaveText(/^Starting the checker, [3-9]\d* seconds so far$/)
  // How far it is cannot be known, so no number is claimed.
  await expect(bar).not.toHaveAttribute('aria-valuenow')
  const first = await line.textContent()
  await expect(line).not.toHaveText(first!, { timeout: 3000 })
  const place = () =>
    bar.locator('span').evaluate((span) => Math.round(span.getBoundingClientRect().left))
  const seen = new Set<number>()
  for (let i = 0; i < 6; i++) {
    seen.add(await place())
    await page.waitForTimeout(150)
  }
  expect(seen.size).toBeGreaterThan(3)
  // With reduced motion the words alone say it.
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await expect(line).toHaveText(/seconds so far$/)
  const still = await place()
  await page.waitForTimeout(300)
  if (await bar.count()) expect(await place()).toBe(still)
  await expect(view(page, 'result')).toBeVisible()
})

test('the end of the download is noticed, also if a file has another size', async ({ page }) => {
  await page.route('**/engine/*/trueredact.json', async (route) => {
    const source = (await (await route.fetch()).json()) as Record<string, string>
    const file = 'trueredact/session.py'
    const shorter = source[file]!.replace(/^ *#.*\n/gm, '')
    expect(shorter.length).toBeLessThan(source[file]!.length - 100)
    source[file] = shorter + '\nimport time as _time\n_time.sleep(4)\n'
    await route.fulfill({ json: source })
  })
  await page.goto('./')
  await expect(page.locator('.engine-line')).toHaveAttribute('data-state', 'starting')
  await ready(page)
})

test('only one of several files is checked, and that is said', async ({ page }) => {
  const line = page.getByText('2 other files were not checked. Check one file at a time.')
  await page.goto('./')
  await drop(page, ['public/example.pdf', pdf('fake_redacted'), pdf('clean')])
  await expect(line).toBeVisible()
  await expect(heading(page)).toHaveText('6 hidden words can still be read')
  await expect(line).toBeVisible()
  await inEveryLook(page, 'several files')
  await primary(page).click()
  await expect(view(page, 'fixed')).toBeVisible()
  await expect(line).toBeVisible()
  await drop(page, [pdf('not_pdf'), pdf('clean')])
  await expect(view(page, 'problem')).toBeVisible()
  await expect(page.getByText('1 other file was not checked.')).toBeVisible()
  await drop(page, pdf('clean'))
  await expect(view(page, 'result')).toBeVisible()
  await expect(page.getByText('Check one file at a time.')).toHaveCount(0)
})
