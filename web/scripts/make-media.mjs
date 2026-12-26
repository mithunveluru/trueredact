// Takes the pictures for links, the home screen and the README from the built app.
// Run npm run build first, then this. Needs ffmpeg and the Chromium of Playwright.
/* global document, setTimeout, window */
import { execFileSync, spawn } from 'node:child_process'
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { chromium } from '@playwright/test'

const web = join(dirname(fileURLToPath(import.meta.url)), '..')
const media = join(web, '../docs/media')
const PORT = 4191
const address = `http://127.0.0.1:${PORT}/trueredact/`
const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms))

const frames = mkdtempSync(join(tmpdir(), 'trueredact-media-'))
mkdirSync(media, { recursive: true })
const server = spawn(process.execPath, [join(web, 'tests/serve.mjs'), String(PORT)])
await wait(500)
const browser = await chromium.launch()
const open = async (width, height) => {
  const page = await browser.newPage({
    viewport: { width, height },
    locale: 'en-US',
    colorScheme: 'light',
    serviceWorkers: 'block',
    // For the styles of the picture for links. The app works the same without it.
    bypassCSP: true,
  })
  await page.goto(address)
  return page
}

async function socialPicture() {
  const page = await open(1200, 630)
  await page.locator('.hero-window').waitFor()
  await page.addStyleTag({
    content: `
      .language, .drop-actions, .promise, .footer, .lead { display: none !important }
      #root { max-width: none; padding: 48px 72px; min-height: 0 }
      .wordmark { font-size: 34px } .main { padding-block: 28px 0 }
      h1 { font-size: 76px !important; max-width: 17ch }
      .drop { margin-top: 44px; padding: 52px 56px } .hero { font-size: 46px }`,
  })
  await page.evaluate(() => {
    for (const animation of document.getAnimations()) {
      animation.pause()
      animation.currentTime = 700 + 4600 * 0.5
    }
  })
  await page.evaluate(() => document.fonts.ready)
  await page.screenshot({ path: join(web, 'public/social.png') })
  await page.close()
}

async function homeScreenIcon() {
  const page = await browser.newPage({ viewport: { width: 180, height: 180 } })
  const icon = readFileSync(join(web, 'public/icon.svg'), 'utf8')
  await page.setContent(
    `<style>body{margin:0;background:#f3f5f7}svg{display:block;margin:14px;width:152px}</style>${icon}`,
  )
  await page.screenshot({ path: join(web, 'public/icon.png') })
  await page.close()
}

/** A pointer, because a recording does not show one. Nothing else is added to the app. */
async function pointer(page) {
  await page.evaluate(() => {
    const dot = document.createElement('div')
    dot.style.cssText =
      'position:fixed;z-index:9;left:0;top:0;width:18px;height:18px;margin:-9px;border-radius:50%;' +
      'background:#2b3fd6;opacity:.75;pointer-events:none;transform:translate(700px,560px);' +
      'transition:transform 500ms ease-in-out'
    document.body.append(dot)
    window.pointAt = (x, y) => (dot.style.transform = `translate(${x}px,${y}px)`)
  })
  return async (target) => {
    const box = await target.boundingBox()
    await page.evaluate(
      ([x, y]) => window.pointAt(x, y),
      [box.x + box.width / 2, box.y + box.height / 2],
    )
    await wait(650)
    await target.click()
  }
}

async function demo() {
  // One visit before, so that the engine comes from the browser's cache while recording.
  const page = await open(1000, 700)
  const ready = page.locator('.engine-line[data-state=ready]')
  await ready.waitFor({ timeout: 120_000 })
  const shots = []
  const session = await page.context().newCDPSession(page)
  session.on('Page.screencastFrame', ({ data, metadata, sessionId }) => {
    const file = join(frames, `${String(shots.length).padStart(4, '0')}.png`)
    writeFileSync(file, Buffer.from(data, 'base64'))
    shots.push({ file, at: metadata.timestamp })
    void session.send('Page.screencastFrameAck', { sessionId })
  })
  await page.reload()
  const press = await pointer(page)
  await session.send('Page.startScreencast', { format: 'png' })
  await page.locator('.hero-light[data-resting]').waitFor()
  await ready.waitFor()
  await press(page.getByRole('button', { name: 'Try an example' }))
  await page.locator('main[data-view=result] .page img').waitFor()
  await wait(2300)
  await press(page.getByRole('button', { name: 'Show all' }))
  await wait(1000)
  await page.evaluate(() => window.pointAt(550, 640))
  await wait(1300)
  await page.screenshot({ path: join(media, 'demo.png') })
  await press(page.getByRole('button', { name: 'Download fixed copy' }))
  await page.locator('main[data-view=fixed] .close-up img').nth(1).waitFor()
  await wait(3500)
  await session.send('Page.stopScreencast')
  const end = shots.at(-1).at + 1.5
  const list = shots.map(({ file, at }, i) => {
    const next = shots[i + 1]?.at ?? end
    return `file '${file}'\nduration ${Math.max(next - at, 0.001).toFixed(3)}`
  })
  const script = join(frames, 'list.txt')
  writeFileSync(script, [...list, `file '${shots.at(-1).file}'`].join('\n'))
  const filter =
    'fps=20,split[a][b];[a]palettegen=max_colors=256[p];' +
    '[b][p]paletteuse=dither=none:diff_mode=rectangle'
  execFileSync(
    'ffmpeg',
    ['-v', 'error', '-y', '-f', 'concat', '-safe', '0', '-i', script, '-lavfi', filter].concat([
      '-loop',
      '0',
      join(media, 'demo.gif'),
    ]),
    { stdio: 'inherit' },
  )
  await page.close()
}

try {
  await socialPicture()
  await homeScreenIcon()
  await demo()
} finally {
  await browser.close()
  server.kill()
  rmSync(frames, { recursive: true, force: true })
}
