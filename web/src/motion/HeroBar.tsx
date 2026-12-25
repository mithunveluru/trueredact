import { useRef, useState, type KeyboardEvent, type PointerEvent, type ReactNode } from 'react'
import { useI18n } from '../i18n'

const STEP = 0.1

/** The light explains the bar once per visit. After that the page stays still. */
let explained = false

/**
 * A sentence with a black bar over a name. A band of light crosses it once and shows the
 * letters underneath. Then the bar can be dragged aside, or moved with the keyboard.
 *
 * The light is a window that slides over a second copy of the sentence, in which the bar
 * is see-through. The copy slides back by the same amount, so its words stay in place.
 * With reduced motion that copy stands still below the first one.
 */
export function HeroBar() {
  const { t, rich, language } = useI18n()
  const [open, setOpen] = useState(0)
  const [held, setHeld] = useState(false)
  const [resting, setResting] = useState(explained)
  const grab = useRef<{ x: number; open: number } | null>(null)
  const name = t('hero.name')
  const forward = language === 'ar' ? -1 : 1

  const rest = () => {
    explained = true
    setResting(true)
  }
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
    rest()
    move(next)
  }
  const onPointerDown = (event: PointerEvent) => {
    event.currentTarget.setPointerCapture(event.pointerId)
    grab.current = { x: event.clientX, open }
    setHeld(true)
    rest()
  }
  const onPointerMove = (event: PointerEvent) => {
    if (!grab.current) return
    const width = event.currentTarget.clientWidth
    move(grab.current.open + ((event.clientX - grab.current.x) / width) * forward)
  }
  const onPointerUp = () => {
    grab.current = null
    setHeld(false)
  }

  const state =
    open === 0 ? t('hero.covered') : open > 0.95 ? t('hero.open', { name }) : t('hero.partly')

  const sentence = (bar: ReactNode) =>
    rich('hero.sentence', {
      name: (
        <span className="hero-spot">
          <span className="hero-name" aria-hidden="true">
            {name}
          </span>
          {bar}
        </span>
      ),
    })

  return (
    <div className="hero">
      <p>
        {sentence(
          <span
            className="hero-bar"
            role="slider"
            tabIndex={0}
            aria-label={t('hero.label')}
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={Math.round(open * 100)}
            aria-valuetext={state}
            data-held={held || undefined}
            style={{ transform: `translateX(${open * 100 * forward}%)` }}
            onKeyDown={onKeyDown}
            onPointerDown={onPointerDown}
            onPointerMove={onPointerMove}
            onPointerUp={onPointerUp}
            onPointerCancel={onPointerUp}
          />,
        )}
      </p>
      <div className="hero-light" aria-hidden="true" data-resting={resting || undefined}>
        <div
          className="hero-window"
          onAnimationEnd={(event) => event.target === event.currentTarget && rest()}
        >
          <p>{sentence(null)}</p>
        </div>
      </div>
    </div>
  )
}
