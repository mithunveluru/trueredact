// Prints timings. Run alone on a quiet machine: npx playwright test --project=measure
import { expect, test } from '@playwright/test'
import { loadavg } from 'node:os'
import { choose, pdf, primary, ready, view } from './helpers'

test.use({ serviceWorkers: 'allow' })

test('timings', async ({ page }) => {
  test.setTimeout(600_000)
  const lines = [`machine load ${loadavg()[0]!.toFixed(1)}`]
  const time = async (name: string, action: () => Promise<unknown>) => {
    const start = performance.now()
    await action()
    lines.push(`${name}: ${((performance.now() - start) / 1000).toFixed(2)} s`)
  }
  await time('first visit until ready', async () => {
    await page.goto('./')
    await ready(page)
  })
  await page.evaluate(async () => {
    await navigator.serviceWorker.ready
  })
  await time('second visit until ready', async () => {
    await page.reload()
    await ready(page)
  })
  for (const name of ['fake_redacted', 'ten_pages', 'sixty_pages']) {
    await time(`${name} until the answer`, async () => {
      await choose(page, pdf(name))
      await expect(view(page, 'result')).toBeVisible({ timeout: 300_000 })
    })
    if (name !== 'sixty_pages') {
      await time(`${name} until the fixed copy`, async () => {
        await primary(page).click()
        await expect(view(page, 'fixed')).toBeVisible()
      })
    }
    await page.getByRole('button', { name: 'Check another file' }).click()
  }
  await page.reload()
  await time('warm start with a 10 page file already chosen', async () => {
    await choose(page, pdf('ten_pages'))
    await expect(view(page, 'result')).toBeVisible()
  })
  console.log(lines.join('\n'))
})
