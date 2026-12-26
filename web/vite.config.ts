import { createHash } from 'node:crypto'
import { readFileSync, rmSync } from 'node:fs'
import react from '@vitejs/plugin-react'
import { defineConfig, type Plugin } from 'vite'

// A static host cannot send headers, so the policy is a meta tag. The worker inherits it
// because it is started from a blob, see src/engine/workerEngine.ts.
const POLICY = [
  "default-src 'none'",
  "script-src 'self' 'wasm-unsafe-eval'",
  "worker-src 'self' blob:",
  "connect-src 'self'",
  "img-src 'self' blob:",
  "style-src 'self'",
  "font-src 'self'",
  "manifest-src 'self'",
  "base-uri 'none'",
  "form-action 'none'",
].join('; ')

const policy = (): Plugin => ({
  name: 'content-policy',
  apply: 'build',
  transformIndexHtml: {
    order: 'post',
    handler: () => [
      {
        tag: 'meta',
        attrs: { 'http-equiv': 'Content-Security-Policy', content: POLICY },
        injectTo: 'head-prepend',
      },
    ],
  },
})

// The card other sites show for a link needs full addresses. The local program is not on
// the web, so it gets neither the card nor the picture.
const SITE = 'https://mithunveluru.github.io/trueredact/'
const WEB_ONLY = ['engine', 'social.png', 'icon.png']
const card = (): Plugin => ({
  name: 'share-card',
  apply: 'build',
  transformIndexHtml: (html) => {
    const title = /<title>(.*)<\/title>/.exec(html)![1]!
    const description = /name="description"\s+content="([^"]*)"/.exec(html)![1]!
    const meta = (attrs: Record<string, string>) => ({ tag: 'meta', attrs })
    return [
      { tag: 'link', attrs: { rel: 'canonical', href: SITE } },
      { tag: 'link', attrs: { rel: 'apple-touch-icon', href: './icon.png' } },
      meta({ property: 'og:type', content: 'website' }),
      meta({ property: 'og:url', content: SITE }),
      meta({ property: 'og:title', content: title }),
      meta({ property: 'og:description', content: description }),
      meta({ property: 'og:image', content: `${SITE}social.png` }),
      meta({ property: 'og:image:width', content: '1200' }),
      meta({ property: 'og:image:height', content: '630' }),
      meta({
        property: 'og:image:alt',
        content: 'A sentence with a black bar over a name. Light shows the name under the bar.',
      }),
      meta({ name: 'twitter:card', content: 'summary_large_image' }),
    ]
  },
})

// What is made by others comes with its licences, on the website and in the package.
const NOTICES = 'notices.txt'
const notices = (): Plugin => ({
  name: 'notices',
  apply: 'build',
  generateBundle() {
    const source = readFileSync('../THIRD_PARTY_NOTICES', 'utf8')
    this.emitFile({ type: 'asset', fileName: NOTICES, source })
  },
})

const serviceWorker = (): Plugin => ({
  name: 'service-worker',
  apply: 'build',
  enforce: 'post',
  generateBundle(_, bundle) {
    const files = ['./', './icon.svg', './example.pdf', ...Object.keys(bundle)]
      .filter((name) => name !== 'index.html' && name !== NOTICES && !name.endsWith('.map'))
      .sort()
    const source = readFileSync('src/sw.js', 'utf8')
    const html = bundle['index.html']
    const version = createHash('sha256')
      .update(files.join() + source + ('source' in html! ? String(html.source) : ''))
      .digest('hex')
      .slice(0, 12)
    this.emitFile({
      type: 'asset',
      fileName: 'sw.js',
      source: `const VERSION = '${version}'\nconst FILES = ${JSON.stringify(files)}\n${source}`,
    })
  },
})

// `trueredact ui` serves this build with the engine of the computer, so the 25 MB of
// browser engine stay out, and nobody has to download them to build it.
const LOCAL_OUT = '../src/trueredact/app'
const NO_ENGINE = '\0no-engine'
const withoutEngine = (): Plugin => ({
  name: 'without-engine',
  apply: 'build',
  enforce: 'pre',
  resolveId: (id) =>
    id.endsWith('/engine/manifest.json') || id === './manifest.json' ? NO_ENGINE : null,
  load: (id) => (id === NO_ENGINE ? 'export default { version: "", wheel: "", sizes: {} }' : null),
  closeBundle: () => {
    for (const name of WEB_ONLY) rmSync(`${LOCAL_OUT}/${name}`, { recursive: true, force: true })
  },
})

export default defineConfig(({ mode }) => ({
  // Relative, so one build works at /trueredact/ on GitHub Pages and at / in the local program.
  base: './',
  plugins: [
    react(),
    policy(),
    notices(),
    ...(mode === 'program' ? [withoutEngine()] : [card(), serviceWorker()]),
  ],
  worker: { format: 'es', plugins: () => (mode === 'program' ? [withoutEngine()] : []) },
  build: {
    target: ['chrome111', 'firefox115', 'safari16.4'],
    assetsInlineLimit: 0,
    ...(mode === 'program' && { outDir: LOCAL_OUT, emptyOutDir: true }),
  },
}))
