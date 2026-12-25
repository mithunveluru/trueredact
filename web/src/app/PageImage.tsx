import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import type { Copy, Engine, PageSize } from '../engine'
import { useI18n } from '../i18n'

const MAX_WIDTH = 1600

/** The last page drawn, so the answer does not start with an empty one. */
let last: { size: PageSize; copy: Copy; pixels: number; blob: Blob } | null = null

/** Nothing of a file is kept once it is closed. */
export const forgetPage = () => {
  last = null
}

/** Draws one page on demand and lets go of its memory when it leaves the screen. */
export function PageImage(props: {
  engine: Engine
  size: PageSize
  total: number
  copy?: Copy
  /** Drawn larger than it is shown, for a close look at one place. */
  zoom?: number
  /** Keeps the last page up until the next one is drawn. Not for a page with marks on it. */
  hold?: boolean
  onFail: (error: unknown) => void
  /** Laid over the page. A function gets the page that is drawn, which `hold` can delay. */
  children?: ReactNode | ((drawn: PageSize) => ReactNode)
}) {
  const { t } = useI18n()
  const { engine, size, copy = 'original', zoom = 1, onFail } = props
  const frame = useRef<HTMLDivElement>(null)
  const [image, setImage] = useState<{ size: PageSize; url: string | null } | null>(null)
  const request = useRef(size)
  useLayoutEffect(() => {
    request.current = size
  }, [size])
  const { page } = size

  useLayoutEffect(() => {
    let current = true
    const width = (frame.current?.clientWidth ?? 600) * Math.min(devicePixelRatio, 2) * zoom
    const pixels = Math.round(Math.min(width, MAX_WIDTH))
    const show = (blob: Blob | null) =>
      setImage({ size: request.current, url: blob && URL.createObjectURL(blob) })
    // The sizes belong to one opened file, so the same one means the same page.
    if (last?.size === request.current && last.copy === copy && last.pixels === pixels) {
      show(last.blob)
      return
    }
    engine.renderPage(page, pixels, copy).then(
      (blob) => {
        if (!current) return
        if (blob) last = { size: request.current, copy, pixels, blob }
        show(blob)
      },
      (error: unknown) => {
        if (current) onFail(error)
      },
    )
    return () => {
      current = false
    }
  }, [engine, page, copy, zoom, onFail])

  useEffect(() => {
    const url = image?.url
    return () => {
      if (url) URL.revokeObjectURL(url)
    }
  }, [image])

  const drawn = image && (props.hold || image.size.page === page) ? image : null
  const shown = drawn?.size ?? size
  return (
    <div
      ref={frame}
      className="sheet page"
      style={{ aspectRatio: `${shown.width} / ${shown.height}` }}
      data-drawn={!!drawn}
    >
      {drawn?.url && (
        <img
          src={drawn.url}
          decoding="sync"
          alt={t('page.label', { page: shown.page, total: props.total })}
        />
      )}
      {drawn && !drawn.url && <p className="page-failed">{t('page.failed')}</p>}
      {typeof props.children === 'function' ? props.children(shown) : props.children}
    </div>
  )
}
