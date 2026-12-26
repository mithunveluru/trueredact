import { useSyncExternalStore } from 'react'
import type { Engine } from '../engine'
import { useI18n, type TextKey } from '../i18n'
import { ChooseFile } from './ChooseFile'
import { REPOSITORY } from './files'

/** Pages to read. Each has its own address, and an open file stays open behind them. */
export type InfoName = 'guide' | 'limits' | 'privacy'

export const INFO_TITLES: Record<InfoName, TextKey> = {
  guide: 'guide.title',
  limits: 'limits.title',
  privacy: 'privacy.title',
}

const infoInAddress = () => {
  const name = location.hash.slice(1)
  return Object.hasOwn(INFO_TITLES, name) ? (name as InfoName) : null
}
const onAddress = (notify: () => void) => {
  window.addEventListener('hashchange', notify)
  return () => window.removeEventListener('hashchange', notify)
}
export const useInfoName = () => useSyncExternalStore(onAddress, infoInAddress)

export const leaveInfo = () => {
  if (infoInAddress()) location.hash = ''
}

const SOURCES = {
  libreoffice: [
    'LibreOffice Help',
    'https://help.libreoffice.org/latest/en-US/text/shared/guide/redaction.html',
  ],
  preview: [
    'Apple Support',
    'https://support.apple.com/guide/preview/annotate-a-pdf-prvw11580/mac',
  ],
  github: [
    'GitHub Docs',
    'https://docs.github.com/en/pages/getting-started-with-github-pages/what-is-github-pages',
  ],
} as const

function Source({ name }: { name: keyof typeof SOURCES }) {
  const [label, address] = SOURCES[name]
  return (
    <p>
      <a href={address} lang="en">
        {label}
      </a>
    </p>
  )
}

const STEPS: [TextKey, TextKey][] = [
  ['guide.original_title', 'guide.original_body'],
  ['guide.source_title', 'guide.source_body'],
  ['guide.remove_title', 'guide.remove_body'],
  ['guide.everywhere_title', 'guide.everywhere_body'],
  ['guide.unseen_title', 'guide.unseen_body'],
  ['guide.pictures_title', 'guide.pictures_body'],
  ['guide.check_title', 'guide.check_body'],
]

function Guide({ onFile }: { onFile: ((file: File) => void) | null }) {
  const { t } = useI18n()
  return (
    <>
      <ol className="steps">
        {STEPS.map(([title, body]) => (
          <li key={title}>
            <h2>{t(title)}</h2>
            <p>{t(body)}</p>
          </li>
        ))}
      </ol>
      {onFile && (
        <div className="actions">
          <ChooseFile onFile={onFile} />
        </div>
      )}
      <section>
        <h2>{t('guide.sent_title')}</h2>
        <p>{t('guide.sent_body')}</p>
      </section>
      <section>
        <h2>{t('guide.tools_title')}</h2>
        <p>{t('guide.tools_body')}</p>
        <p>{t('guide.libreoffice')}</p>
        <Source name="libreoffice" />
        <p>{t('guide.preview')}</p>
        <Source name="preview" />
      </section>
    </>
  )
}

const LIMITS: [TextKey, TextKey[]][] = [
  [
    'limits.skipped_title',
    ['limits.pictures', 'limits.attachments', 'limits.properties', 'limits.uncovered'],
  ],
  [
    'limits.wrong_title',
    ['limits.see_through', 'limits.labels', 'limits.photo', 'limits.half', 'limits.programs'],
  ],
  ['limits.fix_title', ['limits.fix_places', 'limits.fix_short', 'limits.fix_signature']],
]

function LimitsPage({ engine }: { engine: Engine }) {
  const { t } = useI18n()
  return (
    <>
      {LIMITS.map(([title, lines]) => (
        <section key={title}>
          <h2>{t(title)}</h2>
          <ul className="points">
            {lines.map((line) => (
              <li key={line}>{t(line)}</li>
            ))}
          </ul>
        </section>
      ))}
      <section>
        <h2>{t('limits.size_title')}</h2>
        <p>{t('limits.size', { ...engine.limits })}</p>
        {!engine.local && (
          <p>
            <a href={`${REPOSITORY}#readme`}>{t('problem.command_line')}</a>
          </p>
        )}
      </section>
      <p>
        <a href={`${REPOSITORY}/blob/main/docs/LIMITS.md`}>{t('limits.full')}</a>
      </p>
    </>
  )
}

function Privacy({ local }: { local: boolean }) {
  const { t } = useI18n()
  return (
    <>
      <section>
        <h2>{t('privacy.file_title')}</h2>
        <p>{t(local ? 'privacy.file_local' : 'privacy.file_web')}</p>
        <p>{t('privacy.file_kept')}</p>
      </section>
      <section>
        <h2>{t('privacy.stored_title')}</h2>
        <p>{t(local ? 'privacy.stored_local' : 'privacy.stored_web')}</p>
      </section>
      {!local && (
        <section>
          <h2>{t('privacy.visit_title')}</h2>
          <p>{t('privacy.visit_body')}</p>
          <Source name="github" />
        </section>
      )}
      <section>
        <h2>{t('privacy.test_title')}</h2>
        <p>{t(local ? 'start.how_local' : 'start.how_body')}</p>
      </section>
    </>
  )
}

const LEADS: Record<InfoName, TextKey> = {
  guide: 'guide.lead',
  limits: 'limits.lead',
  privacy: 'privacy.lead',
}

export function Info(props: {
  name: InfoName
  engine: Engine
  /** Nothing where the browser cannot check a file. */
  onFile: ((file: File) => void) | null
}) {
  const { t } = useI18n()
  const { name, engine } = props
  return (
    <div className="info">
      <a href="#">{t('info.back')}</a>
      <h1 tabIndex={-1}>{t(INFO_TITLES[name])}</h1>
      <p className="lead">{t(LEADS[name])}</p>
      {name === 'guide' && <Guide onFile={props.onFile} />}
      {name === 'limits' && <LimitsPage engine={engine} />}
      {name === 'privacy' && <Privacy local={engine.local} />}
    </div>
  )
}
