import type { ReactNode } from 'react'
import { ENGINE_BYTES, type Engine, type ProblemCode } from '../engine'
import { useI18n } from '../i18n'
import { ChooseFile } from './ChooseFile'
import { REPOSITORY } from './files'

const RETRY: ProblemCode[] = ['load_failed', 'offline', 'crashed']
const COMMAND_LINE: ProblemCode[] = ['too_large', 'too_many_pages', 'crashed']

export function Problem(props: {
  code: ProblemCode
  engine: Engine
  note: ReactNode
  onFile: (file: File) => void
  onRetry: () => void
}) {
  const { t, megabytes } = useI18n()
  const { code } = props
  const { limits } = props.engine
  const retry = RETRY.includes(code)
  return (
    <div className="problem" data-code={code}>
      <div className="answer">
        <h1 tabIndex={-1}>{t(`problem.${code}.title`)}</h1>
        <p className="lead">
          {t(`problem.${code}.body`, {
            limit: code === 'too_large' ? limits.megabytes : limits.pages,
            total: megabytes(ENGINE_BYTES),
          })}
        </p>
        {props.note}
        {code !== 'old_browser' && (
          <div className="actions">
            {retry && (
              <button type="button" className="button primary" onClick={props.onRetry}>
                {t('problem.retry')}
              </button>
            )}
            <ChooseFile
              onFile={props.onFile}
              label={t(code === 'not_pdf' ? 'start.choose' : 'result.another')}
              quiet={retry}
            />
          </div>
        )}
        {COMMAND_LINE.includes(code) && !props.engine.local && (
          <p>
            <a href={`${REPOSITORY}#readme`}>{t('problem.command_line')}</a>
          </p>
        )}
      </div>
    </div>
  )
}
