// Text of twice the usual size on a phone. Every rem grows, and the width of the screen does
// not. That is not the same as a small screen or a zoom.
import { expect, test, type Page } from '@playwright/test'
import { LANGUAGES, type Language } from '../src/i18n/names'
import { breakEngine, choose, expectNothingCutOff, pdf, primary, view } from './helpers'

const codes = Object.keys(LANGUAGES) as Language[]

// Firefox keeps the default text size of its settings per script. Others ignore this.
const scripts = ['x-western', 'x-unicode', 'x-devanagari', 'ar', 'ja']
test.use({
  launchOptions: {
    firefoxUserPrefs: Object.fromEntries(scripts.map((s) => [`font.size.variable.${s}`, 32])),
  },
})

test('twice the text size, set in the browser, fits on every screen', async ({
  page,
  browserName,
}) => {
  // Safari has no default text size to set, on a Mac or on an iPhone. The next test does what
  // a person there can do. Its larger text on an iPhone (the aA menu) cannot be set by a test.
  test.skip(browserName === 'webkit', 'Safari has no such setting')
  if (browserName === 'chromium') {
    const session = await page.context().newCDPSession(page)
    await session.send('Page.setFontSizes', { fontSizes: { standard: 32, fixed: 26 } })
  }
  await fitsEverywhere(page)
})

test('twice the text size, set by a style sheet, fits on every screen', async ({ page }) => {
  // Safari on a Mac takes a style sheet of its user, and extensions do the same elsewhere.
  // Media queries do not notice it, so the layout must not depend on them.
  await page.addInitScript(() => {
    const sheet = new CSSStyleSheet()
    sheet.replaceSync('html { font-size: 32px }')
    document.adoptedStyleSheets = [sheet]
  })
  await fitsEverywhere(page)
})

async function fitsEverywhere(page: Page) {
  // Holds the check of one file up, so its screen can be looked at.
  await breakEngine(
    page,
    `
import time as _time
_scan = Session.scan_page
def _slow(self, page):
    if page == 9:
        _time.sleep(25)
    return _scan(self, page)
Session.scan_page = _slow`,
  )
  await page.goto('./')
  const problems: string[] = []
  const everywhere = async (state: string) => {
    for (const width of [320, 390]) {
      await page.setViewportSize({ width, height: 844 })
      for (const code of codes) {
        await page.getByRole('combobox').selectOption(code)
        await expect(page.locator('html')).toHaveAttribute('lang', code)
        await expect(page.locator('html')).toHaveCSS('font-size', '32px')
        await expectNothingCutOff(page, `${state} in ${code} at ${width}`).catch((error: Error) =>
          problems.push(error.message),
        )
      }
    }
    await page.getByRole('combobox').selectOption('en')
    await expect(page.locator('html')).toHaveAttribute('lang', 'en')
  }
  const again = async () => {
    await page.locator('[data-verdict] .actions .button').last().click()
    await expect(view(page, 'start')).toBeVisible()
  }
  await everywhere('start')
  for (const name of ['guide', 'limits', 'privacy']) {
    await page.locator(`footer a[href="#${name}"]`).click()
    await expect(page.locator(`main[data-info="${name}"]`)).toBeVisible()
    await everywhere(name)
    await page.goBack()
  }
  await choose(page, pdf('ten_pages'))
  await expect(page.getByText('Page 9 of 10').first()).toBeVisible()
  await everywhere('checking')
  await expect(view(page, 'result')).toBeVisible()
  await page.getByRole('button', { name: 'Show all' }).click()
  await everywhere('leak')
  await primary(page).click()
  await expect(view(page, 'fixed')).toBeVisible()
  await page.locator('.compare .button').click()
  await everywhere('fixed')
  await again()
  for (const name of ['two_boxes', 'open_too', 'open_too_8', 'scanned', 'clean']) {
    await choose(page, pdf(name))
    await expect(view(page, 'result')).toBeVisible()
    await everywhere(name)
    if (name === 'open_too') {
      await primary(page).click()
      await expect(view(page, 'fixed')).toBeVisible()
      await everywhere('fixed and still open')
    }
    await again()
  }
  await choose(page, pdf('photo_named'))
  await expect(view(page, 'problem')).toBeVisible()
  await everywhere('problem')
  expect(problems).toEqual([])
}
