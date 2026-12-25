import { expect, test, type Page } from '@playwright/test'
import { heading, pdf, view, ready } from './helpers'

/** Moves with Tab only, as someone without a mouse has to. */
async function tabTo(page: Page, name: string | RegExp, role: 'button' | 'slider' = 'button') {
  const target = page.getByRole(role, { name }).first()
  for (let i = 0; i < 40; i++) {
    if (await target.evaluate((element) => element === document.activeElement)) {
      const outline = await target.evaluate((element) => getComputedStyle(element).outlineStyle)
      expect(outline).not.toBe('none')
      return
    }
    await page.keyboard.press('Tab')
  }
  throw new Error(`${String(name)} cannot be reached with Tab`)
}

test('the whole path works with the keyboard alone', async ({ page, browserName }) => {
  // Safari only tabs to buttons with a system setting that Playwright cannot turn on.
  test.skip(browserName === 'webkit', 'Tab skips buttons in WebKit by default')
  // Playwright needs a moment before it can catch the window for a file, so it starts here.
  const chooser = page.waitForEvent('filechooser')
  await page.goto('./')
  await ready(page)

  await tabTo(page, /Black bar/, 'slider')
  const bar = page.getByRole('slider')
  await page.keyboard.press('ArrowRight')
  await expect(bar).toHaveAttribute('aria-valuenow', '10')
  await page.keyboard.press('End')
  await expect(bar).toHaveAttribute('aria-valuetext', /Maria Keller/)

  await tabTo(page, 'Choose a PDF')
  await page.keyboard.press('Enter')
  await (await chooser).setFiles(pdf('fake_redacted'))
  await expect(heading(page)).toHaveText('1 hidden word can still be read')
  await expect(heading(page)).toBeFocused()

  await tabTo(page, 'Show the text of spot 1')
  await page.keyboard.press('Space')
  await expect(page.locator('.evidence')).toHaveText('SECRET-DATA-42')
  // Back up to the main action, which comes first on the page.
  const main = page.getByRole('button', { name: 'Download fixed copy' })
  for (let i = 0; i < 20; i++) {
    if (await main.evaluate((element) => element === document.activeElement)) break
    await page.keyboard.press('Shift+Tab')
  }
  const download = page.waitForEvent('download')
  await page.keyboard.press('Enter')
  await download
  await expect(heading(page)).toHaveText('Checked again. The hidden text is gone.')
  await expect(heading(page)).toBeFocused()
  await tabTo(page, 'Check another file')
  await page.keyboard.press('Enter')
  await expect(view(page, 'start')).toBeVisible()
})

test('the black bar can be dragged aside', async ({ page }) => {
  await page.goto('./')
  const bar = page.getByRole('slider')
  const box = (await bar.boundingBox())!
  await page.mouse.move(box.x + 10, box.y + box.height / 2)
  await page.mouse.down()
  await page.mouse.move(box.x + 10 + box.width / 2, box.y + box.height / 2, { steps: 5 })
  await page.mouse.up()
  const open = Number(await bar.getAttribute('aria-valuenow'))
  expect(open).toBeGreaterThan(40)
  expect(open).toBeLessThan(60)
})
