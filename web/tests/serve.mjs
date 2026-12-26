// Serves dist the way GitHub Pages does: under /trueredact/, no special headers.
import { createReadStream, statSync } from 'node:fs'
import { createServer } from 'node:http'
import { extname, join, normalize } from 'node:path'
import { fileURLToPath } from 'node:url'
import { createGzip } from 'node:zlib'

const TYPES = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.txt': 'text/plain; charset=utf-8',
  '.pdf': 'application/pdf',
  '.png': 'image/png',
  '.woff2': 'font/woff2',
}
const PACK = new Set(['.html', '.js', '.mjs', '.css', '.json', '.svg'])
const dist = join(fileURLToPath(new URL('.', import.meta.url)), '../dist')

createServer((request, response) => {
  const path = decodeURIComponent(new URL(request.url, 'http://x').pathname)
  if (!path.startsWith('/trueredact/')) return response.writeHead(404).end()
  const name = normalize(path.slice('/trueredact/'.length) || 'index.html')
  const file = join(dist, name)
  try {
    if (name.startsWith('..') || !statSync(file).isFile()) throw new Error('missing')
  } catch {
    return response.writeHead(404).end()
  }
  const headers = {
    'content-type': TYPES[extname(file)] ?? 'application/octet-stream',
    'cache-control': 'max-age=600',
  }
  if (PACK.has(extname(file)) && /gzip/.test(request.headers['accept-encoding'] ?? '')) {
    response.writeHead(200, { ...headers, 'content-encoding': 'gzip' })
    createReadStream(file).pipe(createGzip()).pipe(response)
  } else {
    response.writeHead(200, { ...headers, 'content-length': statSync(file).size })
    createReadStream(file).pipe(response)
  }
}).listen(Number(process.argv[2]), '127.0.0.1')
