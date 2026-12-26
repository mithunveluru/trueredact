// The picture under "After" is the file that was downloaded, and nothing else.
import { expect, test, type Page } from '@playwright/test'
import { execFileSync } from 'node:child_process'
import { checked, choose, expectNothingCutOff, pdf, primary, view } from './helpers'
import { python } from './setup'

const KINDS = [
  'fake_redacted',
  'white_text',
  'picture_over_name',
  'white_box',
  'black_highlight',
  'real-chrome-styles',
]

const after = (page: Page) => page.locator('.close-up').last()

/** Everything that can be seen over the picture. */
const over = (page: Page) =>
  after(page).evaluate((frame) =>
    [...frame.querySelectorAll('.page > :not(img), .page > :not(img) *')]
      .filter((element) => {
        for (let at: Element | null = element; at; at = at.parentElement) {
          const { visibility, opacity, display } = getComputedStyle(at)
          if (visibility === 'hidden' || opacity === '0' || display === 'none') return false
        }
        return true
      })
      .map(({ className }) => className),
  )

async function fixed(page: Page, name: string) {
  await checked(page, pdf(name))
  const download = page.waitForEvent('download')
  await primary(page).click()
  const path = await (await download).path()
  await expect(after(page).locator('img')).toBeVisible()
  return path
}

/** The first page with a spot, drawn from the file with the library itself. */
const draw = (path: string, page: number, width: number) =>
  execFileSync(
    python(),
    [
      '-c',
      `import sys, pymupdf
page = pymupdf.open(sys.argv[1])[int(sys.argv[2]) - 1]
size = int(sys.argv[3]) / page.rect.width
sys.stdout.buffer.write(page.get_pixmap(matrix=pymupdf.Matrix(size, size)).tobytes("png"))`,
      path,
      String(page),
      String(width),
    ],
    { maxBuffer: 50_000_000 },
  ).toString('base64')

/**
 * How many points of the window differ from the same part of the file. The drawing of the
 * file takes the place of the picture in the page, with nothing else to be seen, so both are
 * scaled and rounded in the same way.
 */
async function difference(page: Page, path: string) {
  const picture = after(page).locator('img')
  const { pageNumber, natural, shown } = await picture.evaluate((image: HTMLImageElement) => ({
    pageNumber: Number(/\d+/.exec(image.alt)![0]),
    natural: image.naturalWidth,
    shown: image.src,
  }))
  const seen = await after(page).screenshot()
  await picture.evaluate(
    async (image: HTMLImageElement, file) => {
      for (const other of document.querySelectorAll<HTMLElement>('body *'))
        if (!other.contains(image)) other.style.visibility = 'hidden'
      const bytes = Uint8Array.from(atob(file), (letter) => letter.charCodeAt(0))
      image.src = URL.createObjectURL(new Blob([bytes], { type: 'image/png' }))
      await image.decode()
    },
    draw(path, pageNumber, natural),
  )
  const wanted = await after(page).screenshot()
  await picture.evaluate(async (image: HTMLImageElement, shown) => {
    for (const other of document.querySelectorAll<HTMLElement>('body *'))
      other.style.visibility = ''
    image.src = shown
    await image.decode()
  }, shown)
  const other = await page.context().newPage()
  try {
    return await other.evaluate(
      async (shots) => {
        const [a, b] = await Promise.all(
          shots.map(async (data) => {
            const image = new Image()
            image.src = `data:image/png;base64,${data}`
            await image.decode()
            const canvas = document.createElement('canvas')
            canvas.width = image.width
            canvas.height = image.height
            const context = canvas.getContext('2d')!
            context.drawImage(image, 0, 0)
            return context.getImageData(0, 0, canvas.width, canvas.height)
          }),
        )
        if (a!.width !== b!.width || a!.height !== b!.height) return Infinity
        let different = 0
        for (let i = 0; i < a!.data.length; i += 4)
          if ([0, 1, 2].some((c) => Math.abs(a!.data[i + c]! - b!.data[i + c]!) > 8)) different++
        return different
      },
      [seen.toString('base64'), wanted.toString('base64')],
    )
  } finally {
    await other.close()
  }
}

for (const name of KINDS) {
  test(`after looks like the downloaded file: ${name}`, async ({ page }) => {
    await page.goto('./')
    const path = await fixed(page, name)
    await after(page).scrollIntoViewIfNeeded()
    // It is in view now, so the letters fall and are taken away. Before that nothing lies
    // over the file for a moment either, which would be too early for the picture.
    await expect(page.locator('.falling')).toHaveCount(0)
    expect(await over(page)).toEqual([])
    expect(await difference(page, path)).toBe(0)
    // The comparison itself can tell: the page before the fix has the words or the box.
    await after(page).evaluate((frame) => {
      const mark = document.createElement('i')
      mark.style.cssText =
        'position:absolute;left:40%;top:40%;width:20px;height:10px;background:red'
      frame.append(mark)
    })
    expect(await difference(page, path)).toBeGreaterThan(100)
  })
}

test('nothing lies over the file before the letters fall, and nothing when they are stopped', async ({
  page,
}) => {
  // Nobody has scrolled to it, or the tab is in the background: it never comes into view.
  await page.addInitScript(() => {
    window.IntersectionObserver = class {
      observe() {}
      disconnect() {}
    } as unknown as typeof IntersectionObserver
  })
  await page.goto('./')
  await fixed(page, 'white_text')
  expect(await over(page)).toEqual([])
})

test('letters that are stopped halfway leave nothing behind', async ({ page }) => {
  // Stopped from inside the page, because it is over before a busy test looks again.
  await page.addInitScript(() => {
    const look = () => {
      const falling = document.querySelector('.falling[data-playing]')
      const parts = falling?.getAnimations({ subtree: true }) ?? []
      for (const part of parts) part.pause()
      if (parts.length) document.documentElement.dataset.stopped = String(parts.length)
      else requestAnimationFrame(look)
    }
    requestAnimationFrame(look)
  })
  await page.goto('./')
  await fixed(page, 'white_text')
  await after(page).scrollIntoViewIfNeeded()
  await expect(page.locator('html')).toHaveAttribute('data-stopped', /[1-9]/)
  await expect.poll(() => over(page), { timeout: 3000 }).toEqual([])
})

test('with reduced motion nothing lies over the file at any time', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await page.goto('./')
  await fixed(page, 'white_text')
  await after(page).scrollIntoViewIfNeeded()
  expect(await over(page)).toEqual([])
  await page.waitForTimeout(300)
  expect(await over(page)).toEqual([])
})

test('text without a box is not called text under a box', async ({ page }) => {
  await page.goto('./')
  for (const name of ['white_text', 'picture_over_name']) {
    await checked(page, pdf(name))
    await page.getByText('Details').click()
    await expect(page.locator('main')).toContainText('Hidden text with no box over it')
    await expect(page.locator('.lead')).toContainText('can copy these hidden words')
    await expect(page.locator('main')).not.toContainText(/under (a|the) box/i)
  }
  await checked(page, pdf('two_boxes'))
  await expect(page.locator('.lead')).toContainText('can copy what is under the boxes')
  await expect(page.locator('.item-what')).toHaveText(['Text under a box', 'Text under a box'])
})

test('words taken out of the title are not passed over', async ({ page }) => {
  await page.goto('./')
  await checked(page, pdf('name_in_title'))
  await primary(page).click()
  await expect(view(page, 'fixed')).toBeVisible()
  await expect(page.locator('.checks')).toContainText('All other text on the pages is still there')
  await expect(page.locator('.proof')).toContainText(
    'Titles, notes and bookmarks that held the removed words can have gaps now.',
  )
  await expectNothingCutOff(page, 'proof')
})

test('a file that only has the name of a PDF gets advice that helps', async ({ page }) => {
  await page.goto('./')
  await choose(page, pdf('photo_named'))
  const lead = page.locator('.problem .lead')
  await expect(lead).toContainText('is named .pdf, but it is something else inside')
  await expect(lead).not.toContainText('Choose a file that ends in .pdf')
  await choose(page, pdf('photo_named').replace('photo_named.pdf', 'letter.docx'))
  await expect(lead).toContainText('Choose a file that ends in .pdf')
})

test('the box in the example that hides nothing is explained', async ({ page }) => {
  const line = page.getByText('The black box without a number was redacted properly')
  await page.goto('./')
  await page.getByRole('button', { name: 'Try an example' }).click()
  await expect(view(page, 'result')).toBeVisible()
  await expect(line).toBeVisible()
  // A file of the visitor is not the example, whatever its name is.
  await checked(page, 'public/example.pdf')
  await expect(line).toHaveCount(0)
})
