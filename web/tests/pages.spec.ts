import { expect, test, type Page } from '@playwright/test'
import { readFileSync } from 'node:fs'
import { LANGUAGES, type Language } from '../src/i18n/names'
import {
  checked,
  drop,
  expectNothingCutOff,
  heading,
  inEveryLook,
  primary,
  ready,
  view,
} from './helpers'

const SITE = 'https://mithunveluru.github.io/trueredact/'
const PAGES = {
  guide: { link: 'How to redact a PDF', title: 'How to redact a PDF properly' },
  limits: { link: 'What this check cannot do', title: 'What this check cannot do' },
  privacy: { link: 'Privacy', title: 'Privacy' },
}
const codes = Object.keys(LANGUAGES) as Language[]
const messages = (code: Language) =>
  JSON.parse(readFileSync(`src/i18n/locales/${code}.json`, 'utf8')) as Record<string, string>

const title = (page: Page) => page.locator('main[data-info] h1')

for (const [name, { link, title: words }] of Object.entries(PAGES)) {
  test(`${name} opens from the footer and can be read by everyone`, async ({ page }) => {
    await page.goto('./')
    await page.locator('footer').getByRole('link', { name: link }).click()
    await expect(title(page)).toHaveText(words)
    await expect(title(page)).toBeFocused()
    await expect(page).toHaveTitle(`${words} | TrueRedact`)
    await expect(heading(page).filter({ visible: true })).toHaveCount(1)
    await inEveryLook(page, name)
    for (const width of [page.viewportSize()!.width, 320]) {
      await page.setViewportSize({ width, height: 740 })
      for (const code of codes) {
        await page.getByRole('combobox').selectOption(code)
        await expect(title(page)).toHaveText(messages(code)[`${name}.title`]!)
        await expectNothingCutOff(page, `${name} in ${code} at ${width}`)
      }
    }
  })
}

test('the limits are one step from the answer, and the answer stays', async ({ page }) => {
  await page.goto('./')
  await checked(page, 'public/example.pdf')
  await page.getByRole('button', { name: 'Show all' }).click()
  const limits = page.locator('main').getByRole('link', { name: PAGES.limits.link })
  await limits.click()
  await expect(title(page)).toHaveText(PAGES.limits.title)
  await expect(page.getByText('Up to 50 MB and 500 pages.')).toBeVisible()
  await expect(page.getByText('Words drawn as shapes.')).toBeVisible()
  await page.getByRole('link', { name: 'Back to the checker' }).click()
  await expect(view(page, 'result')).toBeVisible()
  await expect(heading(page)).toBeFocused()
  await expect(page.locator('.evidence').first()).toHaveText('Maria Keller')
  await limits.click()
  await page.goBack()
  await expect(view(page, 'result')).toBeVisible()
  await primary(page).click()
  await expect(view(page, 'fixed')).toBeVisible()
  await limits.click()
  await expect(title(page)).toHaveText(PAGES.limits.title)
})

test('a page has its own address, and takes a file', async ({ page }) => {
  await page.goto('./#guide')
  await expect(title(page)).toHaveText(PAGES.guide.title)
  await page.locator('main[data-info] input[type=file]').setInputFiles('public/example.pdf')
  await expect(heading(page)).toHaveText('6 hidden words can still be read')
  await page.goto('./#privacy')
  await drop(page, 'public/example.pdf')
  await expect(heading(page)).toHaveText('6 hidden words can still be read')
  await expect(page.locator('.page img')).toBeVisible()
  // Anything else after the # is the start page.
  await page.goto('./#constructor')
  await expect(page.locator('main[data-info]')).toHaveCount(0)
})

test('a check that ends behind a page does not disturb the reader', async ({ page }) => {
  await page.goto('./')
  await drop(page, 'public/example.pdf')
  await page.locator('footer').getByRole('link', { name: PAGES.guide.link }).click()
  await expect(title(page)).toBeFocused()
  await expect(view(page, 'result')).toBeAttached()
  await expect(title(page)).toBeFocused()
  await page.getByRole('link', { name: 'Back to the checker' }).click()
  await expect(heading(page)).toHaveText('6 hidden words can still be read')
  await expect
    .poll(() => page.locator('.page img').evaluate((image: HTMLImageElement) => image.naturalWidth))
    .toBeGreaterThan(300)
})

test('the licences of what others made are one step away', async ({ page }) => {
  await page.goto('./')
  await page.getByRole('link', { name: 'Licences' }).click()
  await expect(page.getByText('THIRD PARTY NOTICES FOR TRUEREDACT')).toBeVisible()
  for (const part of ['PyMuPDF', 'Pyodide', 'React', 'Public Sans', 'Courier Prime'])
    await expect(page.locator('body')).toContainText(part)
})

test.describe('with the offline copy', () => {
  test.use({ serviceWorkers: 'allow' })

  test('what other sites keep on the same address is not used and not deleted', async ({
    page,
  }) => {
    // Made before ours, so a search in all caches would find it first.
    await page.route('**/before', (route) => route.fulfill({ body: 'another site' }))
    await page.goto('./before')
    await page.evaluate(async () => {
      const other = await caches.open('another-site')
      for (const path of ['./icon.svg', './', './missing.svg'])
        await other.put(path, new Response('not ours'))
    })
    await page.unroute('**/before')
    await page.goto('./')
    await ready(page)
    await page.evaluate(async () => {
      await navigator.serviceWorker.ready
    })
    await page.reload()
    await ready(page)
    const read = (path: string) =>
      page.evaluate(async (address) => {
        const answer = await fetch(address)
        return `${answer.status} ${await answer.text()}`
      }, path)
    expect(await read('./icon.svg')).toMatch(/^200 <svg/)
    expect(await read('./missing.svg')).toBe('404 ')
    expect(await page.evaluate(() => caches.keys())).toContain('another-site')
  })

  test('only the language and the app itself stay in the browser', async ({ page, context }) => {
    await page.goto('./')
    await page.evaluate(async () => {
      await navigator.serviceWorker.ready
    })
    const kept = () =>
      page.evaluate(async () => {
        const saved: string[] = []
        for (const name of await caches.keys())
          for (const { url } of await (await caches.open(name)).keys())
            saved.push(new URL(url).pathname)
        return {
          saved,
          local: Object.entries(localStorage),
          session: sessionStorage.length,
          databases: (await indexedDB.databases()).length,
        }
      })
    await page.getByRole('combobox').selectOption('fr')
    await expect(page.locator('html')).toHaveAttribute('lang', 'fr')
    await drop(page, 'public/example.pdf', 'very-private-name.pdf')
    await expect(view(page, 'result')).toBeVisible()
    const download = page.waitForEvent('download')
    await primary(page).click()
    await download
    await expect(view(page, 'fixed')).toBeVisible()
    const { saved, ...rest } = await kept()
    expect(rest).toEqual({ local: [['trueredact-language', 'fr']], session: 0, databases: 0 })
    expect(saved.length).toBeGreaterThan(5)
    const files =
      /^\/trueredact\/($|icon\.svg$|example\.pdf$|old-browser\.js$|assets\/[^/]+$|engine\/)/
    expect(saved.filter((path) => !files.test(path))).toEqual([])
    expect(await context.cookies()).toEqual([])
  })
})

test('the card for a link is complete and its pictures are there', async ({ page }) => {
  await page.goto('./')
  const content = (name: string) =>
    page.locator(`meta[property="${name}"], meta[name="${name}"]`).getAttribute('content')
  expect(await content('og:title')).toBe('TrueRedact. See what your black boxes are hiding.')
  expect(await content('og:description')).toBe(await content('description'))
  expect(await content('og:url')).toBe(SITE)
  const sizes = []
  const card = (await content('og:image'))!
  expect(card.startsWith(SITE)).toBe(true)
  const icons = page.locator('link[rel="icon"], link[rel="apple-touch-icon"]')
  const addresses = await icons.evaluateAll((all) => all.map((a) => (a as HTMLLinkElement).href))
  expect(addresses).toHaveLength(2)
  for (const address of [card.replace(SITE, './'), ...addresses]) {
    sizes.push(
      await page.evaluate(async (src) => {
        const image = new Image()
        image.src = src
        await image.decode()
        return image.naturalWidth
      }, address),
    )
  }
  expect(sizes[0]).toBe(1200)
  expect(sizes).toContain(180)
})

test('no sentence promises that a file is safe', () => {
  const words = JSON.stringify(messages('en'))
  expect(words).not.toMatch(/\b(safe|safely|secure|guaranteed?|100 ?%|100 percent)\b/i)
})
