import { useEffect, useRef, useState, type ReactNode } from 'react'
import type { Copy, Engine, PageSize } from '../engine'
import { useI18n } from '../i18n'

const MAX_WIDTH = 1600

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
  children?: ReactNode
}) {
  const { t } = useI18n()
  const { engine, size, copy = 'original', zoom = 1, onFail } = props
  const frame = useRef<HTMLDivElement>(null)
  const [image, setImage] = useState<{ size: PageSize; url: string | null } | null>(null)
  const request = useRef(size)
  useEffect(() => {
    request.current = size
  }, [size])
  const { page } = size

  useEffect(() => {
    let current = true
    const pixels = (frame.current?.clientWidth ?? 600) * Math.min(devicePixelRatio, 2) * zoom
    engine.renderPage(page, Math.round(Math.min(pixels, MAX_WIDTH)), copy).then(
      (blob) => {
        if (current) setImage({ size: request.current, url: blob && URL.createObjectURL(blob) })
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
        <img src={drawn.url} alt={t('page.label', { page: shown.page, total: props.total })} />
      )}
      {drawn && !drawn.url && <p className="page-failed">{t('page.failed')}</p>}
      {props.children}
    </div>
  )
}
