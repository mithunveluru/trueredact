import AxeBuilder from '@axe-core/playwright'
import { expect, type Page } from '@playwright/test'
import { readFileSync } from 'node:fs'
import type { ScanResult } from '../src/engine/types'

/** Next to the reports, not in them, because Playwright empties that folder. */
export const FILES = 'node_modules/.trueredact-test'

export const pdf = (name: string) => `${FILES}/${name}.pdf`

export const answerOf = (name: string) =>
  JSON.parse(readFileSync(`${FILES}/${name}.json`, 'utf8')) as ScanResult & { problem?: string }

export const view = (page: Page, name: string) => page.locator(`main[data-view="${name}"]`)
export const heading = (page: Page) => page.locator('main:not([hidden]) h1')
export const primary = (page: Page) => page.locator('main .button.primary')

/** Puts warnings of the page into the test report, so a failed load says why. */
export function echoWarnings(page: Page) {
  page.on('console', (message) => {
    if (message.type() === 'warning') console.log(message.text())
  })
}

export const ready = (page: Page) =>
  expect(page.locator('.engine-line')).toHaveAttribute('data-state', 'ready')

export async function choose(page: Page, path: string) {
  // An answer has no file input of its own. Its button leads back to the start.
  const another = page.locator('[data-verdict] .actions .button').last()
  if (await another.isVisible()) await another.click()
  await page.locator('input[type=file]').setInputFiles(path)
}

/** Lets go of a real file over the page, as a person does with a mouse. */
export async function drop(page: Page, path: string, name = path.split('/').pop()!) {
  const transfer = await page.evaluateHandle(
    ([base64, fileName]) => {
      const bytes = Uint8Array.from(atob(base64!), (letter) => letter.charCodeAt(0))
      const data = new DataTransfer()
      data.items.add(new File([bytes], fileName!, { type: 'application/pdf' }))
      return data
    },
    [readFileSync(path).toString('base64'), name],
  )
  // Nobody can let go of a file over a page that is not there yet.
  await expect(page.locator('main:not([hidden])')).toBeVisible()
  await page.dispatchEvent('body', 'dragover', { dataTransfer: transfer })
  await page.dispatchEvent('body', 'drop', { dataTransfer: transfer })
}

export async function checked(page: Page, path: string) {
  await choose(page, path)
  await expect(view(page, 'result')).toBeVisible()
}

export async function startAgain(page: Page) {
  await page.reload()
  await expect(view(page, 'start')).toBeVisible()
}

/** WCAG 2.2 AA, plus the best practice rules of the tool. */
export async function expectAccessible(page: Page, state: string) {
  // Colours on their way from one theme to the other are not what anyone reads.
  await page.waitForFunction(() =>
    document.getAnimations().every(({ playState }) => playState !== 'running'),
  )
  const { violations } = await new AxeBuilder({ page }).analyze()
  const found = violations.map(
    (v) =>
      `${state}: ${v.id} (${v.impact}) ` +
      v.nodes.map((n) => `${n.html} ${n.any.map(({ message }) => message).join()}`).join(' | '),
  )
  expect(found).toEqual([])
}

export async function expectNothingCutOff(page: Page, state: string) {
  const cut = await page.evaluate(() => {
    const wide = document.documentElement
    const problems: string[] = []
    if (wide.scrollWidth > wide.clientWidth) problems.push(`the page scrolls sideways`)
    const edge = wide.clientWidth
    for (const element of document.querySelectorAll<HTMLElement>(
      'h1, h2, p, button, a, summary, li, label, figcaption, .item-what, .item-where',
    )) {
      if (element.closest('.marks, .hidden-text') || !element.offsetParent) continue
      const box = element.getBoundingClientRect()
      const over = element.scrollWidth > element.clientWidth + 1 && element.clientWidth > 0
      if (over || box.left < -1 || box.right > edge + 1)
        problems.push(`${element.tagName} ${element.textContent}`)
    }
    return problems
  })
  expect(cut, state).toEqual([])
}

/** Light, dark and right to left, in the state the page is in now. */
export async function inEveryLook(page: Page, state: string) {
  for (const colorScheme of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme, reducedMotion: 'reduce' })
    await expectAccessible(page, `${state} ${colorScheme}`)
  }
  await expectNothingCutOff(page, state)
  await page.getByRole('combobox').selectOption('ar')
  await expect(page.locator('html')).toHaveAttribute('dir', 'rtl')
  await expectAccessible(page, `${state} right to left`)
  await expectNothingCutOff(page, `${state} right to left`)
  await page.getByRole('combobox').selectOption('en')
  await expect(page.locator('html')).toHaveAttribute('dir', 'ltr')
}

/** Keeps each full answer the engine sends, so tests can compare it with the native one. */
export async function recordAnswers(page: Page) {
  await page.addInitScript(() => {
    const Real = window.Worker
    const store = window as unknown as { answers: unknown[] }
    store.answers = []
    window.Worker = class extends Real {
      constructor(url: string | URL, options?: WorkerOptions) {
        super(url, options)
        this.addEventListener('message', ({ data }: MessageEvent<{ value?: object }>) => {
          if (data.value && 'schema' in data.value) store.answers.push(data.value)
        })
      }
    }
  })
}

/** Changes the engine for one test, to make things go wrong on purpose. */
export async function breakEngine(page: Page, python: string) {
  await page.route('**/engine/*/trueredact.json', async (route) => {
    const source = (await (await route.fetch()).json()) as Record<string, string>
    source['trueredact/session.py'] += `\n\n${python}\n`
    await route.fulfill({ json: source })
  })
}
