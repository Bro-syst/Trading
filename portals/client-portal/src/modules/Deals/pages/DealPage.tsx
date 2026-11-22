import { useState } from 'react'
import { projectApiError } from '@/core/api/errors'
import { useQuery } from '@tanstack/react-query'
import { Link, useLocation, useParams } from 'react-router-dom'
import { DealActions } from './DealActions'
import { fetchDeal, type DealDetail } from '../api/dealsApi'
import '@/shared/workspace.css'
import './deals.css'

const statusLabels: Record<string, string> = {
  created: 'Создана',
  under_review: 'На рассмотрении',
  in_progress: 'На исполнении',
  paid: 'Оплачена',
  completed: 'Завершена',
  cancelled: 'Отменена',
}
const detailLabels: Record<string, string> = {
  subject: 'Назначение',
  delivery: 'Срок',
  conditions: 'Условия',
  restrictions: 'Ограничения',
  vat: 'НДС',
}
const partyLabels = { source: 'Источник', executor: 'Исполнитель' }
const display = (value: string | null) => (value === null ? 'Не указано' : value)
const actionParty = (party: keyof typeof partyLabels | null) => (party ? partyLabels[party] : 'Не указано')
function DealTime({ value }: { value: string | null }) {
  return value ? <time dateTime={value}>{new Date(value).toLocaleString('ru-RU')}</time> : <>Не указано</>
}

function HistoryState({ state }: { state: DealDetail['history'][number]['after'] | null }) {
  if (!state) return <p>Нет предыдущего состояния.</p>
  return (
    <dl>
      <dt>Статус</dt>
      <dd>{statusLabels[state.status]}</dd>
      <dt>Архив</dt>
      <dd>{state.archived ? 'Да' : 'Нет'}</dd>
      <dt>Исполнитель</dt>
      <dd>
        {state.executor.name} (ID {state.executor.id}) {state.executor.platform ?? 'Платформа не указана'}
      </dd>
      <dt>Плательщик</dt>
      <dd>{display(state.payer)}</dd>
      <dt>Сумма и валюта</dt>
      <dd>
        {display(state.amount)} · {display(state.currency)}
      </dd>
      <dt>Проценты источника и продажи</dt>
      <dd>
        {display(state.source_percent)} · {display(state.sale_percent)}
      </dd>
      <dt>Комментарий</dt>
      <dd>{display(state.comment)}</dd>
      <dt>Действие, дата и сторона</dt>
      <dd>
        {display(state.next_action.text)} · {display(state.next_action.due_date)} ·{' '}
        {actionParty(state.next_action.party)}
      </dd>
      <dt>Оплачена</dt>
      <dd>{display(state.paid_at)}</dd>
      <dt>Закрыта</dt>
      <dd>{display(state.closed_at)}</dd>
    </dl>
  )
}
export function DealPage() {
  const [copyMessage, setCopyMessage] = useState('')
  const { dealId } = useParams()
  const id = Number(dealId)
  const location = useLocation()
  const query = useQuery({
    queryKey: ['deal', id],
    queryFn: ({ signal }) => fetchDeal(id, signal),
    enabled: Number.isSafeInteger(id) && id > 0,
  })
  if (!Number.isSafeInteger(id) || id <= 0) return <p>Сделка не найдена.</p>
  if (query.isLoading) return <p>Загрузка…</p>
  if (query.isError || !query.data)
    return (
      <p role="alert">
        {projectApiError(query.error).status === 404
          ? 'Сделка не найдена.'
          : projectApiError(query.error).status === 403
            ? 'Доступ запрещён.'
            : projectApiError(query.error).status === 401
              ? 'Сессия завершена.'
              : 'Не удалось загрузить сделку.'}{' '}
        <button onClick={() => void query.refetch()}>Повторить</button>
      </p>
    )
  const { item, history, documents } = query.data
  return (
    <section className="workspace-page deals-page">
      <Link className="back-link" to={`/deals${location.search}`}>
        К списку сделок
      </Link>
      <div className="page-heading">
        <div>
          <div className="eyebrow">Сделка</div>
          <h1>
            Сделка № {item.id} · {item.offer.company_name}
          </h1>
        </div>
      </div>
      <div className="card deal-main">
        <p className="deal-status-line">
          Статус: <span className="deal-status">{statusLabels[item.status]}</span> {item.archived && '· Архив'}
        </p>
        <p>
          Открыта: <DealTime value={item.created_at} /> · Изменена: <DealTime value={item.updated_at} /> · Оплачена:{' '}
          <DealTime value={item.paid_at} /> · Закрыта: <DealTime value={item.closed_at} />
        </p>
        <p>
          <span className={item.next_action.party === 'source' ? 'deal-action-party' : undefined}>
            Источник: {item.offer.source_chat.name} (ID {item.offer.source_chat.id}){' '}
            {item.offer.source_chat.platform ?? ''}
          </span>{' '}
          ·{' '}
          <span className={item.next_action.party === 'executor' ? 'deal-action-party' : undefined}>
            Исполнитель: {item.executor.name} (ID {item.executor.id}) {item.executor.platform ?? ''}
          </span>
        </p>
        <div className="deal-copy">
          <button
            type="button"
            onClick={() => {
              void (navigator.clipboard ? navigator.clipboard.writeText(item.offer.source_chat.name) : Promise.reject())
                .then(() => setCopyMessage('Название источника скопировано.'))
                .catch(() => setCopyMessage('Не удалось скопировать название.'))
            }}
          >
            Копировать источник
          </button>
          <button
            type="button"
            onClick={() => {
              void (navigator.clipboard ? navigator.clipboard.writeText(item.executor.name) : Promise.reject())
                .then(() => setCopyMessage('Название исполнителя скопировано.'))
                .catch(() => setCopyMessage('Не удалось скопировать название.'))
            }}
          >
            Копировать исполнителя
          </button>
        </div>
        {copyMessage && <p role="status">{copyMessage}</p>}
        <p>
          Плательщик: {display(item.payer)} · Сумма: {display(item.amount)} {item.currency ?? ''}
        </p>
        <p>
          Процент источника: {display(item.source_percent)} · Процент продажи: {display(item.sale_percent)}
        </p>
        <p>Комментарий: {display(item.comment)}</p>
        <p>
          Действие: {display(item.next_action.text)} · Дата: {display(item.next_action.due_date)} · Сторона:{' '}
          {actionParty(item.next_action.party)}
        </p>
      </div>
      <div className="card deal-source">
        <h2>Исходное предложение на момент создания</h2>
        <p>
          Вариант № {item.term_id} · Сообщение № {item.offer.message_id} · Дата {item.offer.offer_date} · ИНН{' '}
          {display(item.offer.inn)}
        </p>
        <p>
          Сумма предложения: {display(item.offer.amount)} · Валюта предложения: {display(item.offer.currency)}
        </p>
        {item.offer.warnings.length > 0 && (
          <p role="alert">Исходные условия неполны или не подтверждены. Проверьте сообщение источника.</p>
        )}
        {Object.entries(item.offer.details).map(([key, value]) => (
          <p key={key}>
            {detailLabels[key]}:{' '}
            {value ??
              (item.offer.raw_details[key as keyof typeof item.offer.raw_details] !== null
                ? 'Не представлено текстом'
                : 'Не указано')}
            {value === null && item.offer.raw_details[key as keyof typeof item.offer.raw_details] !== null && (
              <span>
                {' '}
                · Исходное JSON-значение: {item.offer.raw_details[key as keyof typeof item.offer.raw_details]}
              </span>
            )}
          </p>
        ))}
        <p>
          Ставка источника: {display(item.offer.source_rate.value)} {item.offer.source_rate.unit ?? ''} ·{' '}
          {display(item.offer.source_rate.provenance)} · Основание: {display(item.offer.source_rate.basis ?? null)} ·
          Формулировка: {display(item.offer.source_rate.text ?? null)}
        </p>
        <p>
          Ставка для клиента: {display(item.offer.client_rate.value)} {item.offer.client_rate.unit ?? ''} ·{' '}
          {display(item.offer.client_rate.provenance)} · Основание: {display(item.offer.client_rate.basis ?? null)} ·
          Формулировка: {display(item.offer.client_rate.text ?? null)}
        </p>
        <p>
          <Link to={`/deals/new?term_id=${item.term_id}&readonly=1`}>Посмотреть исходный вариант</Link>
        </p>
      </div>
      <div className="card deal-actions">
        <DealActions detail={query.data} />
      </div>
      <div className="card deal-history">
        <h2>История</h2>
        <ul>
          {history.map((event) => (
            <li key={event.id}>
              <DealTime value={event.at} /> · {event.kind} · {event.actor.name ?? event.actor.id}
              {event.before && ` · ${statusLabels[event.before.status]} → ${statusLabels[event.after.status]}`}
              {event.reason && ` · Причина: ${event.reason}`}
              {event.corrected_event_id && ` · Исправлено событие № ${event.corrected_event_id}`}
              {event.document_ids.length > 0 &&
                ` · Документы: ${event.document_ids
                  .map((documentId) => {
                    const file = documents.find((document) => document.id === documentId)
                    return file ? `${file.name} (№ ${documentId})` : `№ ${documentId}`
                  })
                  .join(', ')}`}
              {event.before?.next_action.text &&
                ` · Прежнее действие: ${event.before.next_action.text} (${event.before.next_action.due_date ?? 'дата не указана'})`}
              <details>
                <summary>Состояние до и после</summary>
                <h3>До</h3>
                <HistoryState state={event.before} />
                <h3>После</h3>
                <HistoryState state={event.after} />
              </details>
            </li>
          ))}
        </ul>
      </div>
    </section>
  )
}
