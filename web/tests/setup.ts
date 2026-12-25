import { execFileSync } from 'node:child_process'
import { existsSync } from 'node:fs'
import { LIMITS, MEGABYTE } from '../src/engine/limits'
import { FILES } from './helpers'

const VENV = '../.venv/bin/python'

export const python = () => process.env.PYTHON ?? (existsSync(VENV) ? VENV : 'python3')

export default function setup() {
  if (!existsSync('dist/index.html')) throw new Error('Run npm run build first')
  const limits = [String(LIMITS.pages), String(LIMITS.megabytes * MEGABYTE)]
  execFileSync(python(), ['tests/make_files.py', FILES, ...limits], { stdio: 'inherit' })
}
