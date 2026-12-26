import { useLayoutEffect, useRef } from 'react'
import type { Box, Finding, PageSize } from '../engine'
import { known, type TextKey } from '../i18n'

export interface Spot {
  number: number
  finding: Finding
}

export const place = ([x0, y0, x1, y1]: Box) => ({
  left: `${x0 * 100}%`,
  top: `${y0 * 100}%`,
  width: `${(x1 - x0) * 100}%`,
  height: `${(y1 - y0) * 100}%`,
})

/** The engine marks words on an earlier box of the same colour as covered, but not certain. */
const isUnsure = ({ code, verdict }: Finding) => code === 'covered' && verdict === 'uncertain'

export const nameOf = (finding: Finding): TextKey =>
  isUnsure(finding) ? 'finding.covered_unsure' : known(`finding.${finding.code}`, 'finding.unknown')

export const whyOf = (finding: Finding): TextKey =>
  isUnsure(finding) ? 'why.covered_unsure' : known(`why.${finding.code}`, 'why.unknown')

/** Where a finding is on its page. Empty if the words are not on the visible page at all. */
export const areasOf = ({ cover, boxes }: Finding) => (cover.length ? cover : boxes)

/** How long the light takes over a page with an answer. The spots appear as it passes. */
const PASS_MS = 440

/**
 * The spots on one page. The list next to it holds the same information for a keyboard
 * or a screen reader, so the marks are only a second way for a pointer.
 */
export function Marks(props: {
  spots: Spot[]
  size: PageSize
  selected: string | null
  shown: ReadonlySet<string>
  /** The light is passing over the page, so each spot waits for it. */
  passing?: boolean
  onSelect?: (finding: Finding) => void
}) {
  const marks = useRef<HTMLDivElement>(null)
  useLayoutEffect(() => {
    const watch = new ResizeObserver(([entry]) => arrange(entry!.target))
    watch.observe(marks.current!)
    return () => watch.disconnect()
  }, [])
  useLayoutEffect(() => arrange(marks.current!), [props.shown, props.spots])
  return (
    <div className="marks" dir="ltr" aria-hidden="true" ref={marks}>
      {props.spots.map(({ number, finding }) => {
        const areas = areasOf(finding)
        return areas.map((box, i) => (
          <div
            key={`${finding.id}-${i}`}
            className="mark"
            data-spot={i === 0 ? finding.id : undefined}
            data-verdict={finding.verdict}
            data-selected={props.selected === finding.id || undefined}
            data-open={props.shown.has(finding.id) || undefined}
            style={{ ...place(box), animationDelay: `${props.passing ? box[1] * PASS_MS : 0}ms` }}
            onClick={() => props.onSelect?.(finding)}
          >
            {i === 0 && <span className="mark-number">{number}</span>}
          </div>
        ))
      })}
      {props.spots
        .filter(({ finding }) => props.shown.has(finding.id))
        .map(({ finding }) => (
          <Letters key={finding.id} finding={finding} size={props.size} />
        ))}
    </div>
  )
}

/** The box taken away, and the recovered text set where it sits on the page. */
export function Letters({ finding, size }: { finding: Finding; size: PageSize }) {
  const { boxes, text } = finding
  const lines = boxes.length === 1 ? [text] : text.split('\n')
  if (lines.length !== boxes.length) return null
  const peeled = finding.cover.map((box, i) => (
    <div key={`cover-${i}`} className="peeled" style={place(box)} />
  ))
  const letters = boxes.map((box, i) => {
    const width = (box[2] - box[0]) * size.width
    const height = (box[3] - box[1]) * size.height
    return (
      <svg key={i} className="letters" style={place(box)} viewBox={`0 0 ${width} ${height}`}>
        <text
          x="0"
          y={height * 0.76}
          fontSize={height * 0.86}
          textLength={width}
          lengthAdjust="spacingAndGlyphs"
        >
          {lines[i]}
        </text>
      </svg>
    )
  })
  return [...peeled, ...letters]
}

/** Between a number and the box next to it. */
const GAP = 4

/**
 * Puts the numbers of open spots where they cover neither a revealed word nor another
 * number: above the box, else in a free column to its left or right.
 */
function arrange(marks: Element) {
  const sheet = marks.getBoundingClientRect()
  const all = <T extends Element>(selector: string) => [...marks.querySelectorAll<T>(selector)]
  const taken = all('.letters, .mark:not([data-open]) > .mark-number').map((element) =>
    element.getBoundingClientRect(),
  )
  for (const number of all<HTMLElement>('.mark > .mark-number')) {
    const mark = number.parentElement!
    number.style.cssText = ''
    if (!('open' in mark.dataset)) continue
    const box = mark.getBoundingClientRect()
    const { width, height } = number.getBoundingClientRect()
    const line = Math.max(sheet.top, box.top + (box.height - height) / 2)
    const places = [new DOMRect(box.left - GAP, box.top - GAP - height, width, height)]
    const step = width + 2
    for (let x = box.left - GAP - width; x >= sheet.left; x -= step)
      places.push(new DOMRect(x, line, width, height))
    for (let x = box.right + GAP; x + width <= sheet.right; x += step)
      places.push(new DOMRect(x, line, width, height))
    const free = places.find(
      (place) =>
        place.left >= sheet.left &&
        place.right <= sheet.right &&
        place.top >= sheet.top &&
        !taken.some(
          (other) =>
            place.left < other.right &&
            other.left < place.right &&
            place.top < other.bottom &&
            other.top < place.bottom,
        ),
    )
    // The list next to the page has every number, so one without room can be left out.
    if (!free) {
      number.style.visibility = 'hidden'
      continue
    }
    number.style.left = `${free.left - box.left}px`
    number.style.top = `${free.top - box.top}px`
    taken.push(free)
  }
}
