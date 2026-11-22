import { projectApiError } from '@/core/api/errors'
import { useQuery } from '@tanstack/react-query'
import { Link, useLocation, useSearchParams } from 'react-router-dom'
import { useEffect, useState, Fragment } from 'react'
import '@/shared/workspace.css'
import './deals.css'
import { fetchDealChats, fetchDeals } from '../api/dealsApi'
import { formatDay, formatStamp, platformLabel, statusLabels as labels } from './format'

const filterKeys = [
  'term_id',
  'deal_id',
  'status',
  'source_chat_id',
  'executor_chat_id',
  'payer',
  'company',
  'opened_from',
  'opened_to',
  'closed_from',
  'closed_to',
]
const filterLabels: Record<string, string> = {
  deal_id: 'Сделка №',
  term_id: 'Вариант предложения №',
  company: 'Компания или ИНН',
  payer: 'Плательщик',
  status: 'Статус',
  source_chat_id: 'Источник',
  executor_chat_id: 'Исполнитель',
  opened_from: 'Открыта с',
  opened_to: 'Открыта по',
  closed_from: 'Закрыта с',
  closed_to: 'Закрыта по',
}
function localDate() {
  const now = new Date()
  return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}-${String(now.getDate()).padStart(2, '0')}`
}
const shown = (value: string | null) => (value === null ? 'Не указано' : value)
export function DealsPage() {
  const [params, setParams] = useSearchParams()
  const location = useLocation()
  const [today, setToday] = useState(localDate)
  const [pageNotice, setPageNotice] = useState('')
  const [zone, setZone] = useState(() => Intl.DateTimeFormat().resolvedOptions().timeZone)
  const chats = useQuery({ queryKey: ['deal-chats'], queryFn: ({ signal }) => fetchDealChats(signal) })
  useEffect(() => {
    const update = () => {
      setToday(localDate())
      setZone(Intl.DateTimeFormat().resolvedOptions().timeZone)
    }
    const timer = window.setInterval(update, 60000)
    window.addEventListener('focus', update)
    return () => {
      window.clearInterval(timer)
      window.removeEventListener('focus', update)
    }
  }, [])
  const view = ['work', 'closed', 'archive'].includes(params.get('view') ?? '') ? params.get('view')! : 'work'
  const offset = Math.max(0, Number(params.get('offset')) || 0)
  const filters = Object.fromEntries(
    [...params.entries()].filter(([key, value]) => filterKeys.includes(key) && value !== ''),
  )
  const filterCount = Object.keys(filters).length
  const queryParams = { ...filters, view, local_date: today, time_zone: zone, limit: 50, offset }
  const query = useQuery({ queryKey: ['deals', queryParams], queryFn: ({ signal }) => fetchDeals(queryParams, signal) })
  useEffect(() => {
    if (query.data && offset > 0 && offset >= query.data.total) {
      setPageNotice('Последняя страница больше недоступна; показана ближайшая.')
      const next = new URLSearchParams(params)
      next.set('offset', String(Math.max(0, Math.ceil(query.data.total / 50) - 1) * 50))
      setParams(next, { replace: true })
    }
  }, [query.data, offset, params, setParams])
  const change = (key: string, value: string) => {
    const next = new URLSearchParams(params)
    value ? next.set(key, value) : next.delete(key)
    if (key !== 'offset') next.delete('offset')
    setParams(next)
  }
  const removeFilters = (keys: string[]) => {
    const next = new URLSearchParams(params)
    for (const key of keys) next.delete(key)
    next.delete('offset')
    setParams(next)
  }
  const chatName = (id: string) => chats.data?.find((chat) => String(chat.id) === id)?.name ?? `Чат ID ${id}`
  const filterValue = (key: string, value: string) =>
    key === 'status'
      ? (labels[value] ?? value)
      : key === 'source_chat_id' || key === 'executor_chat_id'
        ? chatName(value)
        : /^\d{4}-\d{2}-\d{2}$/.test(value)
          ? formatDay(value)
          : value
  const dueGroup = (due: string | null | undefined) =>
    !due ? 'Без даты' : due < today ? 'Просрочено' : due === today ? 'Сегодня' : 'Будущие даты'
  return (
    <section className="workspace-page deals-page">
      <div className="page-heading">
        <div>
          <div className="eyebrow">Рабочее пространство</div>
          <h1>Сделки</h1>
        </div>
      </div>
      {pageNotice && <p role="status">{pageNotice}</p>}
      <nav className="workspace-nav" aria-label="Разделы сделок">
        {[
          ['work', 'В работе'],
          ['closed', 'Завершённые'],
          ['archive', 'Архив'],
        ].map(([key, label]) => (
          <button key={key} type="button" aria-pressed={view === key} onClick={() => change('view', key)}>
            {label}
          </button>
        ))}
      </nav>
      <form
        className="deal-filters"
        key={location.search}
        onSubmit={(event) => {
          event.preventDefault()
          const data = new FormData(event.currentTarget)
          const next = new URLSearchParams(params)
          for (const key of filterKeys) {
            const value = String(data.get(key) ?? '').trim()
            value ? next.set(key, value) : next.delete(key)
          }
          next.delete('offset')
          setParams(next)
        }}
      >
        <details>
          <summary>
            <span>Фильтры</span>
            {filterCount > 0 && <span className="deal-filter-count">{filterCount}</span>}
          </summary>
          <div className="deal-filter-grid">
            {[
              ['deal_id', 'Номер сделки', 'number'],
              ['term_id', 'Номер варианта', 'number'],
              ['company', 'Компания или ИНН', 'text'],
              ['payer', 'Плательщик', 'text'],
              ['opened_from', 'Открыта с', 'date'],
              ['opened_to', 'Открыта по', 'date'],
              ['closed_from', 'Закрыта с', 'date'],
              ['closed_to', 'Закрыта по', 'date'],
            ].map(([key, label, type]) => (
              <label key={key}>
                {label} <input name={key} type={type} defaultValue={params.get(key) ?? ''} />
              </label>
            ))}
            {(
              [
                ['source_chat_id', 'Источник'],
                ['executor_chat_id', 'Исполнитель'],
              ] as const
            ).map(([key, label]) => (
              <label key={key}>
                {label}{' '}
                <select key={chats.dataUpdatedAt} name={key} defaultValue={params.get(key) ?? ''}>
                  <option value="">Все</option>
                  {params.get(key) && !chats.data?.some((chat) => String(chat.id) === params.get(key)) && (
                    <option value={params.get(key)!}>Чат ID {params.get(key)}</option>
                  )}
                  {chats.data?.map((chat) => (
                    <option key={chat.id} value={chat.id}>
                      {chat.name}
                      {chat.hidden ? ' (скрыт)' : ''}
                      {chat.platform ? ` · ${platformLabel(chat.platform)}` : ''}
                    </option>
                  ))}
                </select>
              </label>
            ))}
            {chats.isError && (
              <p role="alert">
                Каталог чатов недоступен.{' '}
                <button type="button" onClick={() => void chats.refetch()}>
                  Повторить
                </button>
              </p>
            )}
            <label>
              Статус{' '}
              <select name="status" defaultValue={params.get('status') ?? ''}>
                <option value="">Все</option>
                {Object.entries(labels).map(([key, label]) => (
                  <option key={key} value={key}>
                    {label}
                  </option>
                ))}
              </select>
            </label>
          </div>
          <div className="deal-filter-actions">
            <button type="submit">Применить</button>
          </div>
        </details>
      </form>
      {filterCount > 0 && (
        <div className="deal-chips" role="group" aria-label="Применённые фильтры">
          {Object.entries(filters).map(([key, value]) => (
            <span className="deal-chip" key={key}>
              {filterLabels[key]}: <b>{filterValue(key, value)}</b>
              <button
                type="button"
                aria-label={`Убрать фильтр: ${filterLabels[key]}`}
                onClick={() => removeFilters([key])}
              >
                ×
              </button>
            </span>
          ))}
          <button type="button" className="deal-reset" onClick={() => removeFilters(Object.keys(filters))}>
            Сбросить все фильтры
          </button>
        </div>
      )}
      {query.isLoading && <p>Загрузка…</p>}
      {query.isError && (
        <p role="alert">
          {projectApiError(query.error).status === 403
            ? 'Доступ запрещён.'
            : projectApiError(query.error).status === 401
              ? 'Сессия завершена.'
              : 'Не удалось загрузить сделки.'}{' '}
          <button onClick={() => void query.refetch()}>Повторить</button>
        </p>
      )}
      {query.data && (
        <>
          <div className="deal-stats">
            <span>
              Найдено: <b>{query.data.total}</b>
            </span>
            {view === 'archive' && <span>Незавершённых: {query.data.archived_unfinished}</span>}
            {view === 'work' && (
              <>
                <span className={query.data.groups.overdue ? 'deal-overdue' : undefined}>
                  Просрочено: {query.data.groups.overdue}
                </span>
                <span className={query.data.groups.today ? 'deal-today' : undefined}>
                  Сегодня: {query.data.groups.today}
                </span>
                <span>Будущие: {query.data.groups.future}</span>
                <span>Без даты: {query.data.groups.undated}</span>
              </>
            )}
          </div>
          {query.data.items.length === 0 ? (
            <p className="deal-empty">{filterCount > 0 ? 'Сделок по выбранным фильтрам нет.' : 'Сделок нет.'}</p>
          ) : (
            <ul className="deal-list">
              {query.data.items.map((deal, index) => {
                const due = deal.next_action.due_date
                const urgency = !due
                  ? 'Дата не указана'
                  : due < today
                    ? 'Просрочено'
                    : due === today
                      ? 'Сегодня'
                      : formatDay(due)
                const group = dueGroup(due)
                const previousGroup = dueGroup(query.data.items[index - 1]?.next_action.due_date)
                const target =
                  deal.next_action.party === 'source'
                    ? deal.offer.source_chat.name
                    : deal.next_action.party === 'executor'
                      ? deal.executor.name
                      : null
                return (
                  <Fragment key={deal.id}>
                    {view === 'work' && (index === 0 || group !== previousGroup) && (
                      <li className="deal-group">
                        <h2>{group}</h2>
                      </li>
                    )}
                    <li className="card deal-card">
                      <div className="deal-head">
                        <Link className="deal-title" to={`/deals/${deal.id}${location.search}`}>
                          № {deal.id} · {deal.offer.company_name}
                        </Link>
                        <span className={`deal-status deal-status-${deal.status}`}>{labels[deal.status]}</span>
                      </div>
                      <div className="deal-facts">
                        <span>
                          Источник: <b>{deal.offer.source_chat.name}</b>{' '}
                          {platformLabel(deal.offer.source_chat.platform)}
                        </span>
                        <span>
                          Исполнитель: <b>{deal.executor.name}</b> {platformLabel(deal.executor.platform)}
                        </span>
                        <span>
                          Плательщик: <b>{shown(deal.payer)}</b>
                        </span>
                        <span>
                          Сумма: {shown(deal.amount)} {deal.currency ?? ''}
                        </span>
                      </div>
                      <p className="deal-next">
                        {deal.next_action.text === null && !due ? (
                          <span className="deal-next-target">Следующее действие не назначено</span>
                        ) : (
                          <>
                            <span className="deal-next-text">{shown(deal.next_action.text)}</span>
                            <span className={due && due < today ? 'deal-overdue' : due === today ? 'deal-today' : ''}>
                              {urgency}
                            </span>
                            {target && <span className="deal-next-target">Кому: {target}</span>}
                          </>
                        )}
                      </p>
                      <p className="deal-dates">
                        Открыта: {formatStamp(deal.created_at)} · Изменена: {formatStamp(deal.updated_at)}
                      </p>
                    </li>
                  </Fragment>
                )
              })}
            </ul>
          )}
          {(query.data.total > 50 || offset > 0) && (
            <div className="deal-pager">
              <button disabled={offset === 0} onClick={() => change('offset', String(Math.max(0, offset - 50)))}>
                Назад
              </button>
              <button disabled={offset + 50 >= query.data.total} onClick={() => change('offset', String(offset + 50))}>
                Вперёд
              </button>
            </div>
          )}
        </>
      )}
    </section>
  )
}
