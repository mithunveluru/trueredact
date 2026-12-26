import { useState } from 'react'
import { LoopbackEngine, type Engine } from '../engine'
import { LANGUAGES, useI18n, type Language } from '../i18n'
import { REPOSITORY } from './files'

export function Header() {
  const { t, language, setLanguage } = useI18n()
  return (
    <header className="header">
      <p className="wordmark" translate="no" dir="ltr">
        True<span>Redact</span>
      </p>
      <label className="language">
        <span className="hidden-text">{t('footer.language')}</span>
        <select value={language} onChange={(e) => setLanguage(e.target.value as Language)}>
          {Object.entries(LANGUAGES).map(([code, name]) => (
            <option key={code} value={code} lang={code}>
              {name}
            </option>
          ))}
        </select>
      </label>
    </header>
  )
}

export function Footer({ engine }: { engine: Engine }) {
  const { t } = useI18n()
  const [closed, setClosed] = useState(false)
  return (
    <footer className="footer">
      <a href="#guide">{t('footer.guide')}</a>
      <a href="#limits">{t('footer.limits')}</a>
      <a href="#privacy">{t('footer.privacy')}</a>
      <a href="./notices.txt">{t('footer.licences')}</a>
      <a href={REPOSITORY}>{t('footer.source')}</a>
      <a href={`${REPOSITORY}/issues/new?title=Translation`}>{t('footer.translate')}</a>
      {engine instanceof LoopbackEngine && (
        <span role="status">
          {closed ? (
            t('local.closed')
          ) : (
            <button
              type="button"
              className="link"
              onClick={() => void engine.quit().then(() => setClosed(true))}
            >
              {t('local.quit')}
            </button>
          )}
        </span>
      )}
    </footer>
  )
}
