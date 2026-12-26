import { useState, type ReactNode } from 'react'
import type { Copy, DocumentInfo, Engine, Finding, FixResult, ScanResult } from '../engine'
import { useI18n } from '../i18n'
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
  const elsewhere = fix.elsewhere.length > 0
  const checks = [
    fix.checks.rescan && t('fixed.check_rescan'),
    fix.checks.text_gone && t(elsewhere ? 'fixed.check_gone_elsewhere' : 'fixed.check_gone'),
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
                  ? 'fixed.title_elsewhere'
                  : undecided
                    ? 'fixed.title_undecided'
                    : 'fixed.title',
              )}
        </h1>
        {elsewhere && <Elsewhere words={fix.elsewhere} />}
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
          {fix.notes.map((code) => (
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

/** A name on every page of a long file needs no list of all of them. */
const MOST_PAGES = 8

/** Removed words that stand in plain sight on other pages. */
function Elsewhere({ words }: { words: FixResult['elsewhere'] }) {
  const { t, list } = useI18n()
  const [open, setOpen] = useState(false)
  const where = (pages: number[]) =>
    pages.length === 1
      ? t('list.page', { page: pages[0]! })
      : t('list.pages', {
          pages:
            pages.length > MOST_PAGES
              ? `${pages.slice(0, MOST_PAGES).join(', ')} …`
              : list(pages.map(String)),
        })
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
              <span className="item-where">{where(pages)}</span>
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
