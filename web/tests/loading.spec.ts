import { expect, test } from '@playwright/test'
import { drop, heading, pdf, ready, view } from './helpers'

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
