// Words under a box that also stand in plain sight on the same page.
import { expect, test, type Page } from '@playwright/test'
import { answerOf, breakEngine, checked, heading, inEveryLook, pdf, primary, view } from './helpers'

const TITLE = 'The covered words can also be read openly on the same page'
const ELSEWHERE = 'The hidden places are fixed, but the same words can be read elsewhere'
const GROUP = 'Covered, but also open on the same page'
const ticks = (page: Page) => page.getByRole('checkbox')

test('it says what is true, and the fixed copy is one action away', async ({ page }) => {
  expect(answerOf('open_too')).toMatchObject({
    verdict: 'uncertain',
    findings: [{ code: 'repeated' }],
  })
  await page.goto('./')
  await checked(page, pdf('open_too'))
  await expect(heading(page)).toHaveText(TITLE)
  await expect(page.locator('.work')).toHaveAttribute('data-verdict', 'uncertain')
  await expect(page.locator('main')).not.toContainText('could not')
  await expect(page.locator('.lead')).toContainText('The open ones stay')
  await expect(page.locator('.list h2')).toHaveText([GROUP])
  await expect(primary(page)).toHaveText('Download fixed copy')
  await inEveryLook(page, 'also open')
  const download = page.waitForEvent('download')
  await primary(page).click()
  expect((await download).suggestedFilename()).toBe('open_too-fixed.pdf')
  await expect(heading(page)).toHaveText(ELSEWHERE)
  await expect(page.locator('.elsewhere li')).toHaveText(['Page 1'])
  await expect(page.locator('main')).not.toContainText('none left')
  await expect(page.locator('main')).not.toContainText('text is gone')
  await inEveryLook(page, 'also open, fixed')
})

test('the tick can be taken away, and then nothing is offered', async ({ page }) => {
  await page.goto('./')
  await checked(page, pdf('open_too'))
  await expect(ticks(page)).toBeChecked()
  await ticks(page).uncheck()
  await expect(primary(page)).toHaveText('Check another file')
  await expect(page.getByText('Tick a place below')).toBeVisible()
})

test('next to a leak, both are fixed and both are named', async ({ page }) => {
  await page.goto('./')
  await checked(page, pdf('open_too_and_leak'))
  await expect(heading(page)).toHaveText('2 hidden words can still be read')
  await expect(page.locator('.lead')).toContainText('1 covered place can also be read openly')
  await expect(page.locator('.lead')).not.toContainText('could not be decided')
  await expect(page.locator('.list h2')).toHaveText(['Can still be read', GROUP])
  await inEveryLook(page, 'leak and also open')
  await primary(page).click()
  await expect(heading(page)).toHaveText(ELSEWHERE)
  await expect(page.locator('main')).not.toContainText('could not be decided')
})

test('next to a page nobody could check, that comes first', async ({ page }) => {
  await page.goto('./')
  await checked(page, pdf('open_too_and_scan'))
  await expect(heading(page)).toHaveText('We could not check everything')
  await expect(page.locator('.lead')).toContainText('1 covered place can also be read openly')
  await expect(page.locator('.list h2')).toHaveText([GROUP, 'Could not be decided'])
  await inEveryLook(page, 'scan and also open')
  await primary(page).click()
  await expect(heading(page)).toHaveText(ELSEWHERE)
  await expect(page.getByText('1 place that could not be decided was not changed')).toBeVisible()
})

test('many of them are one entry, ticked', async ({ page }) => {
  await page.goto('./')
  await checked(page, pdf('open_too_8'))
  await expect(heading(page)).toHaveText(TITLE)
  await expect(page.locator('.kind')).toContainText('8 places')
  await expect(ticks(page)).toHaveCount(1)
  await expect(ticks(page)).toBeChecked()
  await inEveryLook(page, 'many also open')
  await primary(page).click()
  await expect(view(page, 'fixed')).toBeVisible()
  await expect(heading(page)).toHaveText(ELSEWHERE)
})

test('the open words are named even if the engine leaves them out', async ({ page }) => {
  await breakEngine(
    page,
    `
_fix = Session.fix
def _silent(self, include, progress=None):
    return _fix(self, include, progress) | {"elsewhere": []}
Session.fix = _silent`,
  )
  await page.goto('./')
  await checked(page, pdf('open_too'))
  await primary(page).click()
  await expect(heading(page)).toHaveText(ELSEWHERE)
  await expect(page.locator('.elsewhere li')).toHaveText(['Page 1'])
  await expect(page.locator('main')).not.toContainText('none left')
})
