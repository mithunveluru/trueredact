// Making a fixed copy: progress, cancel, and what is said about the new file.
import { expect, test, type Page } from '@playwright/test'
import { LANGUAGES } from '../src/i18n/names'
import {
  answerTime,
  breakEngine,
  checked,
  drop,
  expectNothingCutOff,
  heading,
  inEveryLook,
  pdf,
  primary,
  view,
} from './helpers'

/** Holds a fix up in the middle. */
const stuckFix = (seconds: number) => `
import time as _time
_fix = Session.fix
def _stuck(self, include, progress=None):
    def tell(done, total):
        progress(done, total)
        if done == total // 2:
            _time.sleep(${seconds})
    return _fix(self, include, tell)
Session.fix = _stuck`

const answer = (python: string) => `
_fix = Session.fix
def _changed(self, include, progress=None):
    report = _fix(self, include, progress)
    ${python}
    return report
Session.fix = _changed`

const NAMES = `report["elsewhere"] = [
        {"text": "Eleanor Whitcombe", "pages": [2]},
        {"text": "<b>Tom</b>", "pages": [2, 3]},
    ]`

/** Also on the smallest screen. */
async function fitsInEveryLanguage(page: Page, state: string) {
  const size = page.viewportSize()!
  await page.setViewportSize({ width: 320, height: 740 })
  for (const code of Object.keys(LANGUAGES)) {
    await page.getByRole('combobox').selectOption(code)
    await expect(page.locator('html')).toHaveAttribute('lang', code)
    await expectNothingCutOff(page, `${state} in ${code}`)
  }
  await page.getByRole('combobox').selectOption('en')
  await expect(page.locator('html')).toHaveAttribute('lang', 'en')
  await page.setViewportSize(size)
}

const download = (page: Page) => page.getByRole('button', { name: 'Download fixed copy' })
const bar = (page: Page) => page.getByRole('progressbar')

test('a fixed copy shows how far it is', async ({ page }) => {
  await breakEngine(page, stuckFix(4))
  await page.goto('./')
  await checked(page, pdf('ten_pages'))
  await primary(page).click()
  await expect(bar(page)).toHaveAccessibleName('Making the fixed copy')
  await expect
    .poll(async () => Number(await bar(page).getAttribute('aria-valuenow')))
    .toBeGreaterThan(20)
  expect(Number(await bar(page).getAttribute('aria-valuenow'))).toBeLessThan(90)
  await inEveryLook(page, 'fixing')
  await expect(view(page, 'fixed')).toBeVisible()
})

test('a fixed copy can be cancelled, and the file is still open', async ({ page }) => {
  await breakEngine(page, stuckFix(20))
  await page.goto('./')
  await checked(page, pdf('ten_pages'))
  await page.getByRole('button', { name: 'Show the text of spot 1', exact: true }).click()
  await primary(page).click()
  await expect(bar(page)).not.toHaveAttribute('aria-valuenow', '0')
  // A page that waits behind the copy is still drawn after the cancel.
  await page.getByRole('button', { name: 'Next page' }).click()
  const time = answerTime(page, 'main[data-view=result]:not(:has([role=progressbar]))')
  await page.getByRole('button', { name: 'Cancel' }).click()
  const ms = await time
  console.log(`cancel of a fix answered in ${Math.round(ms)} ms`)
  expect(ms).toBeLessThan(1000)
  await expect(download(page)).toBeFocused()
  await expect(page.locator('.evidence')).toHaveText('Maria Keller')
  // The file is opened again behind the answer, so pages and a second try work.
  await expect(page.getByText('Page 2 of 10')).toBeVisible()
  await expect(page.locator('.page img')).toBeVisible()
  await download(page).click()
  await expect(heading(page)).toHaveText('Checked again. The hidden text is gone.')
  await expect(page.locator('.close-up img')).toHaveCount(2)
})

test('a new file while a copy is made takes its place', async ({ page }) => {
  await breakEngine(page, stuckFix(600))
  await page.goto('./')
  await checked(page, pdf('ten_pages'))
  await primary(page).click()
  await expect(bar(page)).not.toHaveAttribute('aria-valuenow', '0')
  await drop(page, 'public/example.pdf')
  await expect(heading(page)).toHaveText('6 hidden words can still be read')
})

test('after a refusal the download is no longer offered', async ({ page }) => {
  const texts = {
    '': 'did not pass our checks',
    check_failed: 'could not be checked',
    too_heavy: 'too much in this file',
    unsearchable_font: 'cannot be searched',
    unreadable_object: 'cannot be read',
  }
  const codes = JSON.stringify(Object.keys(texts))
  await breakEngine(
    page,
    `_codes = ${codes}` +
      answer('report |= {"ok": False, "data": None, "reason_code": _codes.pop(0)}'),
  )
  await page.goto('./')
  for (const text of Object.values(texts)) {
    await checked(page, 'public/example.pdf')
    await primary(page).click()
    await expect(page.getByRole('alert')).toContainText(text)
    await expect(page.getByRole('alert')).toContainText('in the program that made the PDF')
    await expect(download(page)).toHaveCount(0)
    await expect(primary(page)).toHaveText('Check another file')
    await expect(primary(page)).toBeFocused()
    await fitsInEveryLanguage(page, text)
  }
})

test('removed words that stand uncovered on another page are named', async ({ page }) => {
  await breakEngine(page, answer(NAMES))
  await page.goto('./')
  await checked(page, 'public/example.pdf')
  await primary(page).click()
  await expect(view(page, 'fixed')).toBeVisible()
  await expect(page.locator('main')).not.toContainText('The hidden text is gone')
  await expect(heading(page)).toHaveText(
    'The hidden places are fixed, but the same words can be read elsewhere',
  )
  await expect(page.locator('.fixed')).toHaveAttribute('data-verdict', 'uncertain')
  await expect(page.getByText('These words also appear uncovered')).toBeVisible()
  await expect(page.locator('.elsewhere li')).toHaveText(['Page 2', 'Pages 2 and 3'])
  await expect(page.locator('body')).not.toContainText('Eleanor')
  await inEveryLook(page, 'uncovered elsewhere')
  await page.getByRole('button', { name: 'Show these words' }).click()
  await expect(page.locator('.elsewhere li')).toHaveText([
    'Eleanor WhitcombePage 2',
    '<b>Tom</b>Pages 2 and 3',
  ])
  await expect(page.locator('.elsewhere [aria-live=polite]')).toContainText('Eleanor')
  await inEveryLook(page, 'uncovered elsewhere shown')
  await fitsInEveryLanguage(page, 'uncovered elsewhere')
  // The line about the search must not say that nothing is left.
  await expect(page.locator('.checks')).not.toContainText('none left')
  await expect(page.locator('.checks li')).toHaveCount(3)
})

test('a word is not listed again next to the words it is a part of', async ({ page }) => {
  await breakEngine(
    page,
    answer(`report["elsewhere"] = [
        {"text": "84,500", "pages": [3]},
        {"text": "84,500 euros", "pages": [2, 3]},
        {"text": "Euros", "pages": [3, 4]},
        {"text": "500", "pages": [3]},
        {"text": "84,500  EUROS", "pages": [3]},
    ]`),
  )
  await page.goto('./')
  await checked(page, 'public/example.pdf')
  await primary(page).click()
  await page.getByRole('button', { name: 'Show these words' }).click()
  // "Euros" is also on a page of its own, and 500 is a number of its own.
  await expect(page.locator('.elsewhere li')).toHaveText([
    '84,500 eurosPages 2 and 3',
    'EurosPages 3 and 4',
    '500Page 3',
  ])
})

test('"none left" is only said when it is true', async ({ page }) => {
  const said = {
    ordinary: ['found them only where they are uncovered', 'The hidden text is gone'],
    undecided: ['only in the places named above', 'The readable places are fixed'],
    picture: ['only in the places named above', 'the same picture shows them elsewhere'],
  }
  await breakEngine(
    page,
    `_codes = ${JSON.stringify(Object.keys(said))}` +
      answer(`report["left"] = [_codes.pop(0)]
    report["pictures"] = [2, 5] if report["left"] == ["picture"] else []`),
  )
  await page.goto('./')
  for (const [code, [check, title]] of Object.entries(said)) {
    // A place that was not removed is there when the engine says "undecided".
    await checked(page, code === 'undecided' ? pdf('corrupt_middle_page') : 'public/example.pdf')
    await primary(page).click()
    await expect(heading(page)).toContainText(title!)
    await expect(page.locator('.checks')).toContainText(check!)
    await expect(page.locator('.checks')).not.toContainText('none left')
    await expect(page.locator('.elsewhere')).toHaveCount(code === 'picture' ? 1 : 0)
    await expect(page.locator('.fixed')).toHaveAttribute(
      'data-verdict',
      code === 'ordinary' ? 'clean' : 'uncertain',
    )
  }
  await expect(page.locator('.elsewhere')).toHaveText(
    'The same picture is shown again, with the hidden part uncovered. It was not changed there:Pages 2 and 5',
  )
  await inEveryLook(page, 'picture left')
  await fitsInEveryLanguage(page, 'picture left')
})

test('the engine finds the words on the other page', async ({ page }) => {
  await page.goto('./')
  await checked(page, pdf('uncovered_too'))
  await primary(page).click()
  await expect(page.locator('.elsewhere li')).toHaveText(['Page 2'])
  await page.getByRole('button', { name: 'Show these words' }).click()
  await expect(page.locator('.elsewhere li')).toHaveText(['Eleanor WhitcombePage 2'])
  await expect(page.locator('main')).not.toContainText('The hidden text is gone')
})

test('the check after a fix says what was searched', async ({ page }) => {
  await page.goto('./')
  await checked(page, 'public/example.pdf')
  await primary(page).click()
  await expect(page.locator('.checks')).toContainText(
    'We searched the file for the removed words and found none left',
  )
  await expect(page.locator('.elsewhere')).toHaveCount(0)
})

test('a font that still hints at removed letters is told with the answer', async ({ page }) => {
  const trace = page.locator('.answer .trace')
  await page.goto('./')
  await checked(page, pdf('real-libreoffice-part'))
  await primary(page).click()
  await expect(view(page, 'fixed')).toBeVisible()
  await expect(trace).toContainText('That can hint at some letters of the removed text.')
  await expect(trace).toContainText('remove the words in the program the file came from')
  // The words are gone, so this is no failure.
  await expect(page.locator('.fixed')).toHaveAttribute('data-verdict', 'clean')
  await inEveryLook(page, 'letter order')
  await fitsInEveryLanguage(page, 'letter order')
  await page.locator('.answer .actions .button').last().click()
  await checked(page, 'public/example.pdf')
  await primary(page).click()
  await expect(view(page, 'fixed')).toBeVisible()
  await expect(trace).toHaveCount(0)
})
