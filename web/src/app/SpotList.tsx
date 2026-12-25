import { useState } from 'react'
import type { Finding } from '../engine'
import { useI18n } from '../i18n'
import type { Spot } from './Marks'

const BATCH = 50

export function SpotList(props: {
  spots: Spot[]
  selected: string | null
  shown: ReadonlySet<string>
  included: ReadonlySet<string>
  onShown: (shown: ReadonlySet<string>) => void
  onIncluded: (included: ReadonlySet<string>) => void
  onSelect: (finding: Finding, scroll: boolean) => void
}) {
  const { t } = useI18n()
  const { spots, shown, onShown } = props
  const withText = spots.filter(({ finding }) => finding.text)
  const allShown = withText.length > 0 && withText.every(({ finding }) => shown.has(finding.id))
  const groups = [
    { title: t('list.readable'), verdict: 'leak' },
    { title: t('list.undecided'), verdict: 'uncertain' },
  ] as const

  return (
    <div className="list">
      {withText.length > 1 && (
        <button
          type="button"
          className="link show-all"
          onClick={() =>
            onShown(new Set(allShown ? [] : withText.map(({ finding }) => finding.id)))
          }
        >
          {t(allShown ? 'list.hide_all' : 'list.show_all')}
        </button>
      )}
      {groups.map(({ title, verdict }) => {
        const mine = spots.filter(({ finding }) => finding.verdict === verdict)
        if (!mine.length) return null
        return (
          <section key={verdict} data-verdict={verdict}>
            <h2>{title}</h2>
            <Batch {...props} spots={mine} />
          </section>
        )
      })}
      {spots.length > 0 && (
        <details className="technical">
          <summary>{t('list.details')}</summary>
          <ol lang="en" dir="ltr">
            {spots.slice(0, BATCH).map(({ number, finding }) => (
              <li key={finding.id} value={number}>
                {finding.reason}
              </li>
            ))}
          </ol>
        </details>
      )}
    </div>
  )
}

function Batch({ spots, ...props }: Parameters<typeof SpotList>[0]) {
  const { plural } = useI18n()
  const [limit, setLimit] = useState(BATCH)
  const left = spots.length - limit
  return (
    <>
      <ol>
        {spots.slice(0, limit).map((spot) => (
          <Item key={spot.finding.id} spot={spot} {...props} />
        ))}
      </ol>
      {left > 0 && (
        <button type="button" className="link" onClick={() => setLimit(limit + BATCH)}>
          {plural('list.more', Math.min(left, BATCH))}
        </button>
      )}
    </>
  )
}

const toggled = (set: ReadonlySet<string>, id: string) => {
  const next = new Set(set)
  if (!next.delete(id)) next.add(id)
  return next
}

function Item({
  spot: { number, finding },
  selected,
  shown,
  included,
  onShown,
  onIncluded,
  onSelect,
}: { spot: Spot } & Omit<Parameters<typeof SpotList>[0], 'spots'>) {
  const { t, plural } = useI18n()
  const open = shown.has(finding.id)
  return (
    <li className="item" data-selected={selected === finding.id || undefined}>
      <button
        type="button"
        className="item-go"
        aria-current={selected === finding.id || undefined}
        onClick={() => onSelect(finding, true)}
      >
        <span className="item-number">{number}</span>
        <span>
          <span className="item-what">{t(`finding.${finding.code}`)}</span>
          <span className="item-where">{t('list.page', { page: finding.page })}</span>
        </span>
      </button>
      {finding.text && (
        <div className="item-text">
          {open ? (
            <p className="evidence" dir="auto">
              {finding.text}
            </p>
          ) : (
            <p className="masked">
              <span aria-hidden="true" className="masked-bar" />
              {finding.words > 0 && plural('list.words', finding.words)}
            </p>
          )}
          <button
            type="button"
            className="button small"
            aria-expanded={open}
            aria-label={t(open ? 'list.hide_label' : 'list.show_label', { number })}
            onClick={() => {
              onShown(toggled(shown, finding.id))
              if (!open) onSelect(finding, false)
            }}
          >
            {t(open ? 'list.hide' : 'list.show')}
          </button>
        </div>
      )}
      {finding.verdict === 'uncertain' && finding.fixable && (
        <label className="tick">
          <input
            type="checkbox"
            checked={included.has(finding.id)}
            onChange={() => onIncluded(toggled(included, finding.id))}
          />
          {t('list.include')}
        </label>
      )}
      {finding.verdict === 'leak' && !finding.fixable && (
        <p className="item-where">{t('list.manual')}</p>
      )}
    </li>
  )
}
