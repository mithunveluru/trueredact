import type { Box, Finding, PageSize } from '../engine'
import type { TextKey } from '../i18n'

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
export const nameOf = ({ code, verdict }: Finding): TextKey =>
  code === 'covered' && verdict === 'uncertain' ? 'finding.covered_unsure' : `finding.${code}`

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
  return (
    <div className="marks" dir="ltr" aria-hidden="true">
      {props.spots.map(({ number, finding }) => {
        const areas = finding.cover.length ? finding.cover : finding.boxes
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
