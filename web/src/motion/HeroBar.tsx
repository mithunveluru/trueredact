import { useRef, useState, type KeyboardEvent, type PointerEvent } from 'react'
import { useI18n } from '../i18n'

const STEP = 0.1

/**
 * A sentence with a black bar over a name. The bar can be dragged aside, or moved with
 * the keyboard, to show that the letters are still underneath.
 */
export function HeroBar() {
  const { t, rich, language } = useI18n()
  const [open, setOpen] = useState(0)
  const grab = useRef<{ x: number; open: number } | null>(null)
  const name = t('hero.name')
  const forward = language === 'ar' ? -1 : 1

  const move = (next: number) => setOpen(Math.min(1, Math.max(0, next)))

  const onKeyDown = (event: KeyboardEvent) => {
    const next = {
      ArrowRight: open + STEP * forward,
      ArrowLeft: open - STEP * forward,
      ArrowUp: open + STEP,
      ArrowDown: open - STEP,
      Home: 0,
      End: 1,
    }[event.key]
    if (next === undefined) return
    event.preventDefault()
    move(next)
  }
  const onPointerDown = (event: PointerEvent) => {
    event.currentTarget.setPointerCapture(event.pointerId)
    grab.current = { x: event.clientX, open }
  }
  const onPointerMove = (event: PointerEvent) => {
    if (!grab.current) return
    const width = event.currentTarget.clientWidth
    move(grab.current.open + ((event.clientX - grab.current.x) / width) * forward)
  }
  const onPointerUp = () => {
    grab.current = null
  }

  const state =
    open === 0 ? t('hero.covered') : open > 0.95 ? t('hero.open', { name }) : t('hero.partly')

  return (
    <p className="hero">
      {rich('hero.sentence', {
        name: (
          <span className="hero-spot">
            <span className="hero-name" aria-hidden="true">
              {name}
            </span>
            <span
              className="hero-bar"
              role="slider"
              tabIndex={0}
              aria-label={t('hero.label')}
              aria-valuemin={0}
              aria-valuemax={100}
              aria-valuenow={Math.round(open * 100)}
              aria-valuetext={state}
              style={{ transform: `translateX(${open * 100 * forward}%)` }}
              onKeyDown={onKeyDown}
              onPointerDown={onPointerDown}
              onPointerMove={onPointerMove}
              onPointerUp={onPointerUp}
              onPointerCancel={onPointerUp}
            />
          </span>
        ),
      })}
    </p>
  )
}
