// Builds public/engine: the Python runtime, the PDF library and our own Python source.
// Every outside file is checked against a pinned hash before it is used.
import { createHash } from 'node:crypto'
import { mkdir, readFile, readdir, rm, writeFile } from 'node:fs/promises'
import { dirname, join, relative } from 'node:path'
import { fileURLToPath } from 'node:url'
import { gzipSync } from 'node:zlib'

const web = join(dirname(fileURLToPath(import.meta.url)), '..')
const pyodide = join(web, 'node_modules/pyodide')
const python = join(web, '../src/trueredact')
const cache = join(web, '.cache')
const out = join(web, 'public/engine')

const WHEEL = 'pymupdf-1.28.2-cp313-abi3-pyemscripten_2025_0_wasm32.whl'
const WHEEL_URL = `https://files.pythonhosted.org/packages/58/8c/d897dcd32a25b58186c968b15ce4324ca029e9d96460de12325314e390be/${WHEEL}`

// The runtime comes from npm, whose lock file already pins it. Pinned again here on
// purpose, so an update has to be a decision.
const HASHES = {
  'pyodide.mjs': '510ca14305230018f50c40fb81be673afd68080e70ce7733fcce6600dd6a1714',
  'pyodide.asm.js': '356c42f69e1695397e9d8670bd3c2e678248cde76e18bdae1731e848537b47d7',
  'pyodide.asm.wasm': '54309a5a2cfd757b1f0fdbc9093c92503f7b341500110329d932487183912718',
  'python_stdlib.zip': '831fd1e535084b972f87c6a35275de3d236efd5166f5e77ce89497710635e73c',
  [WHEEL]: '2e1b574c0fd2cb238021033fd3c0f9c4388816638df064e4bfb56d9d81736dc8',
}

// Only what the scan and the fixed copy import. cli.py and web.py stay out.
const SKIP_PYTHON = new Set(['cli.py', 'web.py', 'core/report_html.py', 'core/report_json.py'])

const sha256 = (data) => createHash('sha256').update(data).digest('hex')

function verify(name, data) {
  const actual = sha256(data)
  if (actual !== HASHES[name]) {
    throw new Error(`${name} does not match its pinned hash. Got ${actual}`)
  }
  return data
}

async function wheel() {
  const saved = join(cache, WHEEL)
  try {
    return verify(WHEEL, await readFile(saved))
  } catch {
    const response = await fetch(WHEEL_URL)
    if (!response.ok) throw new Error(`Could not download ${WHEEL_URL}: ${response.status}`)
    const data = verify(WHEEL, Buffer.from(await response.arrayBuffer()))
    await mkdir(cache, { recursive: true })
    await writeFile(saved, data)
    return data
  }
}

async function pythonSource() {
  const files = {}
  for (const entry of await readdir(python, { recursive: true, withFileTypes: true })) {
    if (!entry.isFile() || !entry.name.endsWith('.py')) continue
    const path = join(entry.parentPath, entry.name)
    const name = relative(python, path).replaceAll('\\', '/')
    if (!SKIP_PYTHON.has(name)) files[`trueredact/${name}`] = await readFile(path, 'utf8')
  }
  return Buffer.from(JSON.stringify(files, Object.keys(files).sort()))
}

/**
 * Reading the library's 4 MB of Python takes longer than everything else at start, so
 * it is compiled here, by the same Python version that runs it. C headers are left out.
 * Every other file in the wheel stays as published.
 */
async function compiledWheel() {
  const { loadPyodide } = await import('pyodide')
  const py = await loadPyodide({ indexURL: `${pyodide}/` })
  py.FS.writeFile('/in.whl', await wheel())
  py.runPython(`
import importlib.util, io, marshal, zipfile

def entry(name):
    info = zipfile.ZipInfo(name, (2020, 1, 1, 0, 0, 0))
    info.compress_type = zipfile.ZIP_DEFLATED
    return info

with zipfile.ZipFile("/in.whl") as old, zipfile.ZipFile("/out.whl", "w", compresslevel=9) as new:
    for name in old.namelist():
        if "/mupdf-devel/" in name:
            continue
        data = old.read(name)
        new.writestr(entry(name), data)
        if name.endswith(".py"):
            code = compile(data, "/lib/python3.13/site-packages/" + name, "exec", dont_inherit=True)
            # Flag 1: tied to the source hash, and not checked again at each start
            cached = importlib.util.MAGIC_NUMBER + (1).to_bytes(4, "little")
            cached += importlib.util.source_hash(data) + marshal.dumps(code)
            new.writestr(entry(importlib.util.cache_from_source(name)), cached)
`)
  return Buffer.from(py.FS.readFile('/out.whl'))
}

const runtime = async (name) => verify(name, await readFile(join(pyodide, name)))

// Packed files are sent as they are by any host, so progress in megabytes is exact.
const files = {
  'pyodide.mjs': await runtime('pyodide.mjs'),
  'pyodide.asm.js': await runtime('pyodide.asm.js'),
  'pyodide.asm.wasm.gz.bin': gzipSync(await runtime('pyodide.asm.wasm'), { level: 9 }),
  'python_stdlib.zip': await runtime('python_stdlib.zip'),
  [WHEEL]: await compiledWheel(),
  'trueredact.json': await pythonSource(),
}

const sizes = Object.fromEntries(Object.entries(files).map(([name, data]) => [name, data.length]))
const version = sha256(Object.values(files).map(sha256).join()).slice(0, 12)

// The version is in the path, so no cache can mix two engines.
await rm(out, { recursive: true, force: true })
await mkdir(join(out, version), { recursive: true })
for (const [name, data] of Object.entries(files)) await writeFile(join(out, version, name), data)
await writeFile(
  join(web, 'src/engine/manifest.json'),
  JSON.stringify({ version, wheel: WHEEL, sizes }),
)
console.log(`engine ${version}`, sizes)
