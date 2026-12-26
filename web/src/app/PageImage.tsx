import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import type { Copy, Engine, PageSize } from '../engine'
import { useI18n } from '../i18n'

const MAX_WIDTH = 1600

/** The last page drawn, so the answer does not start with an empty one. */
let last: { size: PageSize; copy: Copy; pixels: number; blob: Blob; heavy: boolean } | null = null

/** Nothing of a file is kept once it is closed. */
export const forgetPage = () => {
  last = null
}

/**
 * For a page with far too much on it the engine sends a picture in one plain grey, see
 * render in src/trueredact/session.py. A real page is larger, or has something on it.
 */
async function isPlainGrey(blob: Blob) {
  if (blob.size > 100_000) return false
  const side = 16
  const canvas = document.createElement('canvas')
  canvas.width = canvas.height = side
  const pen = canvas.getContext('2d')
  const bitmap = await createImageBitmap(blob).catch(() => null)
  if (!pen || !bitmap) return false
  pen.drawImage(bitmap, 0, 0, side, side)
  bitmap.close()
  return pen
    .getImageData(0, 0, side, side)
    .data.every((value, i) => value === (i % 4 < 3 ? 235 : 255))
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
  const [image, setImage] = useState<{
    size: PageSize
    url: string | null
    heavy: boolean
  } | null>(null)
  const request = useRef(size)
  useLayoutEffect(() => {
    request.current = size
  }, [size])
  const { page } = size

  useLayoutEffect(() => {
    let current = true
    const width = (frame.current?.clientWidth || 600) * Math.min(devicePixelRatio, 2) * zoom
    const pixels = Math.round(Math.min(width, MAX_WIDTH))
    const show = (blob: Blob | null, heavy: boolean) =>
      setImage({
        size: request.current,
        url: blob && !heavy ? URL.createObjectURL(blob) : null,
        heavy,
      })
    // The sizes belong to one opened file, so the same one means the same page.
    if (last?.size === request.current && last.copy === copy && last.pixels === pixels) {
      show(last.blob, last.heavy)
      return
    }
    engine.renderPage(page, pixels, copy).then(
      async (blob) => {
        const heavy = !!blob && (await isPlainGrey(blob))
        if (!current) return
        if (blob) last = { size: request.current, copy, pixels, blob, heavy }
        show(blob, heavy)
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
      {drawn && !drawn.url && (
        <p className="page-failed">{t(drawn.heavy ? 'page.heavy' : 'page.failed')}</p>
      )}
      {typeof props.children === 'function' ? props.children(shown) : props.children}
    </div>
  )
}
