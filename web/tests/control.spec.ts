import { expect, test } from '@playwright/test'
import { breakEngine, choose, drop, echoWarnings, heading, pdf, view, ready } from './helpers'

test.beforeEach(({ page }) => echoWarnings(page))

const STUCK = `
import time as _time
_scan = Session.scan_page
def _stuck(self, page):
    if self._doc.page_count == 10 and page == 3:
        _time.sleep(600)
    return _scan(self, page)
Session.scan_page = _stuck`

test('the page is on the screen while it is checked', async ({ page }) => {
  await breakEngine(page, STUCK)
  await page.goto('./')
  await choose(page, pdf('ten_pages'))
  await expect(page.locator('.page img')).toBeVisible()
  await expect(page.getByText('Page 3 of 10').first()).toBeVisible()
  // The preview moves on while page 3 keeps the engine busy. The drawn page has to stay.
  await page.waitForTimeout(3000)
  await expect(view(page, 'checking')).toBeVisible()
  await expect(page.locator('.page img')).toBeVisible({ timeout: 100 })
})

test('cancel answers within a second, also on a page that never ends', async ({ page }) => {
  await breakEngine(page, STUCK)
  await page.goto('./')
  await choose(page, pdf('ten_pages'))
  await expect(page.getByText('Page 3 of 10').first()).toBeVisible()
  // Timed inside the page, from the click to the first frame with the start page on it.
  // A stopwatch out here would also count how often the test looks.
  const answer = page.evaluate(
    () =>
      new Promise<number>((resolve) => {
        document.addEventListener(
          'click',
          (event) => {
            const look = () =>
              document.querySelector('main[data-view=start]')
                ? resolve(performance.now() - event.timeStamp)
                : requestAnimationFrame(look)
            requestAnimationFrame(look)
          },
          { capture: true, once: true },
        )
      }),
  )
  await page.getByRole('button', { name: 'Cancel' }).click()
  await expect(view(page, 'start')).toBeVisible()
  const ms = await answer
  console.log(`cancel answered in ${Math.round(ms)} ms`)
  expect(ms).toBeLessThan(1000)
  // The stuck worker is replaced on its own.
  await ready(page)
  await choose(page, pdf('fake_redacted'))
  await expect(heading(page)).toHaveText('1 hidden word can still be read')
})

test('a second file replaces the first while it is checked', async ({ page }) => {
  await breakEngine(page, STUCK)
  await page.goto('./')
  await drop(page, pdf('ten_pages'))
  await expect(page.getByText('Page 3 of 10').first()).toBeVisible()
  await drop(page, pdf('fake_redacted'))
  await expect(heading(page)).toHaveText('1 hidden word can still be read')
  await expect(page.getByText('fake_redacted.pdf')).toBeVisible()
  await page.waitForTimeout(1500)
  await expect(heading(page)).toHaveText('1 hidden word can still be read')
})

test('a crashed engine restarts and the file can be tried again', async ({ page }) => {
  await breakEngine(
    page,
    `
import ctypes as _ctypes
_scan = Session.scan_page
def _crash(self, page):
    if self._doc.page_count == 10:
        _ctypes.CFUNCTYPE(None)(123456789)()
    return _scan(self, page)
Session.scan_page = _crash`,
  )
  await page.goto('./')
  await choose(page, pdf('ten_pages'))
  await expect(heading(page)).toHaveText('The check stopped before the end')
  await choose(page, pdf('fake_redacted'))
  await expect(heading(page)).toHaveText('1 hidden word can still be read')
})

test('sixty pages: one page image at a time and the page still answers', async ({ page }) => {
  test.setTimeout(300_000)
  await page.addInitScript(() => {
    const live = new Set<string>()
    const store = window as unknown as { live: Set<string>; longest: number }
    store.live = live
    store.longest = 0
    const create = URL.createObjectURL.bind(URL)
    const revoke = URL.revokeObjectURL.bind(URL)
    URL.createObjectURL = (blob: Blob) => {
      const url = create(blob)
      if (blob.type === 'image/png') live.add(url)
      return url
    }
    URL.revokeObjectURL = (url) => {
      live.delete(url)
      revoke(url)
    }
    let last = performance.now()
    setInterval(() => {
      store.longest = Math.max(store.longest, performance.now() - last)
      last = performance.now()
    }, 20)
  })
  const held = () => page.evaluate(() => (window as unknown as { live: Set<string> }).live.size)
  await page.goto('./')
  await ready(page)
  await page.evaluate(() => ((window as unknown as { longest: number }).longest = 0))
  await choose(page, pdf('sixty_pages'))
  await expect(heading(page)).toHaveText('120 hidden words can still be read', {
    timeout: 240_000,
  })
  const longest = await page.evaluate(() => (window as unknown as { longest: number }).longest)
  expect(longest).toBeLessThan(1000)
  await expect(page.locator('.item')).toHaveCount(50)
  for (let i = 0; i < 6; i++) {
    await page.getByRole('button', { name: 'Next page' }).click()
    await expect(page.locator('.page img')).toBeVisible()
    expect(await held()).toBeLessThanOrEqual(1)
  }
  await page.getByRole('button', { name: 'Check another file' }).click()
  await expect(view(page, 'start')).toBeVisible()
  expect(await held()).toBe(0)
})

test('leaving during a slow fix does not bring the old file back', async ({ page }) => {
  await breakEngine(
    page,
    `
import time as _time
_fix = Session.fix
def _slow(self, include):
    _time.sleep(5)
    return _fix(self, include)
Session.fix = _slow`,
  )
  let downloads = 0
  page.on('download', () => downloads++)
  await page.goto('./')
  await choose(page, pdf('fake_redacted'))
  await page.getByRole('button', { name: 'Download fixed copy' }).click()
  await expect(page.getByRole('button', { name: 'Making the fixed copy' })).toBeVisible()
  await page.getByRole('button', { name: 'Check another file' }).click()
  await expect(view(page, 'start')).toBeVisible()
  await page.waitForTimeout(6000)
  await expect(view(page, 'start')).toBeVisible()
  expect(downloads).toBe(0)
})

test('a file dropped the moment the page appears is not lost', async ({ page }) => {
  await page.addInitScript(() => {
    new MutationObserver((_, watch) => {
      if (!document.querySelector('main')) return
      watch.disconnect()
      const dataTransfer = new DataTransfer()
      dataTransfer.items.add(new File(['words'], 'early.pdf'))
      const init = { dataTransfer, bubbles: true, cancelable: true }
      document.body.dispatchEvent(new DragEvent('drop', init))
    }).observe(document, { childList: true, subtree: true })
  })
  await page.goto('./')
  await expect(heading(page)).toHaveText('This file is not a PDF')
})
