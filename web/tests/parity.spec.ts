import { expect, test } from '@playwright/test'
import { existsSync, readdirSync } from 'node:fs'
import { answerOf, choose, FILES, pdf, recordAnswers, view } from './helpers'

test('the browser gives the same answer as the native engine for every file', async ({ page }) => {
  test.setTimeout(300_000)
  await recordAnswers(page)
  await page.goto('./')
  const names = readdirSync(FILES)
    .filter((file) => file.endsWith('.json'))
    .map((file) => file.replace('.json', ''))
  expect(names.length).toBeGreaterThan(20)
  for (const name of names) {
    expect(existsSync(pdf(name))).toBe(true)
    const native = answerOf(name)
    await page.evaluate(() => ((window as unknown as { answers: unknown[] }).answers = []))
    await choose(page, pdf(name))
    await expect(view(page, native.problem ? 'problem' : 'result')).toBeVisible()
    if (native.problem) {
      await expect(page.locator('.problem')).toHaveAttribute('data-code', native.problem)
    } else {
      const [answer] = await page.evaluate(
        () => (window as unknown as { answers: unknown[] }).answers,
      )
      expect(answer, name).toEqual(native)
    }
    await page.locator('.actions .button').last().click()
    if (!native.problem) await expect(view(page, 'start')).toBeVisible()
  }
})
