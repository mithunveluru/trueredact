import { ENGINE_BYTES, EngineProblem, type Engine, type LoadState } from '../engine'
import { useI18n } from '../i18n'
import { HeroBar } from '../motion/HeroBar'
import { savesData } from './App'
import { ChooseFile } from './ChooseFile'
import { examples } from './files'

export function Start(props: {
  engine: Engine
  load: LoadState
  dragging: boolean
  onFile: (file: File) => void
  onFail: (error: unknown) => void
}) {
  const { t } = useI18n()

  const example = async () => {
    try {
      const response = await fetch(`${import.meta.env.BASE_URL}example.pdf`)
      if (!response.ok) throw new Error(String(response.status))
      const file = new File([await response.blob()], 'example.pdf')
      examples.add(file)
      props.onFile(file)
    } catch (error) {
      props.onFail(new EngineProblem(navigator.onLine ? 'load_failed' : 'offline', String(error)))
    }
  }

  return (
    <div className="start">
      <div className="answer">
        <h1 tabIndex={-1}>{t('start.title')}</h1>
        <p className="lead">{t('start.lead')}</p>
      </div>
      <div className="sheet drop" data-over={props.dragging || undefined}>
        <HeroBar />
        <div className="drop-actions">
          <ChooseFile onFile={props.onFile} />
          <p className="drop-hint">{props.dragging ? t('start.dropping') : t('start.drop')}</p>
          <button type="button" className="link" onClick={() => void example()}>
            {t('start.example')}
          </button>
        </div>
      </div>
      <div className="promise">
        <p>
          <strong>{t('start.private')}</strong>
        </p>
        <details>
          <summary>{t('start.how')}</summary>
          <p>{t(props.engine.local ? 'start.how_local' : 'start.how_body')}</p>
        </details>
        {!props.engine.local && <EngineLine load={props.load} />}
      </div>
    </div>
  )
}

export function EngineLine({ load }: { load: LoadState }) {
  const { t, megabytes } = useI18n()
  const text = {
    idle: () => (savesData() ? t('engine.saver', { total: megabytes(ENGINE_BYTES) }) : ''),
    loading: () =>
      load.state === 'loading'
        ? t('engine.loading', { loaded: megabytes(load.loaded), total: megabytes(load.total) })
        : '',
    starting: () => t('engine.starting'),
    ready: () => t('engine.ready'),
    failed: () => '',
  }[load.state]()
  return (
    <p className="engine-line" data-state={load.state}>
      {text}
    </p>
  )
}
