// Builds the web app for `trueredact ui` into the Python package, without the browser engine.
import { rmSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { build } from 'vite'
import './make-example.mjs'

const web = join(dirname(fileURLToPath(import.meta.url)), '..')
process.chdir(web)
await build({ mode: 'program' })
// setuptools copies the package here and never deletes, so an older build would end up
// in the wheel as well.
rmSync(join(web, '../build/lib/trueredact/app'), { recursive: true, force: true })
