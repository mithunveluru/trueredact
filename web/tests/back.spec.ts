import { expect, test, type Page } from '@playwright/test'
import { breakEngine, checked, choose, drop, heading, pdf, primary, view } from './helpers'

const title = (page: Page) => page.locator('main[data-info] h1')
const footer = (page: Page, name: string) => page.locator('footer').getByRole('link', { name })
const LEAK = '6 hidden words can still be read'

test('back leads from the fixed copy to the answer and then to the start', async ({ page }) => {
  await page.goto('./')
  await checked(page, 'public/example.pdf')
  await primary(page).click()
  await expect(view(page, 'fixed')).toBeVisible()
  await page.goBack()
  await expect(heading(page)).toHaveText(LEAK)
  await expect(heading(page)).toBeFocused()
  await expect(page.locator('.page img')).toBeVisible()
  // The answer still works after that.
  await primary(page).click()
  await expect(view(page, 'fixed')).toBeVisible()
  await page.goBack()
  await page.goBack()
  await expect(view(page, 'start')).toBeVisible()
  await checked(page, pdf('fake_redacted'))
  await expect(heading(page)).toHaveText('1 hidden word can still be read')
  await page.goBack()
  await expect(view(page, 'start')).toBeVisible()
})

test('back during a check leads to the start', async ({ page }) => {
  await breakEngine(
    page,
    `
import time as _time
_scan = Session.scan_page
def _slow(self, page):
    if page == 3:
        _time.sleep(600)
    return _scan(self, page)
Session.scan_page = _slow`,
  )
  await page.goto('./')
  await choose(page, pdf('ten_pages'))
  await expect(page.getByText('Page 3 of 10').first()).toBeVisible()
  await page.goBack()
  await expect(view(page, 'start')).toBeVisible()
  await checked(page, 'public/example.pdf')
  await expect(heading(page)).toHaveText(LEAK)
})

test('back also leads away from a problem', async ({ page }) => {
  await page.goto('./')
  await choose(page, pdf('not_pdf'))
  await expect(view(page, 'problem')).toBeVisible()
  await page.goBack()
  await expect(view(page, 'start')).toBeVisible()
})

test('pages to read keep their place between the steps', async ({ page }) => {
  await page.goto('./')
  await checked(page, 'public/example.pdf')
  await footer(page, 'What this check cannot do').click()
  await expect(title(page)).toBeVisible()
  await page.getByRole('link', { name: 'Back to the checker' }).click()
  await primary(page).click()
  await expect(view(page, 'fixed')).toBeVisible()
  await footer(page, 'Privacy').click()
  await expect(title(page)).toHaveText('Privacy')
  await page.goBack()
  await expect(view(page, 'fixed')).toBeVisible()
  await page.goBack()
  await expect(heading(page)).toHaveText(LEAK)
  await page.goBack()
  await expect(title(page)).toHaveText('What this check cannot do')
  await page.goBack()
  await expect(heading(page)).toHaveText(LEAK)
  await page.goBack()
  await expect(view(page, 'start')).toBeVisible()
})

test('a file chosen on a page to read leads back to that page', async ({ page }) => {
  await page.goto('./')
  await footer(page, 'How to redact a PDF').click()
  await page.locator('main[data-info] input[type=file]').setInputFiles('public/example.pdf')
  await expect(heading(page)).toHaveText(LEAK)
  await page.goBack()
  await expect(title(page)).toHaveText('How to redact a PDF properly')
  await page.goBack()
  await expect(view(page, 'start')).toBeVisible()
})

test('a new file from any step leaves one step back to the start', async ({ page }) => {
  await page.goto('./')
  await checked(page, 'public/example.pdf')
  await primary(page).click()
  await expect(view(page, 'fixed')).toBeVisible()
  await drop(page, pdf('fake_redacted'))
  await expect(heading(page)).toHaveText('1 hidden word can still be read')
  // The copy of the file before is closed, so forward has nowhere to go.
  await page.evaluate(() => history.forward())
  await page.waitForTimeout(500)
  await expect(heading(page)).toHaveText('1 hidden word can still be read')
  await page.goBack()
  await expect(view(page, 'start')).toBeVisible()
  await page.evaluate(() => history.forward())
  await page.waitForTimeout(500)
  await expect(view(page, 'start')).toBeVisible()
})

test('another file starts over, and back then leaves the site', async ({ page }) => {
  await page.goto('about:blank')
  await page.goto('./')
  await checked(page, 'public/example.pdf')
  await primary(page).click()
  await page.getByRole('button', { name: 'Check another file' }).click()
  await expect(view(page, 'start')).toBeVisible()
  await page.goBack()
  await expect(page).toHaveURL('about:blank')
})

test('two quick clicks on another file do not leave the site', async ({ page }) => {
  await page.goto('about:blank')
  await page.goto('./')
  await checked(page, 'public/example.pdf')
  // Both before the browser has gone back, as with a double click on a slow machine.
  await page.getByRole('button', { name: 'Check another file' }).evaluate((button) => {
    ;(button as HTMLElement).click()
    ;(button as HTMLElement).click()
  })
  await page.waitForTimeout(500)
  await expect(view(page, 'start')).toBeVisible()
  await checked(page, 'public/example.pdf')
})

test('a reload closes the file, and the steps still work', async ({ page }) => {
  await page.goto('./')
  await checked(page, 'public/example.pdf')
  await page.reload()
  await expect(view(page, 'start')).toBeVisible()
  await checked(page, 'public/example.pdf')
  await page.goBack()
  await expect(view(page, 'start')).toBeVisible()
})
