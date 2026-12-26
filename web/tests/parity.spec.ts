import { expect, test } from '@playwright/test'
import { existsSync, readdirSync, readFileSync } from 'node:fs'
import { answerOf, checked, choose, FILES, pdf, primary, recordAnswers, view } from './helpers'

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

// The search for old pictures draws with a device of its own, which nothing else here uses.
for (const name of ['scan_shown_twice', 'scan_still_named']) {
  test(`the browser fixes a scan like the native engine: ${name}`, async ({ page }) => {
    const { shows, ...native } = JSON.parse(readFileSync(`${FILES}/${name}.fix`, 'utf8')) as {
      shows: number[]
    }
    await recordAnswers(page)
    await page.goto('./')
    await checked(page, pdf(name))
    await page.evaluate(() => ((window as unknown as { answers: unknown[] }).answers = []))
    await primary(page).click()
    await expect(view(page, 'fixed')).toBeVisible()
    const [answer] = await page.evaluate(
      () => (window as unknown as { answers: { report: object }[] }).answers,
    )
    expect(answer!.report).toEqual(native)
    expect(native).toMatchObject({ ok: true, pictures: shows })
    await expect(page.locator('.elsewhere')).toHaveCount(shows.length)
    await expect(page.locator('.fixed')).toHaveAttribute(
      'data-verdict',
      shows.length ? 'uncertain' : 'clean',
    )
  })
}
