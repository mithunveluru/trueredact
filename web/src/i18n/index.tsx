import {
  createContext,
  Fragment,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from 'react'
import en from './locales/en.json'
import { LANGUAGES, type Language } from './names'

export { LANGUAGES, type Language }

type Messages = Record<string, string | Partial<Record<Intl.LDMLPluralRule, string>>>
type English = typeof en
type PluralKey = { [K in keyof English]: English[K] extends string ? never : K }[keyof English]
export type TextKey = Exclude<keyof English, PluralKey>
type Values = Record<string, string | number>

/** For a key made from what the engine says. A newer engine can say what has no text yet. */
export const known = (key: string, otherwise: TextKey) =>
  Object.hasOwn(en, key) ? (key as TextKey) : otherwise

const STORED = 'trueredact-language'
const loaders = import.meta.glob<Messages>(['./locales/*.json', '!./locales/en.json'], {
  import: 'default',
})

const isLanguage = (value: string | null): value is Language => !!value && value in LANGUAGES

export function detectLanguage(): Language {
  let stored: string | null = null
  try {
    stored = localStorage.getItem(STORED)
  } catch {
    // Storage can be blocked. The browser's own language still works.
  }
  if (isLanguage(stored)) return stored
  for (const wanted of navigator.languages) {
    const base = wanted.split('-')[0]
    const match = (Object.keys(LANGUAGES) as Language[]).find((l) => l.split('-')[0] === base)
    if (match) return match
  }
  return 'en'
}

export async function loadMessages(language: Language): Promise<Messages> {
  if (language === 'en') return en
  const messages = await loaders[`./locales/${language}.json`]?.()
  return messages ?? en
}

interface I18n {
  language: Language
  setLanguage: (language: Language) => void
  /** A plain sentence. */
  t: (key: TextKey, values?: Values) => string
  /** A sentence that depends on the number `n`. */
  plural: (key: PluralKey, n: number) => string
  /** A sentence with elements in its gaps, such as a file name. */
  rich: (key: TextKey, values: Record<string, ReactNode>) => ReactNode
  list: (items: string[]) => string
  megabytes: (bytes: number) => string
  /** With the word for seconds. */
  seconds: (n: number) => string
}

const Context = createContext<I18n | null>(null)

export function I18nProvider(props: {
  language: Language
  messages: Messages
  children: ReactNode
}) {
  const [{ language, messages }, setCurrent] = useState({
    language: props.language,
    messages: props.messages,
  })

  const setLanguage = useCallback((next: Language) => {
    loadMessages(next).then(
      (loaded) => {
        setCurrent({ language: next, messages: loaded })
        try {
          localStorage.setItem(STORED, next)
        } catch {
          // Not remembered, but still switched.
        }
      },
      () => {
        // No connection and no saved copy yet. The page stays in the language it has.
      },
    )
  }, [])

  const value = useMemo<I18n>(() => {
    const numbers = new Intl.NumberFormat(language)
    const oneDecimal = new Intl.NumberFormat(language, { maximumFractionDigits: 1 })
    const inSeconds = new Intl.NumberFormat(language, {
      style: 'unit',
      unit: 'second',
      unitDisplay: 'long',
    })
    const plurals = new Intl.PluralRules(language)
    const lists = new Intl.ListFormat(language, { type: 'conjunction' })
    const fill = (text: string, values: Values = {}) =>
      text.replace(/\{(\w+)\}/g, (gap, name: string) => {
        const filled = values[name]
        if (filled === undefined) return gap
        return typeof filled === 'number' ? numbers.format(filled) : filled
      })
    const text = (key: string) => (messages[key] ?? en[key as TextKey]) as string
    return {
      language,
      setLanguage,
      t: (key, values) => fill(text(key), values),
      plural: (key, n) => {
        const forms = (messages[key] ?? en[key]) as Partial<Record<Intl.LDMLPluralRule, string>>
        return fill(forms[plurals.select(n)] ?? forms.other ?? '', { n })
      },
      rich: (key, values) =>
        text(key)
          .split(/\{(\w+)\}/)
          .map((part, i) => <Fragment key={i}>{i % 2 ? values[part] : part}</Fragment>),
      list: (items) => lists.format(items),
      megabytes: (bytes) => oneDecimal.format(bytes / 1_000_000),
      seconds: (n) => inSeconds.format(n),
    }
  }, [language, messages, setLanguage])

  useEffect(() => {
    document.documentElement.lang = language
    document.documentElement.dir = language === 'ar' ? 'rtl' : 'ltr'
  }, [language])

  return <Context value={value}>{props.children}</Context>
}

export function useI18n(): I18n {
  const value = useContext(Context)
  if (!value) throw new Error('No language provider')
  return value
}
