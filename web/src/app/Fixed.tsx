import type { Copy, DocumentInfo, Engine, Finding, FixResult, ScanResult } from '../engine'
import { useI18n } from '../i18n'
import { fixedName, saveFile } from './files'
import { Letters } from './Marks'
import { PageImage } from './PageImage'

export function Fixed(props: {
  engine: Engine
  file: File
  info: DocumentInfo
  result: ScanResult
  fix: FixResult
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
  const checks = [
    fix.checks.rescan && t('fixed.check_rescan'),
    fix.checks.text_gone && t('fixed.check_gone'),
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
      data-verdict={leaks ? 'leak' : partly || undecided ? 'uncertain' : 'clean'}
    >
      <div className="answer">
        <h1 tabIndex={-1} className="verdict">
          {partly
            ? plural('fixed.title_manual', fix.manual.length)
            : t(undecided ? 'fixed.title_undecided' : 'fixed.title')}
        </h1>
        <div className="lead">
          {partly ? (
            <p>{t('fixed.manual_body')}</p>
          ) : (
            <p>{rich('fixed.started', { file: <bdi>{name}</bdi> })}</p>
          )}
          {undecided > 0 && <p className="unsure">{plural('fixed.undecided_left', undecided)}</p>}
        </div>
        {partly && (
          <ul className="left">
            {left.map(({ number, finding }) => (
              <li key={finding.id} data-verdict={finding.verdict}>
                <span className="item-number">{number}</span>
                <span>
                  <span className="item-what">{t(`finding.${finding.code}`)}</span>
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
            {open && (
              <p className="evidence">
                <bdi>{spot.text}</bdi>
              </p>
            )}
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
        </div>
      </div>
    </div>
  )
}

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
  const [x0, y0, x1, y1] = finding.boxes[0]!
  // Wide enough for the whole box and some of its line, never past the edge of the page.
  const zoom = Math.min(2.5, Math.max(1, 0.8 / (x1 - x0)))
  const left = Math.min(Math.max((x0 + x1) / 2 - 0.5 / zoom, 0), 1 - 1 / zoom)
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
        </PageImage>
      </div>
    </div>
  )
}
