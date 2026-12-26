import { useCallback, useEffect, useRef } from 'react'
import { infoInAddress } from './Info'

/** 0 is the start, 1 a file, 2 its fixed copy. */
export type Step = 0 | 1 | 2

interface Entry {
  step: Step
  /** How many entries lie between this one and the start. */
  back: number
}

/**
 * Gives each step an entry in the history of the tab, so that Back leads to the step before.
 * Pages to read are entries of their own and keep the step they were opened from.
 *
 * `show` is called when the visitor moves through the history. It returns false when there
 * is nothing left to show for that step, because the file was closed.
 */
export function useSteps(show: (step: Step) => boolean) {
  const entry = useRef<Entry>({ step: 0, back: 0 })
  /** On the way to the start. A second click must not go back twice, out of the site. */
  const leaving = useRef(false)

  useEffect(() => {
    const mark = () => history.replaceState(entry.current, '')
    const moved = () => {
      leaving.current = false
      const next = history.state as Entry | null
      if (!next) {
        // A link to a page to read, or away from it.
        entry.current = { ...entry.current, back: entry.current.back + 1 }
        mark()
        return
      }
      entry.current = next
      if (!show(next.step) && !infoInAddress()) history.back()
    }
    const linked = () => {
      if (!history.state) moved()
    }
    // After a reload no file is open any more.
    mark()
    window.addEventListener('popstate', moved)
    window.addEventListener('hashchange', linked)
    return () => {
      window.removeEventListener('popstate', moved)
      window.removeEventListener('hashchange', linked)
    }
  }, [show])

  /** Forward to a step, or from the fixed copy of one file to a new file. */
  const enter = useCallback((step: 1 | 2) => {
    const now = entry.current
    if (infoInAddress()) {
      entry.current = { ...now, step }
      location.hash = ''
    } else if (step > now.step) {
      entry.current = { step, back: now.back + 1 }
      history.pushState(entry.current, '')
    } else if (step < now.step) {
      entry.current = { ...now, step }
      history.back()
    }
  }, [])

  /** Back to the start. `show` hears about it. */
  const leave = useCallback(() => {
    if (leaving.current) return
    leaving.current = entry.current.back > 0
    if (leaving.current) history.go(-entry.current.back)
    else show(0)
  }, [show])

  return { enter, leave }
}
