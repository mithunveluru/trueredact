/// <reference lib="webworker" />
import bridgeSource from './bridge.py?raw'
import manifest from './manifest.json'
import type { Reply, Request } from './protocol'

const scope = self as unknown as DedicatedWorkerGlobalScope
const CACHE = `trueredact-engine-${manifest.version}`
const PACKED = '.gz.bin'

interface Bridge {
  open_file(data: Uint8Array, maxPages: number, maxBytes: number): string
  scan_page(page: number): string
  result(): string
  render(page: number, width: number, copy: string): PyBytes | undefined
  fix(
    include: string,
    maxPages: number,
    maxBytes: number,
    progress: (done: number, total: number) => void,
  ): PyTuple
  close_file(): void
}
interface PyBytes {
  toJs(): Uint8Array<ArrayBuffer>
  destroy(): void
}
interface PyTuple {
  get(index: 0): string
  get(index: 1): PyBytes | undefined
  destroy(): void
}

/** The few parts of the runtime used here. */
interface Runtime {
  FS: { mkdirTree(path: string): void; writeFile(path: string, text: string): void }
  globals: { get(name: 'dict'): () => { get(name: string): unknown } }
  loadPackage(url: string, options: { checkIntegrity: boolean }): Promise<unknown>
  runPython(source: string, options?: { globals: object }): unknown
}

let bridge: Bridge | undefined

const post = (reply: Reply, transfer: Transferable[] = []) => scope.postMessage(reply, transfer)

/** Reads one engine file from our own cache, or downloads and keeps it. */
async function download(url: string, cache: Cache | null, onBytes: (n: number) => void) {
  const saved = await cache?.match(url)
  if (saved) {
    const data = await saved.arrayBuffer()
    onBytes(data.byteLength)
    return data
  }
  const response = await fetch(url)
  if (!response.ok || !response.body) throw new Error(`${response.status} for ${url}`)
  const chunks: Uint8Array<ArrayBuffer>[] = []
  const reader = response.body.getReader()
  for (;;) {
    const { done, value } = await reader.read()
    if (done) break
    chunks.push(value)
    onBytes(value.byteLength)
  }
  const type = response.headers.get('content-type') ?? 'application/octet-stream'
  const blob = new Blob(chunks, { type })
  // A full disk or a private window must not stop the check itself.
  await cache?.put(url, new Response(blob, { headers: { 'content-type': type } })).catch(() => {})
  return blob.arrayBuffer()
}

const unpack = (data: ArrayBuffer) =>
  new Response(new Blob([data]).stream().pipeThrough(new DecompressionStream('gzip'))).arrayBuffer()

async function load(base: string) {
  const cache = await caches.open(CACHE).catch(() => null)
  const total = Object.values(manifest.sizes).reduce((sum, size) => sum + size, 0)
  let loaded = 0
  let reported = 0
  const onBytes = (n: number) => {
    loaded += n
    if (loaded - reported > 200_000 || loaded >= total) {
      reported = loaded
      post({ progress: loaded })
    }
  }
  const files = new Map<string, ArrayBuffer>()
  const get = async (name: string) => {
    const data = await download(base + name, cache, onBytes)
    if (name.endsWith(PACKED)) files.set(name.slice(0, -PACKED.length), await unpack(data))
    else files.set(name, data)
  }
  // The library is most of the download. The runtime starts while it is still coming.
  const library = get(manifest.wheel)
  const runtime = Promise.all(
    Object.keys(manifest.sizes)
      .filter((name) => name !== manifest.wheel)
      .map(get),
  )
  // Said when all files are here, not at the last expected byte: a file can have another size.
  void Promise.all([library, runtime]).then(
    () => post({ progress: total }),
    () => {
      // Whoever waits for them below hears about it.
    },
  )
  await runtime

  // The runtime asks for its files by address. Hand it the ones we already hold.
  const realFetch = scope.fetch.bind(scope)
  scope.fetch = (input, init) => {
    const url = input instanceof Request ? input.url : String(input)
    const name = url.startsWith(base) ? url.slice(base.length) : ''
    const data = files.get(name)
    if (!data) return realFetch(input, init)
    files.delete(name)
    const type = name.endsWith('.wasm') ? 'application/wasm' : 'application/octet-stream'
    return Promise.resolve(new Response(data, { headers: { 'content-type': type } }))
  }

  const source = JSON.parse(new TextDecoder().decode(files.get('trueredact.json'))) as Record<
    string,
    string
  >
  const { loadPyodide } = (await import(/* @vite-ignore */ `${base}pyodide.mjs`)) as {
    loadPyodide: (options: object) => Promise<Runtime>
  }
  const pyodide = await loadPyodide({
    indexURL: base,
    lockFileContents: {
      info: {
        abi_version: '2025_0',
        arch: 'wasm32',
        platform: 'emscripten_4_0_9',
        python: '3.13.2',
        version: '0.29.5',
      },
      packages: {},
    },
    packageBaseUrl: base,
  })
  await library
  await pyodide.loadPackage(base + manifest.wheel, { checkIntegrity: false })
  for (const [path, text] of Object.entries(source)) {
    const full = `/app/${path}`
    pyodide.FS.mkdirTree(full.slice(0, full.lastIndexOf('/')))
    pyodide.FS.writeFile(full, text)
  }
  pyodide.runPython('import sys; sys.path.insert(0, "/app")')
  const names = pyodide.globals.get('dict')()
  pyodide.runPython(bridgeSource, { globals: names })
  bridge = Object.fromEntries(
    ['open_file', 'scan_page', 'result', 'render', 'fix', 'close_file'].map((name) => [
      name,
      names.get(name),
    ]),
  ) as unknown as Bridge

  for (const key of await caches.keys().catch(() => [])) {
    if (key.startsWith('trueredact-engine-') && key !== CACHE) void caches.delete(key)
  }
}

function bytes(proxy: PyBytes) {
  const data = proxy.toJs()
  proxy.destroy()
  // Python bytes arrive as a view on their own copy, never on the whole memory.
  return data
}

async function handle(id: number, request: Request): Promise<[unknown, Transferable[]]> {
  if (request.type === 'load') {
    await load(request.base)
    return [null, []]
  }
  if (!bridge) throw new Error('The engine is not loaded')
  switch (request.type) {
    case 'open':
      return [
        JSON.parse(
          bridge.open_file(new Uint8Array(request.data), request.maxPages, request.maxBytes),
        ),
        [],
      ]
    case 'scan':
      return [JSON.parse(bridge.scan_page(request.page)), []]
    case 'result':
      return [JSON.parse(bridge.result()), []]
    case 'render': {
      const picture = bridge.render(request.page, request.width, request.copy)
      if (!picture) return ['too_heavy', []]
      const data = bytes(picture)
      return [data, [data.buffer]]
    }
    case 'fix': {
      const answer = bridge.fix(
        JSON.stringify(request.include),
        request.maxPages,
        request.maxBytes,
        (done, total) => post({ id, done, total }),
      )
      const report = JSON.parse(answer.get(0)) as object
      const file = answer.get(1)
      const data = file ? bytes(file) : null
      answer.destroy()
      return [{ report, data }, data ? [data.buffer] : []]
    }
    case 'close':
      bridge.close_file()
      return [null, []]
  }
}

// One at a time, in the order they came.
let queue: Promise<void> = Promise.resolve()
scope.onmessage = ({ data }: MessageEvent<{ id: number; request: Request }>) => {
  queue = queue.then(async () => {
    try {
      const [value, transfer] = await handle(data.id, data.request)
      post({ id: data.id, ok: true, value }, transfer)
    } catch (error) {
      const code = data.request.type === 'load' ? 'load_failed' : 'crashed'
      // A Python error ends one request. Anything else leaves the runtime unusable.
      const fatal = !(error instanceof Error && error.name === 'PythonError')
      post({ id: data.id, ok: false, code, detail: String(error), fatal })
    }
  })
}
