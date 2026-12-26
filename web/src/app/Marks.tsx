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

/** Hidden by a box. Words in the colour of the paper or under a picture have no box. */
export const underBox = ({ code, cover }: Finding) => code === 'covered' && cover.length > 0

export const nameOf = (finding: Finding): TextKey => {
  if (isUnsure(finding)) return 'finding.covered_unsure'
  if (finding.code === 'covered' && !underBox(finding)) return 'finding.covered_no_box'
  return known(`finding.${finding.code}`, 'finding.unknown')
}

export const whyOf = (finding: Finding): TextKey => {
  if (isUnsure(finding)) return 'why.covered_unsure'
  if (finding.code === 'covered' && !underBox(finding)) return 'why.covered_no_box'
  return known(`why.${finding.code}`, 'why.unknown')
}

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
    // The numbers keep off the text of the page, so they need its picture.
    const sheet = marks.current!.parentElement!
    const drawn = () => marks.current && arrange(marks.current)
    sheet.addEventListener('load', drawn, true)
    return () => {
      watch.disconnect()
      sheet.removeEventListener('load', drawn, true)
    }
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

/** Between a number and the box next to it, beyond the line around the box. */
const GAP = 5
/** Between a number and the words next to it. */
const AWAY = 3
/** Two neighbouring points of the page that differ more than this are no plain colour. */
const EDGE = 40

/**
 * Tells whether a part of the page has one plain colour, the empty paper or the inside of
 * a box. Counts the edges in the picture once, so each question after that is four lookups.
 */
function plainParts(image: HTMLImageElement, width: number, height: number) {
  const canvas = document.createElement('canvas')
  canvas.width = width
  canvas.height = height
  const context = canvas.getContext('2d', { willReadFrequently: true })
  if (!context) return null
  context.drawImage(image, 0, 0, width, height)
  const { data } = context.getImageData(0, 0, width, height)
  const row = width + 1
  const sums = new Uint32Array(row * (height + 1))
  const jump = (a: number, b: number) =>
    Math.max(
      Math.abs(data[a]! - data[b]!),
      Math.abs(data[a + 1]! - data[b + 1]!),
      Math.abs(data[a + 2]! - data[b + 2]!),
    ) > EDGE
  for (let y = 0; y < height; y++) {
    let line = 0
    for (let x = 0; x < width; x++) {
      const at = (y * width + x) * 4
      if ((x > 0 && jump(at, at - 4)) || (y > 0 && jump(at, at - width * 4))) line++
      sums[(y + 1) * row + x + 1] = sums[y * row + x + 1]! + line
    }
  }
  // Some browsers hand out noise instead of the picture, to hide who is looking.
  if (sums[sums.length - 1]! > width * height * 0.6) return null
  return (left: number, top: number, right: number, bottom: number) => {
    const [x0, y0] = [Math.max(0, Math.floor(left) + 1), Math.max(0, Math.floor(top) + 1)]
    const [x1, y1] = [Math.min(width, Math.ceil(right)), Math.min(height, Math.ceil(bottom))]
    return (
      sums[y1 * row + x1]! - sums[y0 * row + x1]! - sums[y1 * row + x0]! + sums[y0 * row + x0]! ===
      0
    )
  }
}

/** One picture is looked at once, however often its numbers move. */
let looked: { key: string; plain: ReturnType<typeof plainParts> } | null = null

function plainPartsOf(sheet: Element, width: number, height: number) {
  const image = sheet.querySelector('img')
  if (!image?.complete || !image.naturalWidth || !width || !height) return null
  const key = `${image.src} ${width} ${height}`
  if (looked?.key !== key) looked = { key, plain: plainParts(image, width, height) }
  return looked.plain
}

/**
 * Puts each number where it covers no word, no other mark and no other number: inside its
 * box if that is large enough, else as near to it as there is a free place, in its line or
 * above or below it. The list next to the page has every number, so one without room is
 * left out here.
 */
function arrange(marks: Element) {
  const sheet = marks.getBoundingClientRect()
  // Behind a page to read nothing has a size. It is arranged again when it comes back.
  if (!sheet.width) return
  const plain = plainPartsOf(
    marks.parentElement!,
    Math.round(sheet.width),
    Math.round(sheet.height),
  )
  const all = <T extends Element>(selector: string) => [...marks.querySelectorAll<T>(selector)]
  const boxes = all('.mark').map((mark) => ({ mark, area: mark.getBoundingClientRect() }))
  const words = all('.letters').map((word) => word.getBoundingClientRect())
  const numbers = all<HTMLElement>('.mark > .mark-number').map((number) => {
    const { width, height } = number.getBoundingClientRect()
    return { number, width, height, box: number.parentElement!.getBoundingClientRect() }
  })
  const taken: DOMRect[] = []
  const meet = (a: DOMRect, b: DOMRect) =>
    a.left < b.right && b.left < a.right && a.top < b.bottom && b.top < a.bottom

  for (const { number, width, height, box } of numbers) {
    const mark = number.parentElement
    const isFree = (place: DOMRect) =>
      place.left >= sheet.left &&
      place.right <= sheet.right &&
      place.top >= sheet.top &&
      place.bottom <= sheet.bottom &&
      !taken.some((other) => meet(place, other)) &&
      !words.some((other) => meet(place, other)) &&
      !boxes.some((other) => other.mark !== mark && meet(place, other.area)) &&
      (plain?.(
        place.left - sheet.left - AWAY,
        place.top - sheet.top - 1,
        place.right - sheet.left + AWAY,
        place.bottom - sheet.top + 1,
      ) ??
        true)
    const free = nearby(box, sheet, width, height).find(isFree)
    number.style.visibility = free ? '' : 'hidden'
    if (!free) continue
    number.style.left = `${free.left - box.left}px`
    number.style.top = `${free.top - box.top}px`
    taken.push(free)
  }
}

/** Places for a number, the nearest first. */
function nearby(box: DOMRect, sheet: DOMRect, width: number, height: number) {
  const places: DOMRect[] = []
  const add = (x: number, y: number) => places.push(new DOMRect(x, y, width, height))
  const middle = box.top + (box.height - height) / 2
  if (box.height >= height + 4 && box.width >= width + 10) add(box.left + 5, middle)
  const beside: { x: number; far: number }[] = []
  const step = Math.max(width / 4, 1)
  for (let far = GAP; far < sheet.width; far += step) {
    if (box.left - far - width >= sheet.left) beside.push({ x: box.left - far - width, far })
    if (box.right + far + width <= sheet.right) beside.push({ x: box.right + far, far })
  }
  // A little up or down as well, because the free strip between two lines can be there.
  const shifts = [0, -height / 4, height / 4]
  const near = beside.filter(({ far }) => far <= width * 2)
  for (const { x } of near) for (const shift of shifts) add(x, middle + shift)
  for (let x = box.left; x + width <= Math.max(box.right, box.left + width); x += step) {
    add(x, box.top - GAP - height)
    add(x, box.bottom + GAP)
  }
  for (const { x, far } of beside)
    if (far > width * 2) for (const shift of shifts) add(x, middle + shift)
  return places
}
