// The Session contract of src/trueredact/session.py, as the interface sees it.

export type Verdict = 'leak' | 'uncertain' | 'clean'

export type FindingCode =
  | 'covered'
  | 'redact_mark'
  | 'partly_covered'
  | 'repeated'
  | 'image_over'
  | 'order_unknown'
  | 'blend_unknown'
  | 'hidden_layer'
  | 'not_shown'
  | 'no_text'
  | 'unreadable'
  | 'limit'

export type NotCheckedCode = 'pictures' | 'attachments' | 'properties' | 'uncovered_names'

/** x0, y0, x1, y1 as fractions of the displayed page. */
export type Box = [number, number, number, number]

export interface Finding {
  id: string
  page: number
  verdict: 'leak' | 'uncertain'
  code: FindingCode
  text: string
  words: number
  boxes: Box[]
  cover: Box[]
  fixable: boolean
  reason: string
}

export interface PageResult {
  page: number
  verdict: Verdict
  hidden_words: number
  findings: Finding[]
}

export interface ScanResult {
  schema: number
  verdict: Verdict
  page_count: number
  pages_checked: number
  hidden_words: number
  findings: Finding[]
  not_checked: NotCheckedCode[]
}

export interface PageSize {
  page: number
  width: number
  height: number
}

export interface DocumentInfo {
  page_count: number
  pages: PageSize[]
}

/** Why there is no new file, if the spots in `manual` are not the reason. */
export type ReasonCode = 'unsearchable_font' | 'unreadable_object' | 'too_heavy' | 'check_failed'

export type LeftCode = 'uncovered' | 'ordinary' | 'undecided' | 'picture'

export type NoteCode = 'signature' | 'marks_left' | 'letter_order'

export interface FixReport {
  ok: boolean
  removed: string[]
  checks: { rescan: boolean; text_gone: boolean; neighbours_kept: boolean }
  /** Spots whose text is still in the new file. `ok` is false while a leak is among them. */
  manual: string[]
  notes: NoteCode[]
  reason_code: ReasonCode | ''
  /** Removed words that anyone can still read on other pages, because they are uncovered there. */
  elsewhere: { text: string; pages: number[] }[]
  /** Pages that show the same picture again, with the hidden part uncovered. */
  pictures: number[]
  /** Why some of what was removed is still in the new file. "None left" is true only if empty. */
  left: LeftCode[]
}

export interface FixResult extends FixReport {
  /** Only there when every check passed. */
  file: Blob | null
}

/** Codes from the engine, then the ones only an interface can meet. */
export type ProblemCode =
  | 'not_pdf'
  | 'locked'
  | 'damaged'
  | 'too_large'
  | 'too_many_pages'
  | 'empty'
  | 'load_failed'
  | 'offline'
  | 'old_browser'
  | 'crashed'

export class EngineProblem extends Error {
  readonly code: ProblemCode
  /** False when only this request failed and the engine still works. */
  readonly fatal: boolean
  constructor(code: ProblemCode, detail = '', fatal = true) {
    super(detail || code)
    this.code = code
    this.fatal = fatal
  }
}

export type LoadState =
  | { state: 'idle' }
  | { state: 'loading'; loaded: number; total: number }
  | { state: 'starting' }
  | { state: 'ready' }
  | { state: 'failed'; code: 'load_failed' | 'offline' }

export interface ScanOptions {
  onOpen?: (info: DocumentInfo) => void
  onPage?: (page: PageResult, info: DocumentInfo) => void
  signal?: AbortSignal
}

export interface FixOptions {
  /** The total can grow while the work goes on. */
  onProgress?: (done: number, total: number) => void
  /** Stops the work at once. The file stays open. */
  signal?: AbortSignal
}

export type Copy = 'original' | 'fixed'

export interface Limits {
  megabytes: number
  pages: number
}

export interface Engine {
  /** True when this page talks to the program on the same computer. */
  readonly local: boolean
  readonly limits: Limits
  readonly load: LoadState
  /** Called at each change of `load`. Returns the way to stop. */
  watch(listener: (load: LoadState) => void): () => void
  /** Get ready ahead of a file. Never throws, see `load`. */
  prepare(): Promise<void>
  scan(file: File, options?: ScanOptions): Promise<ScanResult>
  /** Removes every fixable leak, and the uncertain findings listed here. */
  fix(include: string[], options?: FixOptions): Promise<FixResult>
  /** Null when this one page cannot be drawn, for example because there is too much on it. */
  renderPage(page: number, width: number, copy?: Copy): Promise<Blob | 'too_heavy' | null>
  /** Drop the open file and stop what is running. */
  cancel(): void
}
