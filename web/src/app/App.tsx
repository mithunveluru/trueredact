import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  useSyncExternalStore,
} from 'react'
import {
  EngineProblem,
  type DocumentInfo,
  type Engine,
  type Finding,
  type FixResult,
  type ProblemCode,
  type ScanResult,
} from '../engine'
import { Checking, type Progress } from './Checking'
import { Fixed } from './Fixed'
import { Footer, Header } from './Frame'
import { fixedName, saveFile } from './files'
import { Guard } from './Guard'
import { useI18n } from '../i18n'
import { Info, INFO_TITLES, useInfoName, type InfoName } from './Info'
import { forgetPage } from './PageImage'
import { Problem } from './Problem'
import { Result } from './Result'
import { Start } from './Start'
import { useFileDrop } from './useFileDrop'
import { useSteps, type Step } from './useSteps'

type View =
  | { name: 'start' }
  | { name: 'checking'; run: AbortController; file: File; progress: Progress | null }
  | { name: 'result'; file: File; info: DocumentInfo; result: ScanResult }
  | { name: 'fixed'; file: File; info: DocumentInfo; result: ScanResult; fix: FixResult }
  | { name: 'problem'; code: ProblemCode; file: File | null }

const codeOf = (error: unknown): ProblemCode =>
  error instanceof EngineProblem ? error.code : 'crashed'

const firstView = (tooOld: boolean): View =>
  tooOld ? { name: 'problem', code: 'old_browser', file: null } : { name: 'start' }

export function App({ engine, tooOld }: { engine: Engine; tooOld: boolean }) {
  const { plural } = useI18n()
  const [view, setView] = useState<View>(() => firstView(tooOld))
  const now = useRef(view)
  useLayoutEffect(() => {
    now.current = view
  }, [view])
  /** Files that came with this one and were left out. */
  const [others, setOthers] = useState(0)
  const [shown, setShown] = useState<ReadonlySet<string>>(new Set())
  const run = useRef<AbortController | null>(null)
  const load = useSyncExternalStore(
    useCallback((notify) => engine.watch(notify), [engine]),
    () => engine.load,
  )

  const stop = useCallback(() => {
    if (!run.current) return
    run.current.abort()
    run.current = null
    engine.cancel()
  }, [engine])

  const runCheck = useCallback(
    async (file: File) => {
      stop()
      const mine = new AbortController()
      run.current = mine
      setShown(new Set())
      setView({ name: 'checking', run: mine, file, progress: null })
      let info: DocumentInfo | null = null
      let found: Finding[] = []
      const show = (progress: Progress) => {
        if (run.current === mine) setView({ name: 'checking', run: mine, file, progress })
      }
      try {
        const result = await engine.scan(file, {
          signal: mine.signal,
          onOpen: (opened) => {
            info = opened
            show({ info: opened, done: 0, found })
          },
          onPage: ({ page, findings }, opened) => {
            found = [...found, ...findings]
            show({ info: opened, done: page, found })
          },
        })
        if (run.current === mine && info) setView({ name: 'result', file, info, result })
      } catch (error) {
        if (run.current === mine) setView({ name: 'problem', code: codeOf(error), file })
      }
    },
    [engine, stop],
  )

  const show = useCallback(
    (step: Step) => {
      const { current } = now
      if (step === 0) {
        stop()
        forgetPage()
        setView(firstView(tooOld))
        return true
      }
      if (step === 2) return current.name === 'fixed'
      if (current.name === 'fixed') {
        const { file, info, result } = current
        setView({ name: 'result', file, info, result })
      }
      return current.name !== 'start'
    },
    [stop, tooOld],
  )
  const { enter, leave } = useSteps(show)

  const check = useCallback(
    (file: File, left = 0) => {
      setOthers(left)
      enter(1)
      void runCheck(file)
    },
    [enter, runCheck],
  )

  useLocalFile(engine, 'file' in view ? view.file : null, check)

  const restart = useCallback(() => {
    // The work ends now, and the start comes with the step back.
    stop()
    leave()
  }, [stop, leave])

  const fail = useCallback((error: unknown) => {
    setView((now) => ({
      name: 'problem',
      code: codeOf(error),
      file: 'file' in now ? now.file : null,
    }))
  }, [])

  const dragging = useFileDrop(check, !tooOld)

  useIdleStart(engine, tooOld)
  const info = useInfoName()
  useTitle(info)
  const main = useFocusOnChange(view.name, info)
  // A new file is a new screen, also when it replaces one that is being checked.
  const screen = useIdentity('run' in view ? view.run : view.name)

  const note = others > 0 && <p className="unsure">{plural('files.skipped', others)}</p>

  return (
    <>
      <Header />
      {info && (
        <main className="main" data-info={info}>
          <Info name={info} engine={engine} onFile={tooOld ? null : check} />
        </main>
      )}
      <main ref={main} className="main" data-view={view.name} hidden={!!info}>
        <Guard key={screen} onError={fail}>
          {view.name === 'start' && (
            <Start engine={engine} load={load} dragging={dragging} onFile={check} onFail={fail} />
          )}
          {view.name === 'checking' && (
            <Checking
              engine={engine}
              file={view.file}
              load={load}
              progress={view.progress}
              note={note}
              onCancel={restart}
            />
          )}
          {view.name === 'result' && (
            <Result
              key={view.file.name + view.file.lastModified}
              engine={engine}
              file={view.file}
              info={view.info}
              result={view.result}
              load={load}
              note={note}
              shown={shown}
              onShown={setShown}
              onAnother={restart}
              onFail={fail}
              onFixed={(fix) => {
                // A copy that still leaks is not handed over before that is said.
                if (fix.file && !fix.manual.length)
                  saveFile(fix.file, fixedName(view.file.name, false))
                enter(2)
                setView({ ...view, name: 'fixed', fix })
              }}
            />
          )}
          {view.name === 'fixed' && (
            <Fixed
              engine={engine}
              file={view.file}
              info={view.info}
              result={view.result}
              fix={view.fix}
              note={note}
              shown={shown}
              onShown={setShown}
              onAnother={restart}
              onFail={fail}
            />
          )}
          {view.name === 'problem' && (
            <Problem
              code={view.code}
              engine={engine}
              file={view.file}
              note={note}
              onFile={check}
              onRetry={view.file ? () => check(view.file!, others) : restart}
            />
          )}
        </Guard>
      </main>
      <Footer engine={engine} />
    </>
  )
}

/**
 * The local program holds the file in a process of its own, which would go on after the tab
 * is closed. A browser can bring the page back as it was, and then the file is checked again.
 */
function useLocalFile(engine: Engine, file: File | null, check: (file: File) => void) {
  useEffect(() => {
    if (!engine.local) return
    const close = () => engine.cancel()
    const reopen = (event: PageTransitionEvent) => {
      if (event.persisted && file) check(file)
    }
    window.addEventListener('pagehide', close)
    window.addEventListener('pageshow', reopen)
    return () => {
      window.removeEventListener('pagehide', close)
      window.removeEventListener('pageshow', reopen)
    }
  }, [engine, file, check])
}

/** A number that changes when `value` becomes another one. */
function useIdentity(value: unknown) {
  const [seen, setSeen] = useState({ value, count: 0 })
  if (seen.value === value) return seen.count
  setSeen({ value, count: seen.count + 1 })
  return seen.count + 1
}

/** Fetches the engine once the page has settled, unless the visitor saves data. */
function useIdleStart(engine: Engine, tooOld: boolean) {
  useEffect(() => {
    if (tooOld || savesData()) return
    const start = () => void engine.prepare()
    if ('requestIdleCallback' in window) {
      const id = requestIdleCallback(start, { timeout: 4000 })
      return () => cancelIdleCallback(id)
    }
    const id = setTimeout(start, 1500)
    return () => clearTimeout(id)
  }, [engine, tooOld])
}

export function savesData() {
  const connection = (navigator as { connection?: { saveData?: boolean } }).connection
  return connection?.saveData === true || matchMedia('(prefers-reduced-data: reduce)').matches
}

function useTitle(info: InfoName | null) {
  const { t } = useI18n()
  const title = info ? `${t(INFO_TITLES[info])} | TrueRedact` : `TrueRedact. ${t('start.title')}`
  useEffect(() => {
    document.title = title
  }, [title])
}

/** The control that was pressed is gone after a change, so focus goes to the new heading. */
function useFocusOnChange(view: string, info: InfoName | null) {
  const main = useRef<HTMLElement>(null)
  // What happens to the file behind a page to read does not disturb the reader.
  const name = info ?? view
  const first = useRef(name)
  useEffect(() => {
    if (first.current === name) return
    first.current = ''
    document.querySelector<HTMLElement>('main:not([hidden]) h1')?.focus({ preventScroll: true })
    window.scrollTo({ top: 0 })
  }, [name])
  return main
}
