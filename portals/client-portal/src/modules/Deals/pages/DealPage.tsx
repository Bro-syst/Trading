import { useState } from 'react'
import { projectApiError } from '@/core/api/errors'
import { useQuery } from '@tanstack/react-query'
import { Link, useLocation, useParams } from 'react-router-dom'
import { DealActions } from './DealActions'
import { fetchDeal, type DealDetail } from '../api/dealsApi'
import { formatDay, formatStamp, platformLabel, statusLabels } from './format'
import '@/shared/workspace.css'
import './deals.css'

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
  return value ? <time dateTime={value}>{formatStamp(value)}</time> : <>Не указано</>
}
const kindLabels: Record<string, string> = {
  created: 'Сделка создана',
  edited: 'Изменение',
  transitioned: 'Смена статуса',
  cancelled: 'Отмена',
  restored: 'Возврат из отмены',
  corrected: 'Исправление',
  archived: 'В архив',
  unarchived: 'Из архива',
  document_uploaded: 'Загрузка файлов',
}
const provenanceLabels: Record<string, string> = { source: 'из сообщения источника' }
const unitLabel = (unit: string | null | undefined) => (unit === 'percent' ? '%' : (unit ?? ''))
// «3.6 %» and only the notes that are really present, instead of a row of «Не указано».
function rateText(rate: {
  value: string | null
  unit?: string | null
  provenance?: string | null
  basis?: string | null
  text?: string | null
}) {
  if (rate.value === null) return rate.text ? `Не указано · Формулировка: ${rate.text}` : 'Не указано'
  const parts = [`${rate.value} ${unitLabel(rate.unit)}`.trim()]
  if (rate.provenance) parts.push(provenanceLabels[rate.provenance] ?? rate.provenance)
  if (rate.basis) parts.push(`Основание: ${rate.basis}`)
  if (rate.text) parts.push(`Формулировка: ${rate.text}`)
  return parts.join(' · ')
}
function Field({ label, children, wide }: { label: string; children: React.ReactNode; wide?: boolean }) {
  return (
    <div className={wide ? 'deal-field deal-field-wide' : 'deal-field'}>
      <dt>{label}</dt>
      <dd>{children}</dd>
    </div>
  )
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
  const copy = (name: string, done: string) => {
    void (navigator.clipboard ? navigator.clipboard.writeText(name) : Promise.reject())
      .then(() => setCopyMessage(done))
      .catch(() => setCopyMessage('Не удалось скопировать название.'))
  }
  const parties = [
    { role: 'Источник', key: 'source', chat: item.offer.source_chat, done: 'Название источника скопировано.' },
    { role: 'Исполнитель', key: 'executor', chat: item.executor, done: 'Название исполнителя скопировано.' },
  ] as const
  // Only the terms that are really present take space; the empty ones go into one short line.
  const offer = item.offer
  const sourceItems: { label: string; value: React.ReactNode | null; wide?: boolean }[] = [
    { label: 'ИНН', value: offer.inn },
    {
      label: 'Сумма предложения',
      value: offer.amount === null ? null : `${offer.amount} ${offer.currency ?? ''}`.trim(),
    },
    ...Object.entries(offer.details).map(([key, value]) => {
      const raw = offer.raw_details[key as keyof typeof offer.raw_details]
      return {
        label: detailLabels[key],
        wide: key === 'conditions',
        value:
          value ??
          (raw !== null ? (
            <>
              Не представлено текстом<span> · Исходное JSON-значение: {raw}</span>
            </>
          ) : null),
      }
    }),
    ...(
      [
        ['Ставка источника', offer.source_rate],
        ['Ставка для клиента', offer.client_rate],
      ] as const
    ).map(([label, rate]) => ({
      label,
      wide: true,
      value: rate.value === null && !rate.text ? null : rateText(rate),
    })),
  ]
  const sourceFields = sourceItems.filter(
    (field): field is { label: string; value: React.ReactNode; wide?: boolean } =>
      field.value !== null && field.value !== '',
  )
  const sourceEmpty = sourceItems
    .filter((field) => field.value === null || field.value === '')
    .map((field) => field.label)
  const target =
    item.next_action.party === 'source'
      ? item.offer.source_chat.name
      : item.next_action.party === 'executor'
        ? item.executor.name
        : null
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
        <div className="deal-status-line">
          <span className={`deal-status deal-status-${item.status}`}>{statusLabels[item.status]}</span>
          {item.archived && <span className="deal-status">Архив</span>}
        </div>
      </div>
      <div className="card deal-main">
        <div className="deal-next-block">
          <div className="deal-label">Следующее действие</div>
          <p className="deal-next-line">
            {item.next_action.text === null && !item.next_action.due_date ? (
              <span>Не назначено</span>
            ) : (
              <>
                <b>{display(item.next_action.text)}</b>
                {item.next_action.due_date && <span>до {formatDay(item.next_action.due_date)}</span>}
                {target && <span>Кому: {target}</span>}
              </>
            )}
          </p>
        </div>
        <div className="deal-parties">
          {parties.map(({ role, key, chat, done }) => (
            <div key={key} className={item.next_action.party === key ? 'deal-party deal-action-party' : 'deal-party'}>
              <div className="deal-label">{role}</div>
              <div className="deal-party-name">
                <b>{chat.name}</b>
                <span>
                  ID {chat.id}
                  {chat.platform ? ` · ${platformLabel(chat.platform)}` : ''}
                </span>
              </div>
              <button
                type="button"
                className="deal-copy-button"
                aria-label={`Копировать название ${key === 'source' ? 'источника' : 'исполнителя'}`}
                onClick={() => copy(chat.name, done)}
              >
                Копировать
              </button>
            </div>
          ))}
        </div>
        {copyMessage && <p role="status">{copyMessage}</p>}
        <dl className="deal-fields">
          <Field label="Плательщик">{display(item.payer)}</Field>
          <Field label="Сумма">
            {display(item.amount)} {item.currency ?? ''}
          </Field>
          <Field label="Процент источника">{display(item.source_percent)}</Field>
          <Field label="Процент продажи">{display(item.sale_percent)}</Field>
          <Field label="Комментарий" wide>
            {display(item.comment)}
          </Field>
        </dl>
        <dl className="deal-fields deal-dates-grid">
          <Field label="Открыта">
            <DealTime value={item.created_at} />
          </Field>
          <Field label="Изменена">
            <DealTime value={item.updated_at} />
          </Field>
          <Field label="Оплачена">
            <DealTime value={item.paid_at} />
          </Field>
          <Field label="Закрыта">
            <DealTime value={item.closed_at} />
          </Field>
        </dl>
      </div>
      <div className="card deal-actions">
        <DealActions detail={query.data} />
      </div>
      <div className="card deal-source">
        <div className="deal-card-title">
          <h2>Исходное предложение</h2>
          <span>на момент создания</span>
        </div>
        <p className="deal-source-meta">
          Вариант № {item.term_id} · Сообщение № {item.offer.message_id} · {formatDay(item.offer.offer_date)}
        </p>
        {item.offer.warnings.length > 0 && (
          <p role="alert" className="deal-warning">
            Исходные условия неполны или не подтверждены. Проверьте сообщение источника.
          </p>
        )}
        {sourceFields.length > 0 && (
          <dl className="deal-fields">
            {sourceFields.map(({ label, value, wide }) => (
              <Field key={label} label={label} wide={wide}>
                {value}
              </Field>
            ))}
          </dl>
        )}
        {sourceEmpty.length > 0 && <p className="deal-source-empty">Не указано: {sourceEmpty.join(', ')}</p>}
        <p>
          <Link to={`/deals/new?term_id=${item.term_id}&readonly=1`}>Посмотреть исходный вариант</Link>
        </p>
      </div>
      <div className="card deal-history">
        <h2>История</h2>
        <ol className="deal-timeline">
          {history.map((event) => {
            const notes = [
              event.before && `${statusLabels[event.before.status]} → ${statusLabels[event.after.status]}`,
              event.reason && `Причина: ${event.reason}`,
              event.corrected_event_id && `Исправлено событие № ${event.corrected_event_id}`,
              event.document_ids.length > 0 &&
                `Документы: ${event.document_ids
                  .map((documentId) => {
                    const file = documents.find((document) => document.id === documentId)
                    return file ? `${file.name} (№ ${documentId})` : `№ ${documentId}`
                  })
                  .join(', ')}`,
              event.before?.next_action.text &&
                `Прежнее действие: ${event.before.next_action.text} (${event.before.next_action.due_date ?? 'дата не указана'})`,
            ].filter(Boolean)
            return (
              <li key={event.id}>
                <div className="deal-event-head">
                  <b>{kindLabels[event.kind] ?? event.kind}</b>
                  <span>
                    <DealTime value={event.at} /> · {event.actor.name ?? event.actor.id}
                  </span>
                </div>
                {notes.length > 0 && <p className="deal-event-text">{notes.join(' · ')}</p>}
                <details>
                  <summary>Состояние до и после</summary>
                  <h3>До</h3>
                  <HistoryState state={event.before} />
                  <h3>После</h3>
                  <HistoryState state={event.after} />
                </details>
              </li>
            )
          })}
        </ol>
      </div>
    </section>
  )
}
