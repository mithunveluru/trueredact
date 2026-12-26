import { useState, type ReactNode } from 'react'
import type { Copy, DocumentInfo, Engine, Finding, FixResult, ScanResult } from '../engine'
import { useI18n, type TextKey } from '../i18n'
import { Falling } from '../motion/Falling'
import { fixedName, saveFile } from './files'
import { Letters, nameOf } from './Marks'
import { PageImage } from './PageImage'

export function Fixed(props: {
  engine: Engine
  file: File
  info: DocumentInfo
  result: ScanResult
  fix: FixResult
  note: ReactNode
  shown: ReadonlySet<string>
  onShown: (shown: ReadonlySet<string>) => void
  onAnother: () => void
  onFail: (error: unknown) => void
}) {
  const { t, rich, plural, list } = useI18n()
  const { fix, info, result } = props
  const partly = fix.manual.length > 0
  const name = fixedName(props.file.name, partly)
  const left = result.findings.flatMap((finding, i) =>
    fix.manual.includes(finding.id) ? [{ number: i + 1, finding }] : [],
  )
  const undecided = result.findings.filter(
    ({ id, verdict }) =>
      verdict === 'uncertain' && !fix.removed.includes(id) && !fix.manual.includes(id),
  ).length
  const leaks = left.some(({ finding }) => finding.verdict === 'leak')
  const spot = result.findings.find((f) => fix.removed.includes(f.id) && f.boxes.length > 0)
  const open = !!spot && props.shown.has(spot.id)
  const openWords = stillOpen(result.findings, fix)
  const pictures = fix.pictures.length > 0
  const elsewhere = openWords.length > 0 || pictures
  const searched = (): TextKey => {
    if (fix.left.includes('undecided') || fix.left.includes('picture'))
      return 'fixed.check_gone_named'
    return openWords.length > 0 || fix.left.length > 0
      ? 'fixed.check_gone_elsewhere'
      : 'fixed.check_gone'
  }
  const checks = [
    fix.checks.rescan && t('fixed.check_rescan'),
    fix.checks.text_gone && t(searched()),
    fix.checks.neighbours_kept && t('fixed.check_kept'),
  ].filter((line) => line !== false)

  const closeUp = (finding: Finding, copy: Copy) => (
    <CloseUp
      engine={props.engine}
      info={info}
      finding={finding}
      copy={copy}
      open={copy === 'original' && open}
      onFail={props.onFail}
    />
  )

  return (
    <div
      className="fixed"
      data-verdict={leaks ? 'leak' : partly || undecided || elsewhere ? 'uncertain' : 'clean'}
    >
      <div className="answer">
        <h1 tabIndex={-1} className="verdict">
          {partly
            ? plural('fixed.title_manual', fix.manual.length)
            : t(
                elsewhere
                  ? openWords.length > 0
                    ? 'fixed.title_elsewhere'
                    : 'fixed.title_picture'
                  : undecided
                    ? 'fixed.title_undecided'
                    : 'fixed.title',
              )}
        </h1>
        {openWords.length > 0 && <Elsewhere words={openWords} />}
        {pictures && (
          <div className="elsewhere">
            <p>{t('fixed.pictures')}</p>
            <p className="item-where">
              <Where pages={fix.pictures} />
            </p>
          </div>
        )}
        <div className="lead">
          {partly ? (
            <p>{t('fixed.manual_body')}</p>
          ) : (
            <p>{rich('fixed.started', { file: <bdi>{name}</bdi> })}</p>
          )}
          {undecided > 0 && <p className="unsure">{plural('fixed.undecided_left', undecided)}</p>}
          {props.note}
        </div>
        {partly && (
          <ul className="left">
            {left.map(({ number, finding }) => (
              <li key={finding.id} data-verdict={finding.verdict}>
                <span className="item-number">{number}</span>
                <span>
                  <span className="item-what">{t(nameOf(finding))}</span>
                  <span className="item-where">{t('list.page', { page: finding.page })}</span>
                </span>
              </li>
            ))}
          </ul>
        )}
        <div className="actions">
          <button
            type="button"
            className="button primary"
            onClick={() => fix.file && saveFile(fix.file, name)}
          >
            {t(partly ? 'fixed.download_partly' : 'result.download')}
          </button>
          <button type="button" className="button" onClick={props.onAnother}>
            {t('result.another')}
          </button>
        </div>
        {/* About what the new file still tells, so it stands with the answer. */}
        {fix.notes.includes('letter_order') && (
          <p className="trace">{t('fixed.note.letter_order')}</p>
        )}
      </div>
      {spot && (
        <div className="compare">
          <figure>
            <figcaption>
              {t('fixed.before')}
              <button
                type="button"
                className="button small"
                aria-expanded={open}
                onClick={() => props.onShown(new Set(open ? [] : [spot.id]))}
              >
                {t(open ? 'list.hide' : 'list.show')}
              </button>
            </figcaption>
            {closeUp(spot, 'original')}
            <div aria-live="polite">
              {open && (
                <p className="evidence">
                  <bdi>{spot.text}</bdi>
                </p>
              )}
            </div>
          </figure>
          <figure>
            <figcaption>{t('fixed.after')}</figcaption>
            {closeUp(spot, 'fixed')}
          </figure>
        </div>
      )}
      <div className="proof">
        <ul className="checks">
          {checks.map((line) => (
            <li key={line}>{line}</li>
          ))}
        </ul>
        <div className="small-print">
          <p>{t('fixed.gaps')}</p>
          {fix.notes
            .filter((code) => code !== 'letter_order')
            .map((code) => (
              <p key={code}>{t(`fixed.note.${code}`)}</p>
            ))}
          {result.not_checked.includes('attachments') && <p>{t('fixed.attachments')}</p>}
          <p>
            {t('fixed.still_check', {
              list: list([
                t('not_checked.pictures'),
                t('not_checked.attachments'),
                t('not_checked.properties'),
                t('not_checked.uncovered_names'),
              ]),
            })}
          </p>
          <p>
            <a href="#limits">{t('footer.limits')}</a>
          </p>
        </div>
      </div>
    </div>
  )
}

type Words = FixResult['elsewhere'][number]

/**
 * Removed words that can still be read somewhere, each once. Words that were found open on
 * their own page are always among them, whether the engine names them again or not.
 */
function stillOpen(findings: Finding[], { elsewhere, removed }: FixResult) {
  const all = [...elsewhere]
  for (const { id, code, text, page } of findings) {
    if (code !== 'repeated' || !removed.includes(id)) continue
    if (!all.some(({ pages }) => pages.includes(page))) all.push({ text, pages: [page] })
  }
  const plain = ({ text }: Words) => ` ${text.toLowerCase().split(/\s+/).join(' ').trim()} `
  /** The longer words on the same pages already say it. */
  const says = (one: Words, other: Words) =>
    plain(one).includes(plain(other)) && other.pages.every((page) => one.pages.includes(page))
  return all.filter(
    (words, i) =>
      !all.some((other, j) => j !== i && says(other, words) && (!says(words, other) || j < i)),
  )
}

/** A name on every page of a long file needs no list of all of them. */
const MOST_PAGES = 8

function Where({ pages }: { pages: number[] }) {
  const { t, list } = useI18n()
  if (pages.length === 1) return t('list.page', { page: pages[0]! })
  return t('list.pages', {
    pages:
      pages.length > MOST_PAGES
        ? `${pages.slice(0, MOST_PAGES).join(', ')} …`
        : list(pages.map(String)),
  })
}

/** Removed words that stand in plain sight on other pages. */
function Elsewhere({ words }: { words: FixResult['elsewhere'] }) {
  const { t } = useI18n()
  const [open, setOpen] = useState(false)
  return (
    <div className="elsewhere">
      <p>{t('fixed.elsewhere')}</p>
      <button
        type="button"
        className="button small"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
      >
        {t(open ? 'fixed.elsewhere_hide' : 'fixed.elsewhere_show')}
      </button>
      <div aria-live="polite">
        <ul>
          {words.map(({ text, pages }, i) => (
            <li key={i}>
              {open ? (
                <span className="evidence">
                  <bdi>{text}</bdi>
                </span>
              ) : (
                <span aria-hidden="true" className="masked-bar" />
              )}
              <span className="item-where">
                <Where pages={pages} />
              </span>
            </li>
          ))}
        </ul>
      </div>
      <p>{t('fixed.elsewhere_body')}</p>
    </div>
  )
}

/** Height of the window as a part of its width, the same as in app.css. */
const FRAME = 0.44
/** The most of the window a box may take, so there are words around it. */
const FILL = 0.72

/** One spot, large enough to read the words around it. */
function CloseUp(props: {
  engine: Engine
  info: DocumentInfo
  finding: Finding
  copy: Copy
  open: boolean
  onFail: (error: unknown) => void
}) {
  const { finding, info } = props
  const size = info.pages[finding.page - 1]!
  // The drawn box can be much larger than the words under it, and it has to be seen whole.
  const [x0, y0, x1, y1] = [...finding.cover, finding.boxes[0]!].reduce(
    (all, box) =>
      box[1] < all[3] && box[3] > all[1]
        ? [
            Math.min(all[0], box[0]),
            Math.min(all[1], box[1]),
            Math.max(all[2], box[2]),
            Math.max(all[3], box[3]),
          ]
        : all,
    finding.boxes[0]!,
  )
  const zoom = Math.min(
    2.5,
    FILL / (x1 - x0),
    (FILL * FRAME * size.width) / size.height / (y1 - y0),
  )
  // Never past the edge of the page. A page smaller than the window stands in the middle.
  const left =
    zoom > 1 ? Math.min(Math.max((x0 + x1) / 2 - 0.5 / zoom, 0), 1 - 1 / zoom) : (1 - 1 / zoom) / 2
  return (
    <div className="close-up" dir="ltr">
      <div
        style={{
          width: `${zoom * 100}%`,
          insetInlineStart: `${-left * zoom * 100}%`,
          transform: `translateY(${-((y0 + y1) / 2) * 100}%)`,
        }}
      >
        <PageImage
          engine={props.engine}
          size={size}
          total={info.page_count}
          copy={props.copy}
          onFail={props.onFail}
        >
          {props.open && <Letters finding={finding} size={size} />}
          {props.copy === 'fixed' && <Falling finding={finding} />}
        </PageImage>
      </div>
    </div>
  )
}
