import { useEffect, useRef, useState } from 'react'
import type { Finding } from '../engine'
import { place } from '../app/Marks'

const MOST = 24
/** A little longer than its longest part, see app.css. */
const PLAY_MS = 900

/**
 * The hidden letters drop out from behind the bar, and the bar becomes solid. They are
 * blank pieces, because the words may still be hidden from others who see the screen.
 * It plays once, when it comes into view. Before and after that nothing is there to see,
 * because the picture below is the new file and nothing else may stand on it.
 */
export function Falling({ finding }: { finding: Finding }) {
  const start = useRef<HTMLDivElement>(null)
  const [state, setState] = useState<'waiting' | 'playing' | 'done'>('waiting')
  useEffect(() => {
    if (!start.current) return
    const watch = new IntersectionObserver(
      ([entry]) =>
        entry!.isIntersecting && setState((now) => (now === 'waiting' ? 'playing' : now)),
      // Not 1: a piece on a fraction of a pixel never counts as completely in view.
      { threshold: 0.9 },
    )
    watch.observe(start.current)
    return () => watch.disconnect()
  }, [])
  // Not the end of an animation, which never comes for one that was stopped.
  useEffect(() => {
    if (state !== 'playing') return
    const id = setTimeout(() => setState('done'), PLAY_MS)
    return () => clearTimeout(id)
  }, [state])
  if (state === 'done') return null

  const box = finding.boxes[0]!
  const count = Math.max(1, Math.min(finding.text.length, MOST))
  return (
    <div className="falling" aria-hidden="true" data-playing={state === 'playing' || undefined}>
      {finding.cover.map((cover, i) => (
        <div key={i} className="peeled" style={place(cover)} />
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
