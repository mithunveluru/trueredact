import { expect, test, type BrowserContext, type Page } from '@playwright/test'
import {
  answerOf,
  breakEngine,
  checked,
  choose,
  heading,
  inEveryLook,
  pdf,
  primary,
  view,
  ready,
} from './helpers'

test.describe('with one loaded engine', () => {
  test.describe.configure({ mode: 'serial' })
  let context: BrowserContext
  let page: Page
  test.beforeAll(async ({ browser }, info) => {
    context = await browser.newContext(info.project.use)
    page = await context.newPage()
    await page.goto('./')
    await ready(page)
  })
  test.afterAll(() => context.close())

  test('start', async () => {
    await inEveryLook(page, 'start')
    await page.getByText('How do I know?').click()
    await inEveryLook(page, 'start explained')
  })

  test('leak, with the text hidden until it is asked for', async () => {
    await page.getByRole('button', { name: 'Try an example' }).click()
    await expect(heading(page)).toHaveText('6 hidden words can still be read')
    await expect(page.locator('body')).not.toContainText('Maria Keller')
    await inEveryLook(page, 'leak')
    await page.getByRole('button', { name: 'Show the text of spot 1' }).click()
    await expect(page.locator('.evidence')).toHaveText('Maria Keller')
    await expect(page.locator('.letters')).toHaveText('Maria Keller')
    await page.getByRole('button', { name: 'Show all' }).click()
    await expect(page.locator('.evidence')).toHaveText([
      'Maria Keller',
      'Tom Okafor',
      '18,400 euros',
    ])
    await inEveryLook(page, 'leak shown')
  })

  test('the revealed words follow their button and are read out', async () => {
    await page.getByRole('button', { name: 'Hide all' }).click()
    const item = page.locator('.item').first()
    // The place that speaks has to be there before the words are.
    const spoken = item.locator('[aria-live=polite]')
    await expect(spoken).toBeEmpty()
    const button = item.getByRole('button', { name: 'Show the text of spot 1' })
    await button.click()
    await expect(spoken).toHaveText('Maria Keller')
    await expect(item.locator('button[aria-expanded] ~ [aria-live=polite]')).toHaveCount(1)
  })

  test('the details are in plain words of the language', async () => {
    await page.getByText('Details').click()
    const details = page.locator('.technical')
    await expect(details.locator('dt')).toHaveText(['Text under a box'])
    await expect(details.locator('dd')).toContainText('still in the file')
    await expect(details).not.toContainText(/character|opaque|extractable|paint|annotation/)
    await inEveryLook(page, 'details')
    await page.getByRole('combobox').selectOption('de')
    await expect(details.locator('dt')).toHaveText(['Text unter einem Balken'])
    await expect(details.locator('dd')).toContainText('Datei')
    await page.getByRole('combobox').selectOption('en')
  })

  test('fixed', async () => {
    await primary(page).click()
    await expect(heading(page)).toHaveText('Checked again. The hidden text is gone.')
    await expect(page.locator('.checks li')).toHaveCount(3)
    await expect(page.locator('.close-up img')).toHaveCount(2)
    await inEveryLook(page, 'fixed')
    await page.getByRole('button', { name: 'Check another file' }).click()
    await expect(view(page, 'start')).toBeVisible()
  })

  test('clean, with one line about what was not checked', async () => {
    await checked(page, pdf('clean'))
    await expect(heading(page)).toHaveText('No hidden text found')
    // True for a file with boxes and for one without.
    await expect(page.locator('.lead')).toHaveText(
      'We looked for text hidden under boxes in clean.pdf and found none.',
    )
    await expect(page.getByText(/^Not checked: .*names that were never covered\.$/)).toBeVisible()
    await expect(page.getByRole('button', { name: 'Download fixed copy' })).toHaveCount(0)
    await inEveryLook(page, 'clean')
  })

  test('uncertain, and only a ticked place gets into the fixed copy', async () => {
    await choose(page, pdf('photo_over_text'))
    await expect(heading(page)).toHaveText('We could not check everything')
    await inEveryLook(page, 'uncertain')
    const fix = page.getByRole('button', { name: 'Download fixed copy' })
    await expect(fix).toHaveCount(0)
    await page.getByRole('checkbox', { name: 'Remove this too' }).first().check()
    await expect(fix).toBeVisible()
  })

  test('words that may only be the label of a box say so', async () => {
    await choose(page, pdf('label_under_box'))
    await expect(heading(page)).toHaveText('We could not check everything')
    await expect(page.locator('.item-what')).toHaveText(
      'Text under a box, maybe only the label of an earlier box',
    )
    await inEveryLook(page, 'label')
  })

  test('a scanned picture with no text', async () => {
    await choose(page, pdf('scanned'))
    await expect(heading(page)).toHaveText('We could not check everything')
    await expect(page.locator('.item-what')).toHaveText(/^This page is a picture/)
    await inEveryLook(page, 'no text')
  })

  test('a page that cannot be read is shown next to the leaks', async () => {
    await choose(page, pdf('corrupt_middle_page'))
    await expect(view(page, 'result')).toBeVisible()
    await expect(
      page.locator('.item-what', { hasText: 'This page could not be read' }),
    ).toBeVisible()
    await inEveryLook(page, 'unreadable page')
  })

  const problems = {
    not_pdf: 'This file is not a PDF',
    encrypted: 'This PDF has a password',
    damaged: 'This PDF is damaged',
    too_large: 'This file is too large to check here',
    too_many_pages: 'This file has too many pages to check here',
    empty: 'This file is empty',
  }
  for (const [name, title] of Object.entries(problems)) {
    test(`problem: ${title}`, async () => {
      await choose(page, pdf(name))
      await expect(heading(page)).toHaveText(title)
      await expect(primary(page)).toHaveCount(1)
      await inEveryLook(page, name)
    })
  }

  test('markup in a file name or in the PDF stays text', async () => {
    const name = '<img src=x onerror=window.hacked=1>.pdf'
    await page.locator('input[type=file]').setInputFiles({
      name,
      mimeType: 'application/pdf',
      buffer: (await import('node:fs')).readFileSync(pdf('hostile')),
    })
    await expect(view(page, 'result')).toBeVisible()
    await expect(page.locator('bdi')).toHaveText(name)
    await page.getByRole('button', { name: 'Show the text of spot 1' }).click()
    await expect(page.locator('.evidence')).toContainText('onerror')
    await expect(page.locator('main img[src="x"]')).toHaveCount(0)
    expect(await page.evaluate(() => 'hacked' in window)).toBe(false)
  })
})

test('checking', async ({ page }) => {
  await breakEngine(
    page,
    `
import time as _time
_scan = Session.scan_page
def _slow(self, page):
    if page == 2:
        _time.sleep(20)
    return _scan(self, page)
Session.scan_page = _slow`,
  )
  await page.goto('./')
  await choose(page, pdf('ten_pages'))
  await expect(page.getByText('Page 2 of 10').first()).toBeVisible()
  await expect(page.getByText('1 spot found so far')).toBeVisible()
  await inEveryLook(page, 'checking')
})

test('the engine cannot be downloaded, then it can', async ({ page }) => {
  await page.route('**/python_stdlib.zip', (route) => route.abort())
  await page.goto('./')
  await choose(page, pdf('fake_redacted'))
  await expect(heading(page)).toHaveText('The checker did not load')
  await inEveryLook(page, 'load failed')
  await page.unroute('**/python_stdlib.zip')
  await page.getByRole('button', { name: 'Try again' }).click()
  await expect(heading(page)).toHaveText('1 hidden word can still be read')
})

test('offline on the first visit', async ({ page, context }) => {
  await page.route('**/engine/**', (route) => route.abort())
  await page.goto('./')
  // Without the service worker, only a language that was used before is there offline.
  await page.getByRole('combobox').selectOption('ar')
  await expect(page.locator('html')).toHaveAttribute('dir', 'rtl')
  await page.getByRole('combobox').selectOption('en')
  await context.setOffline(true)
  await choose(page, pdf('fake_redacted'))
  await expect(heading(page)).toHaveText('You are offline')
  await inEveryLook(page, 'offline')
})

test('a browser that is too old', async ({ page }) => {
  await page.addInitScript(() => Reflect.deleteProperty(window, 'DecompressionStream'))
  await page.goto('./')
  await expect(heading(page)).toHaveText('This browser is too old')
  await inEveryLook(page, 'old browser')
})

test('text the page does not show, and a finding this page has no name for', async ({ page }) => {
  await breakEngine(
    page,
    `
_result = Session.result
def _new(self):
    answer = _result(self)
    for finding, code in zip(answer["findings"], ["not_shown", "constructor"]):
        finding |= {"code": code, "verdict": "uncertain"}
    return answer
Session.result = _new`,
  )
  await page.goto('./')
  await checked(page, 'public/example.pdf')
  const names = page.locator('.item-what')
  await expect(
    names.filter({ hasText: 'Text in the file that the page does not show' }),
  ).toHaveCount(1)
  await expect(names.filter({ hasText: 'A place you should look at yourself' })).toHaveCount(1)
  await page.getByText('Details').click()
  await expect(page.locator('.technical dd')).toHaveCount(3)
  await expect(page.locator('.technical')).toContainText('Look at it before you share the file.')
})

test('the fixed copy does not pass its checks', async ({ page }) => {
  await breakEngine(
    page,
    `
def _refuse(self, include, progress=None):
    checks = {"rescan": True, "text_gone": False, "neighbours_kept": True}
    return {"ok": False, "data": None, "removed": [], "checks": checks, "manual": [], "notes": [], "elsewhere": [], "pictures": [], "left": [], "reason_code": ""}
Session.fix = _refuse`,
  )
  await page.goto('./')
  await checked(page, pdf('fake_redacted'))
  await primary(page).click()
  await expect(page.getByRole('alert')).toContainText('No fixed copy this time')
  await inEveryLook(page, 'no fixed copy')
})

test('a page that is too heavy says so, and why there is no fixed copy', async ({ page }) => {
  await page.goto('./')
  await checked(page, pdf('heavy'))
  await expect(page.locator('.page img')).toBeVisible()
  await page.getByRole('button', { name: 'Next page' }).click()
  await expect(page.getByText('There is too much on this page to show it.')).toBeVisible()
  await expect(page.locator('.page img')).toHaveCount(0)
  await inEveryLook(page, 'heavy page')
  await primary(page).click()
  await expect(page.getByRole('alert')).toContainText('too much in this file')
  await expect(page.getByRole('alert')).not.toContainText('did not pass')
  await inEveryLook(page, 'no copy could be made')
})

test('a copy that still leaks says so and is not handed over on its own', async ({ page }) => {
  await breakEngine(
    page,
    `
_fix = Session.fix
def _partly(self, include, progress=None):
    report = _fix(self, include, progress)
    last = report["removed"].pop()
    return report | {"ok": False, "manual": [last], "notes": ["signature", "marks_left"]}
Session.fix = _partly
_result = Session.result
def _attached(self):
    return _result(self) | {"not_checked": ["attachments", "uncovered_names"]}
Session.result = _attached`,
  )
  await page.goto('./')
  await checked(page, 'public/example.pdf')
  let downloads = 0
  page.on('download', () => downloads++)
  await primary(page).click()
  await expect(heading(page)).toHaveText('1 place still needs a manual fix')
  await expect(page.locator('main')).not.toContainText('The hidden text is gone')
  await expect(page.locator('.left li')).toHaveText(['3Text under a boxPage 1'])
  await expect(page.getByText('can still be read in the new copy')).toBeVisible()
  await expect(page.getByText('The signature no longer matches')).toBeVisible()
  await expect(page.getByText('They are still there as marks.')).toBeVisible()
  await expect(page.getByText('Attached files were never opened.')).toBeVisible()
  await expect(page.locator('.close-up img')).toHaveCount(2)
  await inEveryLook(page, 'partly fixed')
  expect(downloads).toBe(0)
  const download = page.waitForEvent('download')
  await page.getByRole('button', { name: 'Download partly fixed copy' }).click()
  expect((await download).suggestedFilename()).toBe('example-partly-fixed.pdf')
})

test('places that could not be decided are named after the fix', async ({ page }) => {
  await page.goto('./')
  await checked(page, pdf('corrupt_middle_page'))
  await primary(page).click()
  await expect(heading(page)).toHaveText('Checked again. The readable places are fixed.')
  await expect(page.getByText('1 place that could not be decided was not changed')).toBeVisible()
  await inEveryLook(page, 'fixed with undecided')
})

/** Where the box over the first spot is drawn, next to the window it is seen through. */
const boxInCloseUp = (page: Page, i: number, name: string) => {
  const { cover } = answerOf(name).findings[0]!
  return page
    .locator('.close-up')
    .nth(i)
    .evaluate((frame, [x0, y0, x1, y1]) => {
      const around = frame.getBoundingClientRect()
      const sheet = frame.querySelector('.page')!.getBoundingClientRect()
      return {
        left: sheet.left + x0 * sheet.width - around.left,
        right: around.right - (sheet.left + x1 * sheet.width),
        top: sheet.top + y0 * sheet.height - around.top,
        bottom: around.bottom - (sheet.top + y1 * sheet.height),
        end: around.right - sheet.right,
      }
    }, cover[0])
}

test('before and after show the whole box with what is around it', async ({ page }) => {
  await page.goto('./')
  for (const name of ['fake_redacted', 'box_at_the_edge', 'tall_box', 'ten_pages']) {
    await checked(page, pdf(name))
    await primary(page).click()
    await expect(page.locator('.close-up img')).toHaveCount(2)
    for (const i of [0, 1]) {
      const box = await boxInCloseUp(page, i, name)
      expect(box.left, `${name} left`).toBeGreaterThan(16)
      expect(box.top, `${name} top`).toBeGreaterThan(8)
      expect(box.bottom, `${name} bottom`).toBeGreaterThan(8)
      // A box that ends with the page has nothing to its right.
      expect(box.right, `${name} right`).toBeGreaterThan(name === 'box_at_the_edge' ? -1 : 16)
    }
  }
})

test('the numbers on close lines stay apart, on the page and off the words', async ({ page }) => {
  await page.goto('./')
  await checked(page, pdf('close_lines'))
  await page.getByRole('button', { name: 'Show all' }).click()
  await expect(page.locator('.letters')).toHaveCount(12)
  const problems = () =>
    page.evaluate(() => {
      const sheet = document.querySelector('.page')!.getBoundingClientRect()
      const boxes = (selector: string) =>
        [...document.querySelectorAll(selector)].map((element) => element.getBoundingClientRect())
      const meet = (a: DOMRect, b: DOMRect) =>
        a.left < b.right - 0.5 &&
        b.left < a.right - 0.5 &&
        a.top < b.bottom - 0.5 &&
        b.top < a.bottom - 0.5
      const numbers = boxes('.mark-number')
      const letters = boxes('.letters')
      return numbers.flatMap((one, i) => [
        ...(one.left < sheet.left || one.right > sheet.right || one.top < sheet.top
          ? [`${i + 1} is cut off`]
          : []),
        ...numbers
          .slice(i + 1)
          .flatMap((two, j) => (meet(one, two) ? [`${i + 1} on ${i + j + 2}`] : [])),
        ...letters.flatMap((word, j) => (meet(one, word) ? [`${i + 1} on word ${j + 1}`] : [])),
      ])
    })
  await expect.poll(problems, { timeout: 5000 }).toEqual([])
  await expect(page.locator('.mark-number').filter({ visible: true })).toHaveCount(12)
  // Also after the window has another size.
  await page.setViewportSize({ width: page.viewportSize()!.width === 360 ? 420 : 900, height: 800 })
  await expect.poll(problems, { timeout: 5000 }).toEqual([])
})

test('numbers on the marks cover no text, no other mark and no other number', async ({ page }) => {
  await page.goto('./')
  for (const width of [320, 390, 1280]) {
    await page.setViewportSize({ width, height: 844 })
    for (const name of ['two_boxes', 'close_lines', 'real-chrome-styles', 'open_too_and_leak']) {
      await checked(page, pdf(name))
      await expect(page.locator('.page')).toHaveAttribute('data-drawn', 'true')
      for (const shown of [false, true]) {
        if (shown) await page.getByRole('button', { name: 'Show all' }).click()
        const problems = () =>
          page.evaluate(() => {
            const image = document.querySelector<HTMLImageElement>('.page img')!
            const sheet = image.getBoundingClientRect()
            const canvas = document.createElement('canvas')
            canvas.width = image.naturalWidth
            canvas.height = image.naturalHeight
            const context = canvas.getContext('2d')!
            context.drawImage(image, 0, 0)
            const scale = image.naturalWidth / sheet.width
            const marks = [...document.querySelectorAll('.mark')].map((mark) =>
              mark.getBoundingClientRect(),
            )
            const numbers = [...document.querySelectorAll('.mark-number')]
              .filter((number) => getComputedStyle(number).visibility !== 'hidden')
              .map((number) => ({
                box: number.getBoundingClientRect(),
                own: number.parentElement!.getBoundingClientRect(),
                name: number.textContent,
              }))
            const meet = (a: DOMRect, b: DOMRect) =>
              a.left < b.right - 0.5 &&
              b.left < a.right - 0.5 &&
              a.top < b.bottom - 0.5 &&
              b.top < a.bottom - 0.5
            const same = (a: DOMRect, b: DOMRect) => a.top === b.top && a.left === b.left
            return numbers.flatMap(({ box, own, name }, i) => {
              // One plain colour lies under it, the paper or the box.
              const under = context.getImageData(
                (box.left - sheet.left + 0.5) * scale,
                (box.top - sheet.top + 0.5) * scale,
                (box.width - 1) * scale,
                (box.height - 1) * scale,
              ).data
              let [low, high] = [255, 0]
              for (let j = 1; j < under.length; j += 4) {
                low = Math.min(low, under[j]!)
                high = Math.max(high, under[j]!)
              }
              return [
                ...(high - low > 40 ? [`${name} covers something`] : []),
                ...(numbers.slice(i + 1).some((other) => meet(box, other.box))
                  ? [`${name} covers a number`]
                  : []),
                ...(marks.some((mark) => !same(mark, own) && meet(box, mark))
                  ? [`${name} covers another mark`]
                  : []),
              ]
            })
          })
        await expect.poll(problems, { message: `${name} at ${width}`, timeout: 5000 }).toEqual([])
        if (name !== 'real-chrome-styles') {
          const all = await page.locator('.mark-number').count()
          const visible = await page.locator('.mark-number').filter({ visible: true }).count()
          expect(visible, `${name} at ${width}`).toBe(all)
        }
      }
    }
  }
})
