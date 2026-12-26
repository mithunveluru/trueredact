import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import type {
  DocumentInfo,
  Engine,
  Finding,
  FixResult,
  LoadState,
  ReasonCode,
  ScanResult,
} from '../engine'
import { known, useI18n, type TextKey } from '../i18n'
import { ScanLight } from '../motion/ScanLight'
import { examples } from './files'
import { areasOf, Marks, underBox } from './Marks'
import { PageImage } from './PageImage'
import { SpotList } from './SpotList'
import { EngineLine } from './Start'

/** Under a box, and the same words in plain sight on the page. */
export const isOpenToo = ({ code }: Finding) => code === 'repeated'

export function Result(props: {
  engine: Engine
  file: File
  info: DocumentInfo
  result: ScanResult
  load: LoadState
  note: ReactNode
  shown: ReadonlySet<string>
  onShown: (shown: ReadonlySet<string>) => void
  onFixed: (fix: FixResult) => void
  onAnother: () => void
  onFail: (error: unknown) => void
}) {
  const { t, plural, rich, list } = useI18n()
  const { result, info, engine } = props
  const spots = useMemo(
    () => result.findings.map((finding, i) => ({ number: i + 1, finding })),
    [result],
  )
  const [page, setPage] = useState(result.findings[0]?.page ?? 1)
  // The light passes over the first page that is shown, not over each one after it.
  const [passing, setPassing] = useState(true)
  const [selected, setSelected] = useState<string | null>(null)
  // Someone covered these words, so taking them out from under the box is what they wanted.
  // Nothing on the page looks different afterwards, and the tick can be taken away.
  const [included, setIncluded] = useState<ReadonlySet<string>>(
    () => new Set(result.findings.filter((f) => f.fixable && isOpenToo(f)).map(({ id }) => id)),
  )
  /** How much of a fixed copy is made, from 0 to 1. */
  const [share, setShare] = useState<number | null>(null)
  const [refused, setRefused] = useState<ReasonCode | '' | null>(null)
  const fixing = useRef<AbortController | null>(null)
  const download = useRef<HTMLButtonElement>(null)
  const another = useRef<HTMLButtonElement>(null)
  const document = useRef<HTMLDivElement>(null)
  const here = useRef(false)
  useEffect(() => {
    here.current = true
    return () => void (here.current = false)
  }, [])

  const openToo = result.findings.filter(isOpenToo)
  const undecided = result.findings.filter((f) => f.verdict === 'uncertain' && !isOpenToo(f))
  const canFix =
    refused === null &&
    result.findings.some((f) => f.fixable && (f.verdict === 'leak' || included.has(f.id)))
  const canTick = result.findings.some((f) => f.verdict === 'uncertain' && f.fixable)

  const turnTo = (next: number) => {
    if (next === page) return
    setPassing(false)
    setPage(next)
  }

  const select = (finding: Finding, scroll: boolean) => {
    setSelected(finding.id)
    turnTo(finding.page)
    if (!scroll) return
    // The page may have to change first, so the spot is looked up afterwards.
    requestAnimationFrame(() => {
      const spot = document.current?.querySelector(`[data-spot="${CSS.escape(finding.id)}"]`)
      const target = spot ?? document.current
      const calm = matchMedia('(prefers-reduced-motion: reduce)').matches
      target?.scrollIntoView({ block: 'nearest', behavior: calm ? 'auto' : 'smooth' })
    })
  }

  const fix = async () => {
    if (fixing.current) return
    const mine = new AbortController()
    fixing.current = mine
    setShare(0)
    // Someone who has cancelled, or left this file, does not want it back.
    const wanted = () => here.current && fixing.current === mine
    try {
      const done = await engine.fix([...included], {
        signal: mine.signal,
        // More work can turn up on the way. The bar then waits, it never goes back.
        onProgress: (step, total) => {
          if (wanted()) setShare((now) => Math.max(now ?? 0, step / total))
        },
      })
      if (!wanted()) return
      if (done.file) props.onFixed(done)
      else setRefused(done.reason_code)
    } catch (error) {
      if (wanted()) props.onFail(error)
    }
    if (wanted()) {
      fixing.current = null
      setShare(null)
    }
  }
  const cancelFix = () => {
    const run = fixing.current
    fixing.current = null
    setShare(null)
    download.current?.focus()
    run?.abort()
  }
  // The button that was pressed is gone, so focus goes to the way on.
  useEffect(() => {
    if (refused !== null) another.current?.focus()
  }, [refused])

  const unmarked =
    result.verdict === 'uncertain' && !result.findings.some((f) => areasOf(f).length > 0)
  const onlyOpenToo = openToo.length > 0 && openToo.length === result.findings.length
  const file = { file: <bdi>{props.file.name}</bdi> }
  const lead = (): TextKey => {
    if (onlyOpenToo) return 'result.repeated_lead'
    if (unmarked) return 'result.unmarked_lead'
    if (
      result.verdict === 'leak' &&
      !result.findings.every((f) => f.verdict !== 'leak' || underBox(f))
    )
      return 'result.leak_lead_open'
    return `result.${result.verdict}_lead`
  }
  const title = {
    leak: () =>
      result.hidden_words ? plural('result.leak', result.hidden_words) : t('result.leak_no_count'),
    // Nothing was left unchecked if all of it is covered but also open, or not shown at all.
    uncertain: () =>
      t(
        onlyOpenToo
          ? 'result.repeated'
          : undecided.every(({ code }) => code === 'not_shown') && result.findings.length > 0
            ? 'result.not_shown'
            : 'result.uncertain',
      ),
    clean: () => t('result.clean'),
  }[result.verdict]()

  return (
    <div className="work" data-verdict={result.verdict}>
      <div className="answer">
        <h1 tabIndex={-1} className="verdict">
          {title}
        </h1>
        <div className="lead">
          <p>{rich(lead(), file)}</p>
          {examples.has(props.file) && <p>{t('result.example_removed')}</p>}
          {result.verdict === 'leak' && undecided.length > 0 && (
            <p className="unsure">{plural('result.also_uncertain', undecided.length)}</p>
          )}
          {openToo.length > 0 && !onlyOpenToo && (
            <p className="unsure">{plural('result.also_repeated', openToo.length)}</p>
          )}
          {result.pages_checked < result.page_count && (
            <p className="unsure">
              {t('result.pages_checked', {
                checked: result.pages_checked,
                total: result.page_count,
              })}
            </p>
          )}
          {props.note}
        </div>
        <div className="actions">
          {canFix && (
            <button
              ref={download}
              type="button"
              className="button primary"
              aria-disabled={share !== null || undefined}
              onClick={() => void fix()}
            >
              {t(share === null ? 'result.download' : 'result.fixing')}
            </button>
          )}
          {share === null ? (
            <button
              key="another"
              ref={another}
              type="button"
              className={canFix ? 'button' : 'button primary'}
              onClick={props.onAnother}
            >
              {t('result.another')}
            </button>
          ) : (
            <button key="cancel" type="button" className="button" onClick={cancelFix}>
              {t('check.cancel')}
            </button>
          )}
        </div>
        {share !== null && (
          <div
            className="progress"
            role="progressbar"
            aria-label={t('result.fixing')}
            aria-valuenow={Math.round(share * 100)}
          >
            <span style={{ transform: `scaleX(${share})` }} />
          </div>
        )}
        {share !== null && props.load.state !== 'ready' && <EngineLine load={props.load} />}
        <div className="small-print">
          {canFix && <p>{t('result.original_kept')}</p>}
          {!canFix && canTick && <p>{t('result.tick_to_fix')}</p>}
          <p>
            {t('result.not_checked', {
              list: list(result.not_checked.map((code) => t(`not_checked.${code}`))),
            })}
          </p>
          <p>
            <a href="#limits">{t('footer.limits')}</a>
          </p>
        </div>
        <div role="alert">
          {refused !== null && (
            <div className="notice">
              <h2>{t('result.no_fix_title')}</h2>
              <p>
                {t(known(`no_fix.${refused}`, 'result.no_fix_body'))} {t('result.no_fix_next')}
              </p>
            </div>
          )}
        </div>
      </div>
      <div className="document" ref={document}>
        <PageImage
          engine={engine}
          size={info.pages[page - 1]!}
          total={info.page_count}
          onFail={props.onFail}
        >
          <Marks
            key={page}
            spots={spots.filter(({ finding }) => finding.page === page)}
            size={info.pages[page - 1]!}
            selected={selected}
            shown={props.shown}
            passing={passing}
            onSelect={(finding) => select(finding, false)}
          />
          {passing && <ScanLight />}
        </PageImage>
        {info.page_count > 1 && (
          <nav className="pager">
            <button
              type="button"
              className="button small"
              aria-disabled={page === 1 || undefined}
              onClick={() => turnTo(Math.max(1, page - 1))}
            >
              {t('page.previous')}
            </button>
            <span role="status">{t('page.label', { page, total: info.page_count })}</span>
            <button
              type="button"
              className="button small"
              aria-disabled={page === info.page_count || undefined}
              onClick={() => turnTo(Math.min(info.page_count, page + 1))}
            >
              {t('page.next')}
            </button>
          </nav>
        )}
      </div>
      <SpotList
        spots={spots}
        selected={selected}
        shown={props.shown}
        included={included}
        onShown={props.onShown}
        onIncluded={(next) => {
          setIncluded(next)
          // Another choice can end better.
          setRefused(null)
        }}
        onSelect={select}
      />
    </div>
  )
}
