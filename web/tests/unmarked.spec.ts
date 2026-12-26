// Findings with no place on the page to point at.
import { expect, test } from '@playwright/test'
import { checked, heading, inEveryLook, pdf, primary, view } from './helpers'

const KIND = 'Text in the file that the page does not show'
const TITLE = 'This file holds text that the page does not show'

test('a name outside the visible page makes sense without a mark', async ({ page }) => {
  await page.goto('./')
  await checked(page, pdf('cropped'))
  await expect(heading(page)).toHaveText(TITLE)
  await expect(page.locator('.lead')).not.toContainText('marked')
  await expect(page.locator('.item')).toHaveCount(1)
  await expect(page.locator('.item')).toContainText('It cannot be marked on the page.')
  await expect(page.locator('body')).not.toContainText('Eleanor')
  await page.locator('.item-go').click()
  await expect(page.locator('.item')).toHaveAttribute('data-selected', 'true')
  await expect(page.locator('.mark')).toHaveCount(0)
  await expect(page.locator('.page img')).toBeVisible()
  await page.getByRole('button', { name: 'Show the text of spot 1' }).click()
  await expect(page.locator('.evidence')).toHaveText('Eleanor Whitcombe')
  await page.getByText('Details').click()
  await expect(page.locator('.technical')).toContainText('outside the visible page')
  await inEveryLook(page, 'not on the page')
  await page.getByRole('checkbox', { name: 'Remove this too' }).check()
  await primary(page).click()
  await expect(heading(page)).toHaveText('Checked again. The hidden text is gone.')
  await expect(page.locator('.checks li')).toHaveCount(3)
  await expect(page.locator('.compare')).toHaveCount(0)
  await inEveryLook(page, 'fixed without a mark')
})

test('a hundred of the same kind are one entry and one decision', async ({ page }) => {
  await page.goto('./')
  await checked(page, pdf('cropped_100'))
  await expect(heading(page)).toHaveText(TITLE)
  const group = page.locator('.kind')
  await expect(group).toContainText(KIND)
  await expect(group).toContainText('100 places')
  await expect(page.locator('.item')).toHaveCount(0)
  await inEveryLook(page, 'one kind')
  // Each one can still be looked at and left out.
  await group.getByRole('button', { name: 'List each place' }).click()
  await expect(page.locator('.item')).toHaveCount(50)
  const all = group.getByRole('checkbox', { name: 'Remove all of these' })
  await all.check()
  await expect(page.locator('.item').getByRole('checkbox', { checked: true })).toHaveCount(50)
  await page.locator('.item').getByRole('checkbox').first().uncheck()
  await expect(all).toBeChecked({ indeterminate: true })
  await all.check()
  await inEveryLook(page, 'one kind opened')
  await group.getByRole('button', { name: 'Close the list' }).click()
  await expect(page.locator('.item')).toHaveCount(0)
  await page.getByRole('button', { name: 'Show all' }).click()
  await expect(page.locator('.evidence').first()).toHaveText('Eleanor Whitcombe')
  await primary(page).click()
  await expect(view(page, 'fixed')).toBeVisible()
  await expect(heading(page)).toHaveText('Checked again. The hidden text is gone.')
})
