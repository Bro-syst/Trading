import { useMemo, useRef, useState, type FormEvent, type ReactNode } from 'react'
import { useMutation } from '@tanstack/react-query'
import '@/shared/workspace.css'
import './companies.css'
import { checkCompany, problemText, type CompanyCandidate, type CompanyCheckReply } from '../api/companyCheckApi'
import {
  buildCompanyCard,
  obj,
  parseCompanyQuery,
  rawLabels,
  statusLabels,
  type CompanyCard,
  type Row,
} from '../model/companyCard'

const dateTime = (iso: string) => {
  const date = new Date(iso)
  return Number.isNaN(date.getTime()) ? iso : date.toLocaleString('ru-RU', { dateStyle: 'short', timeStyle: 'short' })
}

function Rows({ rows }: { rows: Row[] }) {
  return (
    <dl className="cc-rows">
      {rows.map((row) => (
        <div key={row.label}>
          <dt>{row.label}</dt>
          <dd>{row.value}</dd>
        </div>
      ))}
    </dl>
  )
}
function Section({ title, hint, children }: { title: string; hint?: string; children: ReactNode }) {
  return (
    <section className="cc-section">
      <h2>{title}</h2>
      {hint && <p className="muted cc-hint">{hint}</p>}
      {children}
    </section>
  )
}
const Missing = ({ children }: { children: ReactNode }) => <p className="muted cc-missing">{children}</p>

function Card({ card }: { card: CompanyCard }) {
  const hasManagers = card.management.head.length > 0 || card.management.others.length > 0
  return (
    <div className="cc-card">
      {card.alerts.length > 0 && (
        <ul className="cc-alerts" aria-label="Что требует внимания">
          {card.alerts.map((alert) => (
            <li key={alert.text} className={`cc-alert cc-${alert.tone}`}>
              {alert.text}
            </li>
          ))}
        </ul>
      )}
      <Section title="Регистрация">
        {card.registration.length ? <Rows rows={card.registration} /> : <Missing>Сведений о регистрации нет.</Missing>}
        {card.address.length > 0 && <Rows rows={card.address} />}
      </Section>
      <Section title="Руководство">
        {hasManagers ? (
          <>
            {card.management.head.length > 0 && <Rows rows={card.management.head} />}
            {card.management.others.length > 0 && (
              <div className="cc-scroll">
                <table className="cc-table">
                  <thead>
                    <tr>
                      <th scope="col">Руководитель</th>
                      <th scope="col">Должность</th>
                      <th scope="col">ИНН</th>
                      <th scope="col">Примечание</th>
                    </tr>
                  </thead>
                  <tbody>
                    {card.management.others.map((person, index) => (
                      <tr key={`${person.name}-${index}`}>
                        <td>{person.name}</td>
                        <td>{person.role ?? '—'}</td>
                        <td>{person.inn ?? '—'}</td>
                        <td>{person.extra ?? '—'}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </>
        ) : (
          <Missing>DaData не вернула сведений о руководителе.</Missing>
        )}
      </Section>
      <Section title="Учредители" hint={card.capital ? `Уставный капитал: ${card.capital}` : undefined}>
        {card.founders.length ? (
          <div className="cc-scroll">
            <table className="cc-table">
              <thead>
                <tr>
                  <th scope="col">Учредитель</th>
                  <th scope="col">Вид</th>
                  <th scope="col">ИНН</th>
                  <th scope="col">ОГРН</th>
                  <th scope="col">Доля</th>
                </tr>
              </thead>
              <tbody>
                {card.founders.map((founder, index) => (
                  <tr key={`${founder.name}-${index}`}>
                    <td>{founder.name}</td>
                    <td>{founder.kind ?? '—'}</td>
                    <td>{founder.inn ?? '—'}</td>
                    <td>{founder.ogrn ?? '—'}</td>
                    <td>{founder.share ?? '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <Missing>
            DaData не вернула учредителей. Их может не быть в реестре, либо они недоступны на подключённом тарифе.
          </Missing>
        )}
      </Section>
      <Section
        title="Обороты и финансы"
        hint={card.finance?.year ? `Показатели ФНС за ${card.finance.year} год` : undefined}
      >
        {card.finance?.rows.length ? (
          <Rows rows={card.finance.rows} />
        ) : (
          <Missing>
            DaData не вернула финансовых показателей. Обычно они есть не у всех компаний или недоступны на тарифе.
          </Missing>
        )}
      </Section>
      <Section title="Деятельность">
        {card.activities.main.length > 0 && <Rows rows={card.activities.main} />}
        {card.activities.all.length > 1 && (
          <details className="cc-more">
            <summary>Все виды деятельности ({card.activities.all.length})</summary>
            <ul className="cc-plain">
              {card.activities.all.map((activity) => (
                <li key={activity.code}>
                  <b>{activity.code}</b> {activity.name ?? ''}
                  {activity.main && <span className="cc-tag">основной</span>}
                </li>
              ))}
            </ul>
          </details>
        )}
        {card.activities.main.length === 0 && card.activities.all.length === 0 && <Missing>Сведений нет.</Missing>}
      </Section>
      {(card.authorities.length > 0 || card.registers.length > 0) && (
        <Section title="Органы и реестры">
          {card.authorities.length > 0 && <Rows rows={card.authorities} />}
          {card.registers.length > 0 && <Rows rows={card.registers} />}
        </Section>
      )}
      {card.contacts.length > 0 && (
        <Section title="Контакты">
          <Rows rows={card.contacts} />
        </Section>
      )}
      {card.licenses.length > 0 && (
        <Section title={`Лицензии (${card.licenses.length})`}>
          {card.licenses.map((license, index) => (
            <details key={`${license.title}-${index}`} className="cc-more">
              <summary>Лицензия {license.title}</summary>
              <Rows rows={license.rows} />
            </details>
          ))}
        </Section>
      )}
      {(card.predecessors.length > 0 || card.successors.length > 0) && (
        <Section title="Реорганизации">
          {[
            ['Правопредшественники', card.predecessors],
            ['Правопреемники', card.successors],
          ].map(([title, items]) =>
            (items as typeof card.predecessors).length ? (
              <div key={title as string}>
                <h3>{title as string}</h3>
                <ul className="cc-plain">
                  {(items as typeof card.predecessors).map((item, index) => (
                    <li key={`${item.name}-${index}`}>
                      {item.name}
                      {item.inn ? ` · ИНН ${item.inn}` : ''}
                      {item.ogrn ? ` · ОГРН ${item.ogrn}` : ''}
                    </li>
                  ))}
                </ul>
              </div>
            ) : null,
          )}
        </Section>
      )}
    </div>
  )
}

const rawLabel = (key: string) => rawLabels[key] ?? key.replace(/_/g, ' ')
function rawScalar(key: string, value: unknown) {
  if (value === null || value === '') return 'нет данных'
  if (typeof value === 'boolean') return value ? 'да' : 'нет'
  if (typeof value === 'number' && (key.endsWith('_date') || key === 'ogrn_date' || key === 'actuality_date')) {
    const date = new Date(value)
    if (!Number.isNaN(date.getTime())) return date.toLocaleDateString('ru-RU', { timeZone: 'UTC' })
  }
  if (typeof value === 'string' && statusLabels[value] && key === 'status') return statusLabels[value]
  return String(value)
}
/** Ответ DaData целиком, ничего не пропуская: для сверки и для полей, которых нет в карточке. */
function RawTree({ name, value }: { name: string; value: unknown }) {
  if (value !== null && typeof value === 'object') {
    const entries = Array.isArray(value)
      ? value.map((item, index) => [String(index + 1), item] as const)
      : Object.entries(value as Record<string, unknown>)
    return (
      <details className="cc-raw-group">
        <summary>
          {rawLabel(name)}
          {Array.isArray(value) ? ` (${entries.length})` : ''}
        </summary>
        {entries.length === 0 ? (
          <p className="muted">нет данных</p>
        ) : (
          entries.map(([key, item]) => <RawTree key={key} name={key} value={item} />)
        )}
      </details>
    )
  }
  return (
    <div className="cc-raw-row">
      <span>{rawLabel(name)}</span>
      <span>{rawScalar(name, value)}</span>
    </div>
  )
}

function Result({ result }: { result: CompanyCheckReply }) {
  const [picked, setPicked] = useState(0)
  const [open, setOpen] = useState(true)
  const candidate: CompanyCandidate | undefined = result.candidates[picked] ?? result.candidates[0]
  const card = useMemo(
    () => (candidate ? buildCompanyCard(candidate.data, candidate.provider_fields) : null),
    [candidate],
  )
  const problem = problemText(result)
  if (problem)
    return (
      <p role="alert" className={result.state === 'not_found' ? 'cc-alert cc-warn' : 'cc-alert cc-bad'}>
        {problem}
      </p>
    )
  if (!candidate || !card) return null
  return (
    <article className="cc-result" aria-label="Карточка компании">
      <header className="cc-head">
        <div>
          <h2 className="cc-title">{card.title}</h2>
          {card.shortName && <p className="muted">{card.shortName}</p>}
        </div>
        <div className="cc-head-side">
          {card.status && <span className={`cc-status cc-${card.status.tone}`}>{card.status.label}</span>}
          <button
            type="button"
            className="cc-toggle"
            aria-expanded={open}
            aria-controls="cc-result-body"
            onClick={() => setOpen((value) => !value)}
          >
            {open ? 'Свернуть' : 'Развернуть'}
          </button>
        </div>
      </header>
      <div id="cc-result-body" hidden={!open}>
        <Rows rows={card.identifiers} />
        <p className="muted cc-source">
          Источник: DaData · проверено {dateTime(result.checked_at)}. Справочные сведения: в учёте ничего не меняется.
        </p>
        {result.candidates.length > 1 && (
          <div className="cc-picker" role="group" aria-label="Подразделения с этим номером">
            <p className="muted">
              По этому номеру найдено записей: {result.candidates.length}
              {result.possibly_truncated ? ' (список мог быть обрезан)' : ''}. Выберите нужную:
            </p>
            {result.candidates.map((item, index) => {
              const data = obj(item.data)
              const branch =
                data.branch_type === 'MAIN' ? 'головная' : data.branch_type === 'BRANCH' ? 'филиал' : 'запись'
              return (
                <button
                  key={`${item.kpp}-${index}`}
                  type="button"
                  aria-pressed={picked === index}
                  onClick={() => setPicked(index)}
                >
                  {branch} · КПП {item.kpp ?? 'не указан'}
                </button>
              )
            })}
          </div>
        )}
        <Card card={card} />
        <details className="cc-raw">
          <summary>Все данные DaData (как пришли, без изменений)</summary>
          {Object.entries(candidate.provider_fields).map(([key, value]) => (
            <RawTree key={`p-${key}`} name={key} value={value} />
          ))}
          {Object.entries(candidate.data).map(([key, value]) => (
            <RawTree key={key} name={key} value={value} />
          ))}
        </details>
      </div>
    </article>
  )
}

export function CompanyCheckPage() {
  const [value, setValue] = useState('')
  const [error, setError] = useState('')
  const controller = useRef<AbortController | null>(null)
  const lookup = useMutation({
    mutationFn: (query: Parameters<typeof checkCompany>[0]) => {
      controller.current?.abort()
      controller.current = new AbortController()
      return checkCompany(query, controller.current.signal)
    },
  })
  const submit = (event: FormEvent) => {
    event.preventDefault()
    const parsed = parseCompanyQuery(value)
    if ('error' in parsed) {
      setError(parsed.error)
      return
    }
    setError('')
    lookup.mutate(parsed.query)
  }
  return (
    <section className="workspace-page cc-page">
      <div className="page-heading">
        <div>
          <div className="eyebrow">Справочная проверка</div>
          <h1>Проверка компании</h1>
        </div>
      </div>
      <form className="cc-form" onSubmit={submit} noValidate>
        <label htmlFor="company-query">ИНН или ОГРН</label>
        <div className="cc-input-row">
          <input
            id="company-query"
            inputMode="numeric"
            autoComplete="off"
            placeholder="Например, 7707083893"
            value={value}
            aria-invalid={error ? true : undefined}
            aria-describedby="company-query-help"
            onChange={(event) => {
              setValue(event.target.value)
              if (error) setError('')
            }}
          />
          <button type="submit" className="primary" disabled={lookup.isPending}>
            {lookup.isPending ? 'Проверяем…' : 'Проверить'}
          </button>
        </div>
        <p id="company-query-help" className="muted cc-hint">
          ИНН — 10 цифр у организации, 12 у предпринимателя. ОГРН — 13 цифр у организации, 15 у предпринимателя
          (ОГРНИП). Пробелы можно оставить.
        </p>
        {error && (
          <p role="alert" className="cc-alert cc-bad">
            {error}
          </p>
        )}
      </form>
      {lookup.isError && !error && (
        <p role="alert" className="cc-alert cc-bad">
          Не удалось выполнить проверку. Повторите позже; если ошибка остаётся, сообщите администратору.
        </p>
      )}
      {lookup.data && !error && <Result key={lookup.data.checked_at} result={lookup.data} />}
    </section>
  )
}
