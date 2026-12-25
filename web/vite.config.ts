import { createHash } from 'node:crypto'
import { readFileSync } from 'node:fs'
import react from '@vitejs/plugin-react'
import { defineConfig, type Plugin } from 'vite'

// GitHub Pages serves the site from /trueredact/, the local program from /.
const base = process.env.TRUEREDACT_BASE ?? '/'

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

const serviceWorker = (): Plugin => ({
  name: 'service-worker',
  apply: 'build',
  enforce: 'post',
  generateBundle(_, bundle) {
    const files = ['./', './icon.svg', './example.pdf', ...Object.keys(bundle)]
      .filter((name) => name !== 'index.html' && !name.endsWith('.map'))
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

export default defineConfig({
  base,
  plugins: [react(), policy(), serviceWorker()],
  worker: { format: 'es' },
  build: { target: ['chrome111', 'firefox115', 'safari16.4'], assetsInlineLimit: 0 },
})
