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
  onFail: (error: unknown) => void
  children?: ReactNode
}) {
  const { t } = useI18n()
  const { engine, size, copy = 'original', zoom = 1, onFail } = props
  const frame = useRef<HTMLDivElement>(null)
  const [image, setImage] = useState<{ page: number; url: string | null } | null>(null)
  const { page } = size

  useEffect(() => {
    let current = true
    let url: string | null = null
    const pixels = (frame.current?.clientWidth ?? 600) * Math.min(devicePixelRatio, 2) * zoom
    engine.renderPage(page, Math.round(Math.min(pixels, MAX_WIDTH)), copy).then(
      (blob) => {
        if (!current) return
        url = blob && URL.createObjectURL(blob)
        setImage({ page, url })
      },
      (error: unknown) => {
        if (current) onFail(error)
      },
    )
    return () => {
      current = false
      if (url) URL.revokeObjectURL(url)
    }
  }, [engine, page, copy, zoom, onFail])

  const drawn = image?.page === page ? image : null
  return (
    <div
      ref={frame}
      className="sheet page"
      style={{ aspectRatio: `${size.width} / ${size.height}` }}
      data-drawn={!!drawn}
    >
      {drawn?.url && <img src={drawn.url} alt={t('page.label', { page, total: props.total })} />}
      {drawn && !drawn.url && <p className="page-failed">{t('page.failed')}</p>}
      {props.children}
    </div>
  )
}
