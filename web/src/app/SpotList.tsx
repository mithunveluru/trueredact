import { useState } from 'react'
import type { Finding } from '../engine'
import { useI18n, type TextKey } from '../i18n'
import { areasOf, nameOf, whyOf, type Spot } from './Marks'

const BATCH = 50
/** More undecided places of one kind than this are one entry, with one decision. */
const KIND = 5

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
  const [listed, setListed] = useState<ReadonlySet<string>>(new Set())
  const withText = spots.filter(({ finding }) => finding.text)
  const allShown = withText.length > 0 && withText.every(({ finding }) => shown.has(finding.id))
  const openToo = spots.filter(({ finding }) => finding.code === 'repeated')
  const groups = [
    {
      title: t('list.readable'),
      verdict: 'leak',
      mine: spots.filter(({ finding }) => finding.verdict === 'leak'),
    },
    { title: t('list.repeated'), verdict: 'uncertain', mine: openToo },
    {
      title: t('list.undecided'),
      verdict: 'uncertain',
      mine: spots.filter((spot) => spot.finding.verdict === 'uncertain' && !openToo.includes(spot)),
    },
  ]

  return (
    <div className="list">
      {withText.length > 1 && (
        <button
          type="button"
          className="link show-all"
          onClick={() => {
            onShown(new Set(allShown ? [] : withText.map(({ finding }) => finding.id)))
            if (!allShown) setListed(new Set(withText.map(({ finding }) => nameOf(finding))))
          }}
        >
          {t(allShown ? 'list.hide_all' : 'list.show_all')}
        </button>
      )}
      {groups.map(({ title, verdict, mine }) => {
        if (!mine.length) return null
        const kinds = new Map<TextKey, Spot[]>()
        for (const spot of verdict === 'uncertain' ? mine : []) {
          const name = nameOf(spot.finding)
          kinds.set(name, [...(kinds.get(name) ?? []), spot])
        }
        const large = [...kinds].filter(([, same]) => same.length > KIND)
        const single = mine.filter(
          ({ finding }) => !large.some(([name]) => name === nameOf(finding)),
        )
        return (
          <section key={title} data-verdict={verdict}>
            <h2>{title}</h2>
            {large.map(([name, same]) => (
              <Kind
                key={name}
                {...props}
                name={name}
                spots={same}
                open={listed.has(name)}
                onOpen={() => setListed(toggled(listed, name))}
              />
            ))}
            {single.length > 0 && <Batch {...props} spots={single} />}
          </section>
        )
      })}
      {spots.length > 0 && (
        <details className="technical">
          <summary>{t('list.details')}</summary>
          <dl>
            {[...new Map(spots.map(({ finding }) => [nameOf(finding), whyOf(finding)]))].map(
              ([name, why]) => (
                <div key={name}>
                  <dt>{t(name)}</dt>
                  <dd>{t(why)}</dd>
                </div>
              ),
            )}
          </dl>
        </details>
      )}
    </div>
  )
}

/** Many places of the same kind, often the same line on each page of a long file. */
function Kind({
  name,
  open,
  onOpen,
  ...props
}: Parameters<typeof SpotList>[0] & { name: TextKey; open: boolean; onOpen: () => void }) {
  const { t, plural } = useI18n()
  const { spots, included } = props
  const ids = spots.filter(({ finding }) => finding.fixable).map(({ finding }) => finding.id)
  const ticked = ids.filter((id) => included.has(id)).length
  const unmarked = spots.every(({ finding }) => isUnmarked(finding))
  return (
    <div className="kind">
      <h3 className="item-what">{t(name)}</h3>
      <p className="item-where">{plural('list.places', spots.length)}</p>
      {unmarked && <p className="item-where">{t('list.unmarked')}</p>}
      {ids.length > 0 && (
        <label className="tick">
          <input
            type="checkbox"
            checked={ticked === ids.length}
            ref={(box) => {
              if (box) box.indeterminate = ticked > 0 && ticked < ids.length
            }}
            onChange={() => {
              const next = new Set(included)
              for (const id of ids) {
                if (ticked < ids.length) next.add(id)
                else next.delete(id)
              }
              props.onIncluded(next)
            }}
          />
          {t('list.include_all')}
        </label>
      )}
      <button type="button" className="button small" aria-expanded={open} onClick={onOpen}>
        {t(open ? 'list.each_hide' : 'list.each_show')}
      </button>
      {open && <Batch {...props} />}
    </div>
  )
}

/** Words that are in the file, but nowhere on the visible page. */
const isUnmarked = (finding: Finding) => !!finding.text && !areasOf(finding).length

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
          <span className="item-what">{t(nameOf(finding))}</span>
          <span className="item-where">{t('list.page', { page: finding.page })}</span>
        </span>
      </button>
      {isUnmarked(finding) && <p className="item-where">{t('list.unmarked')}</p>}
      {finding.text && (
        <div className="item-text">
          {!open && (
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
          <div className="spoken" aria-live="polite">
            {open && (
              <p className="evidence">
                <bdi>{finding.text}</bdi>
              </p>
            )}
          </div>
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
