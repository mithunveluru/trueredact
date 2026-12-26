import type { ProblemCode } from './types'

export type Request =
  | { type: 'load'; base: string }
  | { type: 'open'; data: ArrayBuffer; maxPages: number; maxBytes: number }
  | { type: 'scan'; page: number }
  | { type: 'result' }
  | { type: 'render'; page: number; width: number; copy: string }
  | { type: 'fix'; include: string[]; maxPages: number; maxBytes: number }
  | { type: 'close' }

export type Reply =
  | { id: number; ok: true; value: unknown }
  | { id: number; ok: false; code: ProblemCode; detail: string; fatal: boolean }
  /** How far a request is that has not been answered yet. */
  | { id: number; done: number; total: number }
  | { progress: number }
