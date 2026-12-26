import { useEffect, useState, type ReactNode } from 'react'
import type { DocumentInfo, Engine, Finding, LoadState } from '../engine'
import { useI18n } from '../i18n'
import { ScanLight } from '../motion/ScanLight'
import { Marks } from './Marks'
import { PageImage } from './PageImage'
import { EngineLine } from './Start'

export interface Progress {
  info: DocumentInfo
  done: number
  found: Finding[]
}

/** The check itself reports what goes wrong. A missing preview is no reason to stop. */
const ignore = () => {}

/** How long one page stays up, so pages can be recognised as they go by. */
const PAGE_MS = 1200

const NONE: ReadonlySet<string> = new Set()

export function Checking(props: {
  engine: Engine
  file: File
  load: LoadState
  progress: Progress | null
  note: ReactNode
  onCancel: () => void
}) {
  const { t, rich, plural } = useI18n()
  const { progress, load } = props
  const ready = load.state === 'ready'
  const total = progress?.info.page_count ?? 0
  const spots = (progress?.found ?? []).map((finding, i) => ({ number: i + 1, finding }))
  const page = Math.min((progress?.done ?? 0) + 1, total)
  const preview = useSlowly(Math.max(page, 1), PAGE_MS)
  const downloaded = load.state === 'loading' ? load.loaded / load.total : 0
  const share = progress
    ? progress.done / total
    : ready || load.state === 'starting'
      ? 0
      : downloaded

  return (
    <div className="work">
      <div className="answer">
        <h1 tabIndex={-1}>{rich('check.title', { file: <bdi>{props.file.name}</bdi> })}</h1>
        <div className="lead">
          {ready ? (
            <p>{progress ? t('check.page', { page, total }) : t('check.opening')}</p>
          ) : (
            <>
              <EngineLine load={load} />
              <p>{t('check.waiting')}</p>
            </>
          )}
          {props.note}
          {/* Always a line, so the page below does not jump at the first spot. */}
          <p className="found">{!!spots.length && plural('check.found', spots.length)}</p>
        </div>
        <div
          className="progress"
          role="progressbar"
          aria-label={t('check.title', { file: props.file.name })}
          aria-valuenow={Math.round(share * 100)}
        >
          <span style={{ transform: `scaleX(${share})` }} />
        </div>
        <Announce progress={progress} />
        <button type="button" className="button" onClick={props.onCancel}>
          {t('check.cancel')}
        </button>
      </div>
      <div className="document">
        {progress ? (
          <PageImage
            engine={props.engine}
            size={progress.info.pages[preview - 1]!}
            total={total}
            hold
            onFail={ignore}
          >
            {(drawn) => (
              <>
                <Marks
                  key={drawn.page}
                  spots={spots.filter(({ finding }) => finding.page === drawn.page)}
                  size={drawn}
                  selected={null}
                  shown={NONE}
                />
                <ScanLight share={share} />
              </>
            )}
          </PageImage>
        ) : (
          <div className="sheet page-wait" />
        )}
      </div>
    </div>
  )
}

/** Speaks a few times during a long check, not at each page. */
function Announce({ progress }: { progress: Progress | null }) {
  const { t } = useI18n()
  const total = progress?.info.page_count ?? 0
  const step = Math.max(1, Math.ceil(total / 4))
  const page = progress ? Math.floor(progress.done / step) * step : 0
  return (
    <p className="hidden-text" role="status">
      {page > 0 && page < total ? t('check.page', { page, total }) : ''}
    </p>
  )
}

function useSlowly(value: number, wait: number) {
  const [slow, setSlow] = useState(value)
  useEffect(() => {
    if (slow === value) return
    const id = setTimeout(() => setSlow(value), wait)
    return () => clearTimeout(id)
    // The newest value is read when the time is up. Changing it must not start over.
  }, [slow === value]) // eslint-disable-line react-hooks/exhaustive-deps
  return slow
}
