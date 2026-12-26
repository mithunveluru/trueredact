import {
  EngineProblem,
  type Copy,
  type DocumentInfo,
  type Engine,
  type FixOptions,
  type FixReport,
  type FixResult,
  type Limits,
  type LoadState,
  type PageResult,
  type ProblemCode,
  type ScanOptions,
  type ScanResult,
} from './types'

/** How often the program is asked how far a fixed copy is. */
const PROGRESS_MS = 250
/** The answer for a page with too much on it to be drawn. */
const NO_CONTENT = 204

/** Talks to the TrueRedact program that served this page, on the same computer. */
export class LoopbackEngine implements Engine {
  readonly local = true
  readonly limits: Limits
  readonly load: LoadState = { state: 'ready' }
  private readonly token: string
  /** Counts the files, so that a cancel which arrives late cannot stop a newer one. */
  private file = 0
  /** What the program has open, to open it again after a fix was stopped. */
  private source: File | null = null
  private opened: Promise<unknown> = Promise.resolve()

  constructor(token: string, limits: Limits) {
    this.token = token
    this.limits = limits
  }

  watch() {
    return () => {}
  }

  async prepare() {}

  async scan(file: File, { onOpen, onPage, signal }: ScanOptions = {}): Promise<ScanResult> {
    this.opened = Promise.resolve()
    this.source = file
    const info = await this.open(file, signal)
    onOpen?.(info)
    for (const { page } of info.pages) {
      const result = await this.json<PageResult>('POST', `api/scan?page=${page}`, null, signal)
      onPage?.(result, info)
    }
    return this.json<ScanResult>('GET', 'api/result', null, signal)
  }

  private open(file: File, signal?: AbortSignal) {
    return this.json<DocumentInfo>('POST', `api/open?file=${++this.file}`, file, signal)
  }

  async fix(include: string[], { onProgress, signal }: FixOptions = {}): Promise<FixResult> {
    await this.opened
    signal?.throwIfAborted()
    const timer = setInterval(() => {
      this.json<{ done: number; total: number }>('GET', 'api/progress').then(
        ({ done, total }) => {
          if (total) onProgress?.(done, total)
        },
        () => {
          // The fix itself tells what went wrong.
        },
      )
    }, PROGRESS_MS)
    // Opening a file stops what the program does with the one before.
    const stop = () => {
      if (!this.source) return
      this.opened = this.open(this.source)
      this.opened.catch(() => {
        // Whoever needs the file next hears about it.
      })
    }
    signal?.addEventListener('abort', stop, { once: true })
    const report = await this.json<FixReport>(
      'POST',
      'api/fix',
      JSON.stringify(include),
      signal,
    ).finally(() => {
      clearInterval(timer)
      signal?.removeEventListener('abort', stop)
    })
    // There is a file only when every check passed. `ok` also asks for no leak left.
    const passed = Object.values(report.checks).every(Boolean)
    const file = passed ? await (await this.request('GET', 'api/fixed')).blob() : null
    return { ...report, file }
  }

  async renderPage(
    page: number,
    width: number,
    copy: Copy = 'original',
  ): Promise<Blob | 'too_heavy' | null> {
    const path = `api/render?page=${page}&width=${width}&copy=${copy}`
    const { source, opened } = this
    try {
      await opened
      const response = await this.request('GET', path)
      return response.status === NO_CONTENT ? 'too_heavy' : await response.blob()
    } catch (error) {
      // A fix was stopped, and everything else that was asked with it.
      if (source && source === this.source && opened !== this.opened)
        return this.renderPage(page, width, copy)
      // The program answered, but this one page cannot be drawn.
      if (error instanceof EngineProblem && error.code === 'crashed') return null
      throw error
    }
  }

  cancel() {
    this.source = null
    // Also sent when the tab is closed, so it has to outlive the page.
    this.request('POST', `api/cancel?file=${this.file}`, null, undefined, true).catch(() => {})
  }

  async quit() {
    await this.request('POST', 'quit').catch(() => {})
  }

  private async json<T>(
    method: string,
    path: string,
    body?: BodyInit | null,
    signal?: AbortSignal,
  ) {
    return (await (await this.request(method, path, body, signal)).json()) as T
  }

  private async request(
    method: string,
    path: string,
    body: BodyInit | null = null,
    signal?: AbortSignal,
    keepalive = false,
  ) {
    let response: Response
    try {
      response = await fetch(new URL(path, document.baseURI), {
        method,
        body,
        signal: signal ?? null,
        keepalive,
        headers: { 'X-TrueRedact-Token': this.token },
      })
    } catch (error) {
      if (signal?.aborted) throw error
      throw new EngineProblem('load_failed', String(error))
    }
    if (response.ok) return response
    const answer = (await response.json().catch(() => ({}))) as { code?: ProblemCode }
    throw new EngineProblem(answer.code ?? 'crashed', `${response.status} for ${path}`)
  }
}
