import '@fontsource-variable/public-sans/wght.css'
import '@fontsource/courier-prime/latin-400.css'
import '@fontsource/courier-prime/latin-ext-400.css'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { App } from './app/App'
import { browserIsTooOld, createEngine } from './engine'
import { detectLanguage, I18nProvider, loadMessages } from './i18n'
import './styles/tokens.css'
import './styles/app.css'

const engine = createEngine()
const language = detectLanguage()

// The local program has nothing to keep offline, and its pages carry a one time token.
if (import.meta.env.PROD && !engine.local && 'serviceWorker' in navigator) {
  void navigator.serviceWorker.register(`${import.meta.env.BASE_URL}sw.js`).catch(() => {})
}

void loadMessages(language)
  .catch(() => ({}))
  .then((messages) => {
    createRoot(document.getElementById('root')!).render(
      <StrictMode>
        <I18nProvider language={language} messages={messages}>
          <App engine={engine} tooOld={browserIsTooOld()} />
        </I18nProvider>
      </StrictMode>,
    )
  })
