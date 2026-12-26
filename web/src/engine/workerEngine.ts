import { LIMITS, MEGABYTE } from './limits'
import manifest from './manifest.json'
import type { Reply, Request } from './protocol'
import {
  EngineProblem,
  type Copy,
  type DocumentInfo,
  type Engine,
  type FixOptions,
  type FixReport,
  type FixResult,
  type LoadState,
  type PageResult,
  type ProblemCode,
  type ScanOptions,
  type ScanResult,
} from './types'
import workerUrl from './worker.ts?worker&url'

const MAX_BYTES = LIMITS.megabytes * MEGABYTE
export const ENGINE_BYTES = Object.values(manifest.sizes).reduce((sum, size) => sum + size, 0)
/** A page still running this long after a cancel is stopped by force. */
const CANCEL_GRACE_MS = 400

interface Waiting {
  resolve: (value: unknown) => void
  reject: (error: EngineProblem) => void
  onProgress?: FixOptions['onProgress']
}

/** Runs the Python engine in a worker inside this tab. */
export class WorkerEngine implements Engine {
  readonly local = false
  readonly limits = LIMITS
  load: LoadState = { state: 'idle' }

  private worker: Worker | null = null
  private ready: Promise<void> | null = null
  private waiting = new Map<number, Waiting>()
  private listeners = new Set<(load: LoadState) => void>()
  private nextId = 1
  private stopping: Promise<void> = Promise.resolve()
  /** The file behind the answer. A worker that was stopped has to open it again. */
  private file: File | null = null
  private opened: Promise<unknown> = Promise.resolve()

  watch(listener: (load: LoadState) => void) {
    this.listeners.add(listener)
    return () => void this.listeners.delete(listener)
  }

  async prepare() {
    await this.start().catch(() => {})
  }

  async scan(file: File, { onOpen, onPage, signal }: ScanOptions = {}): Promise<ScanResult> {
    this.file = null
    this.opened = Promise.resolve()
    await this.checkFile(file)
    // The next file must not land in a worker that is about to be stopped.
    await this.stopping
    signal?.throwIfAborted()
    await this.start()
    signal?.throwIfAborted()
    const info = await this.open(file, signal)
    signal?.throwIfAborted()
    this.file = file
    onOpen?.(info)
    // Lets the screen ask for its first page before the scan takes the worker.
    await new Promise((resolve) => setTimeout(resolve, 30))
    signal?.throwIfAborted()
    for (const { page } of info.pages) {
      const result = await this.call<PageResult>({ type: 'scan', page })
      signal?.throwIfAborted()
      onPage?.(result, info)
    }
    return this.call<ScanResult>({ type: 'result' })
  }

  private async open(file: File, signal?: AbortSignal) {
    const data = await file.arrayBuffer().catch(() => {
      throw new EngineProblem('damaged', 'The file could not be read')
    })
    signal?.throwIfAborted()
    const info = await this.call<DocumentInfo | { problem: ProblemCode }>(
      { type: 'open', data, maxPages: LIMITS.pages, maxBytes: MAX_BYTES },
      [data],
    )
    if ('problem' in info) throw new EngineProblem(info.problem)
    return info
  }

  private async openAgain(file: File) {
    await this.start()
    if (this.file === file) await this.open(file)
  }

  async fix(include: string[], { onProgress, signal }: FixOptions = {}): Promise<FixResult> {
    await this.opened
    signal?.throwIfAborted()
    // Python cannot be interrupted, so the worker goes and a new one gets the file.
    const stop = () => {
      this.restart()
      if (!this.file) return
      this.opened = this.openAgain(this.file)
      this.opened.catch(() => {
        // Whoever needs the file next hears about it.
      })
    }
    signal?.addEventListener('abort', stop, { once: true })
    const { report, data } = await this.call<{
      report: FixReport
      data: Uint8Array<ArrayBuffer> | null
    }>(
      { type: 'fix', include, maxPages: LIMITS.pages, maxBytes: MAX_BYTES * 2 },
      [],
      onProgress,
    ).finally(() => signal?.removeEventListener('abort', stop))
    return { ...report, file: data && new Blob([data], { type: 'application/pdf' }) }
  }

  async renderPage(
    page: number,
    width: number,
    copy: Copy = 'original',
  ): Promise<Blob | 'too_heavy' | null> {
    const { file, opened } = this
    try {
      await opened
      const data = await this.call<Uint8Array<ArrayBuffer> | 'too_heavy'>({
        type: 'render',
        page,
        width,
        copy,
      })
      return data === 'too_heavy' ? data : new Blob([data], { type: 'image/png' })
    } catch (error) {
      // A fix was stopped, and the worker with it. The next one has the same file.
      if (file && file === this.file && opened !== this.opened)
        return this.renderPage(page, width, copy)
      if (error instanceof EngineProblem && !error.fatal) return null
      throw error
    }
  }

  cancel() {
    this.file = null
    if (this.load.state !== 'ready') return
    const worker = this.worker
    let timer: ReturnType<typeof setTimeout> | undefined
    // Python cannot be interrupted, so a page that does not end is stopped with its worker.
    const tooSlow = new Promise<void>((resolve) => {
      timer = setTimeout(() => {
        if (worker === this.worker) this.restart()
        resolve()
      }, CANCEL_GRACE_MS)
    })
    const closed = this.call({ type: 'close' }).then(
      () => clearTimeout(timer),
      () => clearTimeout(timer),
    )
    this.stopping = Promise.race([closed, tooSlow])
  }

  /** The cheap checks that need no engine, so a wrong file is answered at once. */
  private async checkFile(file: File) {
    if (file.size === 0) throw new EngineProblem('empty')
    if (file.size > MAX_BYTES) throw new EngineProblem('too_large')
    const head = await file
      .slice(0, 1024)
      .arrayBuffer()
      .catch(() => {
        throw new EngineProblem('not_pdf', 'The file could not be read')
      })
    if (!new TextDecoder('latin1').decode(head).includes('%PDF-'))
      throw new EngineProblem('not_pdf')
  }

  private setLoad(load: LoadState) {
    this.load = load
    for (const listener of this.listeners) listener(load)
  }

  private start(): Promise<void> {
    this.ready ??= this.boot()
    return this.ready
  }

  private async boot() {
    this.setLoad({ state: 'loading', loaded: 0, total: ENGINE_BYTES })
    try {
      // A worker loaded from an address has no content policy unless the host sends a
      // header, and a static host cannot. One started from a blob inherits ours.
      const absolute = new URL(workerUrl, document.baseURI).href
      const blob = URL.createObjectURL(
        new Blob([`import ${JSON.stringify(absolute)}`], { type: 'text/javascript' }),
      )
      const worker = new Worker(blob, { type: 'module' })
      this.worker = worker
      worker.onmessage = ({ data }: MessageEvent<Reply>) => {
        if (worker === this.worker) this.receive(data)
      }
      worker.onerror = (event) => {
        event.preventDefault()
        if (worker === this.worker) this.failed(event.message)
      }
      const base = new URL(`engine/${manifest.version}/`, document.baseURI).href
      try {
        await this.call({ type: 'load', base })
      } finally {
        URL.revokeObjectURL(blob)
      }
      this.setLoad({ state: 'ready' })
    } catch (error) {
      // Nothing about a file can be in here, the engine never saw one.
      console.warn('The engine did not load.', error)
      this.stop()
      const code = navigator.onLine ? 'load_failed' : 'offline'
      this.setLoad({ state: 'failed', code })
      throw new EngineProblem(code, String(error))
    }
  }

  private call<T>(
    request: Request,
    transfer: Transferable[] = [],
    onProgress?: FixOptions['onProgress'],
  ): Promise<T> {
    const worker = this.worker
    if (!worker) return Promise.reject(new EngineProblem('crashed', 'No engine'))
    const id = this.nextId++
    return new Promise<unknown>((resolve, reject) => {
      this.waiting.set(id, { resolve, reject, onProgress })
      worker.postMessage({ id, request }, transfer)
    }) as Promise<T>
  }

  private receive(reply: Reply) {
    if ('progress' in reply) {
      const loaded = reply.progress
      // Everything is here, but unpacking it and starting Python takes seconds.
      this.setLoad(
        loaded < ENGINE_BYTES
          ? { state: 'loading', loaded, total: ENGINE_BYTES }
          : { state: 'starting' },
      )
      return
    }
    const waiting = this.waiting.get(reply.id)
    if ('done' in reply) {
      waiting?.onProgress?.(reply.done, reply.total)
      return
    }
    this.waiting.delete(reply.id)
    if (reply.ok) waiting?.resolve(reply.value)
    else {
      waiting?.reject(new EngineProblem(reply.code, reply.detail, reply.fatal))
      if (reply.fatal && reply.code === 'crashed') this.restart()
    }
  }

  private failed(detail: string) {
    if (this.load.state === 'ready') this.restart(detail)
    else this.stop(detail)
  }

  private restart(detail = 'The engine was stopped') {
    this.stop(detail)
    void this.prepare()
  }

  private stop(detail = 'The engine was stopped') {
    this.worker?.terminate()
    this.worker = null
    this.ready = null
    const waiting = [...this.waiting.values()]
    this.waiting.clear()
    for (const { reject } of waiting) reject(new EngineProblem('crashed', detail))
  }
}
