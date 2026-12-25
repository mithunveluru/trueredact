import { expect, test } from '@playwright/test'
import { readFileSync } from 'node:fs'
import { LANGUAGES, type Language } from '../src/i18n/names'
import { choose, expectNothingCutOff, heading, pdf, primary, view } from './helpers'

const codes = Object.keys(LANGUAGES) as Language[]
const messages = (code: Language) =>
  JSON.parse(readFileSync(`src/i18n/locales/${code}.json`, 'utf8')) as Record<string, string>

test('every language fits in every main state', async ({ page }) => {
  await page.goto('./')
  const pick = async (code: Language) => {
    await page.getByRole('combobox').selectOption(code)
    await expect(page.locator('html')).toHaveAttribute('lang', code)
  }
  const inEveryLanguage = async (state: string, title?: string) => {
    for (const code of codes) {
      await pick(code)
      if (title) await expect(heading(page)).toHaveText(messages(code)[title]!)
      await expectNothingCutOff(page, `${state} in ${code}`)
    }
  }
  await inEveryLanguage('start', 'start.title')
  await choose(page, 'public/example.pdf')
  await expect(view(page, 'result')).toBeVisible()
  await inEveryLanguage('leak')
  await primary(page).click()
  await expect(view(page, 'fixed')).toBeVisible()
  await inEveryLanguage('fixed', 'fixed.title')
  await page.locator('.actions .button').last().click()
  await choose(page, pdf('scanned'))
  await expect(view(page, 'result')).toBeVisible()
  await inEveryLanguage('uncertain', 'result.uncertain')
  await page.locator('.actions .button').last().click()
  await choose(page, pdf('not_pdf'))
  await inEveryLanguage('problem', 'problem.not_pdf.title')
})

test('the browser language is used, and a choice is remembered', async ({ browser }, info) => {
  const context = await browser.newContext({ ...info.project.use, locale: 'pt-PT' })
  const page = await context.newPage()
  await page.goto('./')
  await expect(page.locator('html')).toHaveAttribute('lang', 'pt-BR')
  await page.getByRole('combobox').selectOption('ar')
  await expect(page.locator('html')).toHaveAttribute('dir', 'rtl')
  await page.reload()
  await expect(page.locator('html')).toHaveAttribute('lang', 'ar')
  await expect(page.locator('html')).toHaveAttribute('dir', 'rtl')
  await context.close()
})

test('the smallest screens and doubled text fit', async ({ page }) => {
  // 320 px is also what 640 px becomes at 200 percent zoom.
  await page.setViewportSize({ width: 320, height: 640 })
  await page.goto('./')
  for (const code of codes) {
    await page.getByRole('combobox').selectOption(code)
    await expect(page.locator('html')).toHaveAttribute('lang', code)
    await expectNothingCutOff(page, `start in ${code} at 320`)
  }
  await choose(page, 'public/example.pdf')
  await expect(view(page, 'result')).toBeVisible()
  for (const code of codes) {
    await page.getByRole('combobox').selectOption(code)
    await expect(page.locator('html')).toHaveAttribute('lang', code)
    await expectNothingCutOff(page, `leak in ${code} at 320`)
  }
})
