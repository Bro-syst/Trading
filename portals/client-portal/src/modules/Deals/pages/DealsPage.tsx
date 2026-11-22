import { projectApiError } from '@/core/api/errors'
import { useQuery } from '@tanstack/react-query'
import { Link, useLocation, useSearchParams } from 'react-router-dom'
import { useEffect, useState } from 'react'
import './deals.css'
import { fetchDealChats, fetchDeals, type Deal } from '../api/dealsApi'

const labels: Record<Deal['status'], string> = {
  created: 'Создана',
  under_review: 'На рассмотрении',
  in_progress: 'На исполнении',
  paid: 'Оплачена',
  completed: 'Завершена',
  cancelled: 'Отменена',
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
    [...params.entries()].filter(
      ([key, value]) =>
        [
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
        ].includes(key) && value !== '',
    ),
  )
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
  return (
    <section>
      <h1>Сделки</h1>
      {pageNotice && <p role="status">{pageNotice}</p>}
      <nav aria-label="Разделы сделок">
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
        key={location.search}
        onSubmit={(event) => {
          event.preventDefault()
          const data = new FormData(event.currentTarget)
          const next = new URLSearchParams(params)
          for (const key of [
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
          ]) {
            const value = String(data.get(key) ?? '').trim()
            value ? next.set(key, value) : next.delete(key)
          }
          next.delete('offset')
          setParams(next)
        }}
      >
        <details>
          <summary>Фильтры</summary>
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
                    {chat.platform ? ` · ${chat.platform}` : ''}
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
          <button type="submit">Применить</button>
        </details>
      </form>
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
          <p>
            Найдено: {query.data.total}
            {view === 'archive' && ` · Незавершённых: ${query.data.archived_unfinished}`}
          </p>
          {view === 'work' && (
            <p>
              Просрочено: {query.data.groups.overdue} · Сегодня: {query.data.groups.today} · Будущие:{' '}
              {query.data.groups.future} · Без даты: {query.data.groups.undated}
            </p>
          )}
          {query.data.items.length === 0 ? (
            <p>Сделок нет.</p>
          ) : (
            <ul>
              {query.data.items.map((deal, index) => {
                const due = deal.next_action.due_date
                const urgency = !due ? 'Дата не указана' : due < today ? 'Просрочено' : due === today ? 'Сегодня' : due
                const group = !due
                  ? 'Без даты'
                  : due < today
                    ? 'Просрочено'
                    : due === today
                      ? 'Сегодня'
                      : 'Будущие даты'
                const previous = query.data.items[index - 1]?.next_action.due_date
                const previousGroup = !previous
                  ? 'Без даты'
                  : previous < today
                    ? 'Просрочено'
                    : previous === today
                      ? 'Сегодня'
                      : 'Будущие даты'
                return (
                  <li className="card" key={deal.id}>
                    {view === 'work' && (index === 0 || group !== previousGroup) && <h2>{group}</h2>}
                    <Link to={`/deals/${deal.id}${location.search}`}>
                      № {deal.id} · {deal.offer.company_name} · {labels[deal.status]}
                    </Link>
                    <p>
                      Открыта: {deal.created_at} · Изменена: {deal.updated_at}
                    </p>
                    <p>
                      Источник: {deal.offer.source_chat.name} (ID {deal.offer.source_chat.id}){' '}
                      {deal.offer.source_chat.platform ?? ''} · Взял: {deal.executor.name}{' '}
                      {deal.executor.platform ?? ''} · Плательщик: {shown(deal.payer)} · Сумма: {shown(deal.amount)}{' '}
                      {deal.currency ?? ''}
                    </p>
                    <p>
                      {shown(deal.next_action.text)} ·{' '}
                      <span className={due && due < today ? 'deal-overdue' : due === today ? 'deal-today' : ''}>
                        {urgency}
                      </span>{' '}
                      · Куда:{' '}
                      {deal.next_action.party === 'source'
                        ? deal.offer.source_chat.name
                        : deal.next_action.party === 'executor'
                          ? deal.executor.name
                          : 'Не указано'}
                    </p>
                  </li>
                )
              })}
            </ul>
          )}
          <button disabled={offset === 0} onClick={() => change('offset', String(Math.max(0, offset - 50)))}>
            Назад
          </button>
          <button disabled={offset + 50 >= query.data.total} onClick={() => change('offset', String(offset + 50))}>
            Вперёд
          </button>
        </>
      )}
    </section>
  )
}
