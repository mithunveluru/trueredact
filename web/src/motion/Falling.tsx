import { useEffect, useRef, useState } from 'react'
import type { Finding } from '../engine'
import { place } from '../app/Marks'

const MOST = 24

/**
 * The hidden letters drop out from behind the bar, and the bar becomes solid. They are
 * blank pieces, because the words may still be hidden from others who see the screen.
 * It plays once, when it comes into view, and takes itself away.
 */
export function Falling({ finding }: { finding: Finding }) {
  const start = useRef<HTMLDivElement>(null)
  const [state, setState] = useState<'waiting' | 'playing' | 'done'>('waiting')
  useEffect(() => {
    if (!start.current) return
    const watch = new IntersectionObserver(
      ([entry]) =>
        entry!.isIntersecting && setState((now) => (now === 'waiting' ? 'playing' : now)),
      { threshold: 1 },
    )
    watch.observe(start.current)
    return () => watch.disconnect()
  }, [])
  if (state === 'done') return null

  const box = finding.boxes[0]!
  const count = Math.max(1, Math.min(finding.text.length, MOST))
  return (
    <div className="falling" aria-hidden="true" data-playing={state === 'playing' || undefined}>
      {finding.cover.map((cover, i) => (
        <div
          key={i}
          className="peeled"
          style={place(cover)}
          onAnimationEnd={() => setState('done')}
        />
      ))}
      <div className="pieces" ref={start} style={place(box)}>
        {Array.from({ length: count }, (_, i) => (
          <span
            key={i}
            style={{ animationDelay: `${150 + ((i * 7) % count) * (180 / count)}ms` }}
          />
        ))}
      </div>
    </div>
  )
}
