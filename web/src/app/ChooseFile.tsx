import { useRef } from 'react'
import { useI18n } from '../i18n'

export function ChooseFile(props: {
  onFile: (file: File) => void
  label?: string
  quiet?: boolean
}) {
  const { t } = useI18n()
  const input = useRef<HTMLInputElement>(null)
  return (
    <>
      <button
        type="button"
        className={props.quiet ? 'button' : 'button primary'}
        onClick={() => input.current?.click()}
      >
        {props.label ?? t('start.choose')}
      </button>
      <input
        ref={input}
        type="file"
        accept="application/pdf,.pdf"
        hidden
        onChange={(event) => {
          const file = event.target.files?.[0]
          // The same file can be chosen twice in a row.
          event.target.value = ''
          if (file) props.onFile(file)
        }}
      />
    </>
  )
}
