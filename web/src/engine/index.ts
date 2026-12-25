import { LoopbackEngine } from './loopbackEngine'
import type { Engine } from './types'
import { ENGINE_BYTES, WorkerEngine } from './workerEngine'

export * from './types'
export { ENGINE_BYTES, LoopbackEngine }

/** The local program puts its run token and limits in this tag. The website has none. */
export function createEngine(): Engine {
  const tag = document.querySelector<HTMLMetaElement>('meta[name="trueredact-token"]')
  if (!tag) return new WorkerEngine()
  return new LoopbackEngine(tag.content, {
    megabytes: Number(tag.dataset.maxMegabytes),
    pages: Number(tag.dataset.maxPages),
  })
}

export function browserIsTooOld() {
  return (
    typeof WebAssembly !== 'object' ||
    typeof DecompressionStream !== 'function' ||
    typeof AbortSignal.prototype.throwIfAborted !== 'function'
  )
}
