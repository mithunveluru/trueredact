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
  // An answer has no file input of its own. Its button leads back to the start. The page can
  // already be on its way there, so a button that goes away is looked for again.
  const another = page.locator('[data-verdict] .actions .button').last()
  const input = page.locator('input[type=file]')
  await expect(async () => {
    if (!(await input.count())) await another.click({ timeout: 1000 })
    await expect(input).toBeAttached({ timeout: 1000 })
  }).toPass()
  await input.setInputFiles(path)
}

/** Lets go of real files over the page, as a person does with a mouse. */
export async function drop(page: Page, path: string | string[], as?: string) {
  const transfer = await page.evaluateHandle(
    (files) => {
      const data = new DataTransfer()
      for (const { base64, name } of files) {
        const bytes = Uint8Array.from(atob(base64), (letter) => letter.charCodeAt(0))
        data.items.add(new File([bytes], name, { type: 'application/pdf' }))
      }
      return data
    },
    [path].flat().map((one) => ({
      base64: readFileSync(one).toString('base64'),
      name: as ?? one.split('/').pop()!,
    })),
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

/**
 * Milliseconds from the next click to the first frame in which `selector` is there. Timed
 * inside the page, because a stopwatch out here would also count how often the test looks.
 */
export const answerTime = (page: Page, selector: string) =>
  page.evaluate(
    (wanted) =>
      new Promise<number>((resolve) => {
        document.addEventListener(
          'click',
          (event) => {
            const look = () =>
              document.querySelector(wanted)
                ? resolve(performance.now() - event.timeStamp)
                : requestAnimationFrame(look)
            requestAnimationFrame(look)
          },
          { capture: true, once: true },
        )
      }),
    selector,
  )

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
      'h1, h2, p, button, a, summary, li, label, select, figcaption, .wordmark, .sheet, .hero-bar, .item-what, .item-where',
    )) {
      if (element.closest('.marks, .hidden-text, .close-up, .hero-light') || !element.offsetParent)
        continue
      const box = element.getBoundingClientRect()
      const over =
        element.scrollWidth > element.clientWidth + 1 &&
        element.clientWidth > 0 &&
        !element.matches('.sheet')
      // Also cut: what reaches past the edge of a part that hides the rest.
      let [left, right] = [0, edge]
      for (let at = element.parentElement; at; at = at.parentElement) {
        if (getComputedStyle(at).overflowX === 'visible') continue
        const part = at.getBoundingClientRect()
        left = Math.max(left, part.left)
        right = Math.min(right, part.right)
      }
      if (over || box.left < left - 1 || box.right > right + 1)
        problems.push(`${element.tagName} ${element.textContent}`)
    }
    // A picker cuts its own text without telling, so the words are measured next to it.
    for (const select of document.querySelectorAll('select')) {
      const { font, paddingLeft, paddingRight } = getComputedStyle(select)
      const context = document.createElement('canvas').getContext('2d')!
      context.font = font
      const words = select.selectedOptions[0]!.text
      const room = select.clientWidth - parseFloat(paddingLeft) - parseFloat(paddingRight)
      if (context.measureText(words).width > room) problems.push(`picker ${words}`)
    }
    return problems
  })
  expect(cut, state).toEqual([])
}

/**
 * The text size a person has set in the browser, twice the usual one. Every rem grows, and
 * the width of the screen does not. That is not the same as a small screen or a zoom.
 */
export async function doubleText(page: Page) {
  if (page.context().browser()!.browserType().name() === 'chromium') {
    const session = await page.context().newCDPSession(page)
    await session.send('Page.setFontSizes', { fontSizes: { standard: 32, fixed: 26 } })
  } else {
    // Other browsers cannot be told by a test. This comes close, but media queries stay.
    await page.addInitScript(() => {
      const sheet = new CSSStyleSheet()
      sheet.replaceSync('html { font-size: 200% }')
      document.adoptedStyleSheets = [sheet]
    })
  }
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
          if (data.value && ('schema' in data.value || 'report' in data.value))
            store.answers.push(data.value)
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
