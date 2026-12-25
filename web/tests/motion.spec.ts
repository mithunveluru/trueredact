import { expect, test, type Page } from '@playwright/test'
import { answerOf, checked, choose, pdf, primary, ready, view } from './helpers'

const running = (page: Page) =>
  page.evaluate(
    () => document.getAnimations().filter((animation) => animation.playState === 'running').length,
  )
const light = (page: Page) => page.locator('.hero-window')
const opacity = (page: Page, selector: string) =>
  page.locator(selector).evaluate((element) => Number(getComputedStyle(element).opacity))

test('the light crosses the bar once, shows the name and rests', async ({ page }) => {
  await page.goto('./')
  const [bar, name] = [page.locator('.hero-bar'), page.locator('.hero-light .hero-name')]
  // Somewhere on the way the lit name lies exactly on the closed bar.
  await expect
    .poll(async () => {
      const [under, lit] = [await bar.boundingBox(), await name.boundingBox()]
      const seen = await light(page).boundingBox()
      return Math.abs(under!.x - lit!.x) < 2 && seen!.x < under!.x + under!.width / 2
    })
    .toBe(true)
  await expect(bar).toHaveAttribute('aria-valuenow', '0')
  await expect.poll(() => running(page), { timeout: 8000 }).toBe(0)
  expect(await opacity(page, '.hero-light')).toBe(0)
  // It is not played again for someone who comes back to the start.
  await choose(page, pdf('not_pdf'))
  await expect(view(page, 'problem')).toBeVisible()
  await page.getByRole('combobox').selectOption('de')
  await expect(view(page, 'problem')).toBeVisible()
})

test('taking hold of the bar halfway stops the light', async ({ page }) => {
  await page.goto('./')
  await expect.poll(() => opacity(page, '.hero-window')).toBeGreaterThan(0.5)
  await page.getByRole('slider').focus()
  await page.keyboard.press('ArrowRight')
  await expect.poll(() => opacity(page, '.hero-light'), { timeout: 1000 }).toBe(0)
  await expect(page.getByRole('slider')).toHaveAttribute('aria-valuenow', '10')
})

test('with reduced motion the hero is a still pair', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await page.goto('./')
  const covered = (await page.locator('.hero-bar').boundingBox())!
  const lit = (await page.locator('.hero-light .hero-name').boundingBox())!
  expect(lit.y).toBeGreaterThanOrEqual(covered.y + covered.height)
  expect(await opacity(page, '.hero-light')).toBe(1)
  await expect.poll(() => running(page), { timeout: 2000 }).toBe(0)
})

test('all spots are marked and still within a second of the page', async ({ page }) => {
  await page.goto('./')
  await checked(page, pdf('real-chrome-styles'))
  await expect(page.locator('.page')).toHaveAttribute('data-drawn', 'true')
  await expect.poll(() => running(page), { timeout: 1000 }).toBe(0)
  const first = answerOf('real-chrome-styles').findings.filter((f) => f.page === 1)
  await expect(page.locator('.mark[data-spot]')).toHaveCount(first.length)
})

test('the page stays up when the answer arrives', async ({ page }) => {
  await page.addInitScript(() => {
    const store = window as unknown as { empty: number }
    store.empty = 0
    const look = () => {
      if (
        document.querySelector('main[data-view=result]') &&
        !document.querySelector('.document img')
      )
        store.empty++
      requestAnimationFrame(look)
    }
    requestAnimationFrame(look)
  })
  await page.goto('./')
  await ready(page)
  await choose(page, 'public/example.pdf')
  await expect(page.locator('.mark')).toHaveCount(3)
  expect(await page.evaluate(() => (window as unknown as { empty: number }).empty)).toBe(0)
})

test('letters fall once, without holding up the download', async ({ page }) => {
  await page.goto('./')
  await checked(page, 'public/example.pdf')
  const download = page.waitForEvent('download')
  await primary(page).click()
  await download
  await expect(view(page, 'fixed')).toBeVisible()
  // The file is there before the picture. Nothing hidden is named on the way out.
  await expect(page.locator('body')).not.toContainText('Maria Keller')
  await page.locator('.close-up').last().scrollIntoViewIfNeeded()
  await expect(page.locator('.falling')).toHaveCount(0, { timeout: 5000 })
})
