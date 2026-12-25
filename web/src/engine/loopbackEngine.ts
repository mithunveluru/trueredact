import {
  EngineProblem,
  type Copy,
  type DocumentInfo,
  type Engine,
  type FixReport,
  type FixResult,
  type Limits,
  type LoadState,
  type PageResult,
  type ProblemCode,
  type ScanOptions,
  type ScanResult,
} from './types'

/** Talks to the TrueRedact program that served this page, on the same computer. */
export class LoopbackEngine implements Engine {
  readonly local = true
  readonly limits: Limits
  readonly load: LoadState = { state: 'ready' }
  private readonly token: string

  constructor(token: string, limits: Limits) {
    this.token = token
    this.limits = limits
  }

  watch() {
    return () => {}
  }

  async prepare() {}

  async scan(file: File, { onOpen, onPage, signal }: ScanOptions = {}): Promise<ScanResult> {
    const info = await this.json<DocumentInfo>('POST', 'api/open', file, signal)
    onOpen?.(info)
    for (const { page } of info.pages) {
      const result = await this.json<PageResult>('POST', `api/scan?page=${page}`, null, signal)
      onPage?.(result, info)
    }
    return this.json<ScanResult>('GET', 'api/result', null, signal)
  }

  async fix(include: string[]): Promise<FixResult> {
    const report = await this.json<FixReport>('POST', 'api/fix', JSON.stringify(include))
    // There is a file only when every check passed. `ok` also asks for no leak left.
    const passed = Object.values(report.checks).every(Boolean)
    const file = passed ? await (await this.request('GET', 'api/fixed')).blob() : null
    return { ...report, file }
  }

  async renderPage(page: number, width: number, copy: Copy = 'original') {
    const path = `api/render?page=${page}&width=${width}&copy=${copy}`
    try {
      return await (await this.request('GET', path)).blob()
    } catch (error) {
      // The program answered, but this one page cannot be drawn.
      if (error instanceof EngineProblem && error.code === 'crashed') return null
      throw error
    }
  }

  cancel() {
    this.request('POST', 'api/cancel').catch(() => {})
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
  ) {
    let response: Response
    try {
      response = await fetch(new URL(path, document.baseURI), {
        method,
        body,
        signal: signal ?? null,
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
