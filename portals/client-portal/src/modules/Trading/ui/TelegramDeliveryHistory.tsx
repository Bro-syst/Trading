import { TelegramMigrationReview } from './TelegramMigrationReview'
import { z } from 'zod'
import { tgId } from '../api/telegramApi'
import { useContext, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { projectApiError } from '@/core/api/errors'
import { deliveryErrorMessage } from '../model/telegramDeliveryError'
import { I18nContext } from '@/core/i18n/i18nContext'
import {
  getOperation,
  getOperations,
  resolveOperation,
  type Operation,
  type OperationFilters,
  type ResolveBody,
} from '../api/telegramDeliveryApi'

const words = {
  ru: {
    title: 'История доставки Telegram',
    intro:
      'Пустой список или похожее содержание не доказывают отсутствие отправки. Принятие Telegram не означает прочтение.',
    status: 'Состояние',
    binding: 'ID привязки',
    internal: 'ID внутреннего чата',
    botFilter: 'ID бота',
    from: 'С начала (RFC 3339)',
    to: 'До (RFC 3339)',
    invalidFilter: 'Проверьте идентификаторы и даты фильтра.',
    all: 'Все',
    apply: 'Применить фильтр',
    refresh: 'Обновить',
    next: 'Следующая страница',
    previous: 'Предыдущая страница',
    empty: 'На этой странице операций нет.',
    loading: 'Загрузка…',
    open: 'Открыть',
    close: 'Закрыть детали',
    bot: 'Бот',
    recipient: 'Получатель',
    part: 'Часть',
    attempt: 'Попытка',
    observation: 'Позднее наблюдение',
    decision: 'Решение',
    pause: 'Причина паузы',
    risk: 'Риск дубля',
    conflict: 'Поздний конфликт',
    reason: 'Основание фактической проверки',
    action: 'Действие',
    sent: 'Подтвердить отправку',
    rejected: 'Подтвердить отказ',
    retry: 'Повторить доказанный отказ',
    cancelRecipient: 'Отменить оставшееся для получателя',
    cancelAll: 'Отменить оставшееся для операции',
    cancelHint: 'Начатые запросы и неизвестные результаты не отменяются.',
    lateSent: 'Разрешить конфликт: отправлено',
    lateRejected: 'Разрешить конфликт: отказ',
    ack: 'Подтвердить ознакомление с риском дубля',
    confirm: 'Зафиксировать выбранное решение после фактической проверки?',
    submit: 'Сохранить решение',
    unknown: 'Неизвестно',
    changed: 'Данные изменились. Факты обновлены; заново проверьте решение.',
    uncertain: 'Результат решения неизвестен. Сверьте факты и явно повторите исходный запрос тем же ключом.',
    retryDecision: 'Повторить исходное решение',
    checking: 'Сверить факты',
    details: 'Факты',
    mime: 'Тип файла',
    notSelected: 'Выберите действие',
    success: 'Решение сохранено.',
    migrationSuccess: 'Сверка миграции подтверждена; история обновляется.',
  },
  en: {
    title: 'Telegram delivery history',
    intro:
      'An empty list or similar content does not prove no send occurred. Telegram acceptance does not mean it was read.',
    status: 'Status',
    binding: 'Binding ID',
    internal: 'Internal chat ID',
    botFilter: 'Bot ID',
    from: 'From (RFC 3339)',
    to: 'To (RFC 3339)',
    invalidFilter: 'Check the filter identifiers and dates.',
    all: 'All',
    apply: 'Apply filter',
    refresh: 'Refresh',
    next: 'Next page',
    previous: 'Previous page',
    empty: 'No operations on this page.',
    loading: 'Loading…',
    open: 'Open',
    close: 'Close details',
    bot: 'Bot',
    recipient: 'Recipient',
    part: 'Part',
    attempt: 'Attempt',
    observation: 'Late observation',
    decision: 'Decision',
    pause: 'Pause reason',
    risk: 'Duplicate risk',
    conflict: 'Late conflict',
    reason: 'Basis of factual verification',
    action: 'Action',
    sent: 'Confirm sent',
    rejected: 'Confirm rejected',
    retry: 'Retry proven rejection',
    cancelRecipient: 'Cancel remaining for recipient',
    cancelAll: 'Cancel remaining for operation',
    cancelHint: 'Started requests and unknown results are not cancelled.',
    lateSent: 'Resolve conflict: sent',
    lateRejected: 'Resolve conflict: rejected',
    ack: 'Acknowledge duplicate risk',
    confirm: 'Record the chosen decision after factual verification?',
    submit: 'Save decision',
    unknown: 'Unknown',
    changed: 'Facts changed. They have been refreshed; review the decision again.',
    uncertain:
      'The decision outcome is unknown. Check the facts and explicitly retry the original request with the same key.',
    retryDecision: 'Retry original decision',
    checking: 'Check facts',
    details: 'Facts',
    mime: 'File type',
    notSelected: 'Choose an action',
    success: 'Decision saved.',
    migrationSuccess: 'Migration review confirmed; history is refreshing.',
  },
} as const
const labels = {
  ru: {
    pending: 'Ожидает',
    in_flight: 'Выполняется',
    completed: 'Завершено',
    partial: 'Частично',
    rejected: 'Отклонено',
    unknown: 'Неизвестно',
    cancelled: 'Отменено',
    accepted: 'Принято',
    none: 'Нет',
    unresolved: 'Не разрешён',
    acknowledged: 'Подтверждён',
    separate: 'Раздельно',
    caption: 'Подпись',
    text: 'Текст',
    file: 'Файл',
    file_caption: 'Файл с подписью',
    rate_limit: 'Ограничение частоты',
    ambiguous_delivery: 'Неоднозначная доставка',
    binding_changed: 'Привязка изменена',
    bot_changed: 'Бот изменён',
    file_unavailable: 'Файл недоступен',
    worker_recovery: 'Восстановление исполнителя',
    chat_migrated: 'Чат перенесён',
    manual_review: 'Ручная проверка',
    telegram_rejected: 'Отказ Telegram',
    rate_limited: 'Ограничение частоты',
    network_ambiguous: 'Неоднозначный сетевой результат',
    telegram_message_id_zero: 'Telegram вернул нулевой ID',
    worker_interrupted: 'Исполнитель прерван',
    late_result_conflict: 'Противоречивый поздний результат',
    confirm_sent: 'Подтверждена отправка',
    confirm_rejected: 'Подтверждён отказ',
    cancel_remaining: 'Отмена остатка',
    retry_rejected: 'Повтор отказа',
    resolve_late_conflict: 'Разрешение позднего конфликта',
    acknowledge_duplicate: 'Ознакомление с риском дубля',
  },
  en: {
    pending: 'Pending',
    in_flight: 'In flight',
    completed: 'Completed',
    partial: 'Partial',
    rejected: 'Rejected',
    unknown: 'Unknown',
    cancelled: 'Cancelled',
    accepted: 'Accepted',
    none: 'None',
    unresolved: 'Unresolved',
    acknowledged: 'Acknowledged',
    separate: 'Separate',
    caption: 'Caption',
    text: 'Text',
    file: 'File',
    file_caption: 'File with caption',
    rate_limit: 'Rate limit',
    ambiguous_delivery: 'Ambiguous delivery',
    binding_changed: 'Binding changed',
    bot_changed: 'Bot changed',
    file_unavailable: 'File unavailable',
    worker_recovery: 'Worker recovery',
    chat_migrated: 'Chat migrated',
    manual_review: 'Manual review',
    telegram_rejected: 'Telegram rejected',
    rate_limited: 'Rate limit',
    network_ambiguous: 'Ambiguous network result',
    telegram_message_id_zero: 'Telegram returned zero ID',
    worker_interrupted: 'Worker interrupted',
    late_result_conflict: 'Conflicting late result',
    confirm_sent: 'Confirmed sent',
    confirm_rejected: 'Confirmed rejected',
    cancel_remaining: 'Cancelled remaining',
    retry_rejected: 'Retried rejection',
    resolve_late_conflict: 'Resolved late conflict',
    acknowledge_duplicate: 'Acknowledged duplicate risk',
  },
} as const
type ActionChoice = { label: string; body: Omit<ResolveBody, 'reason' | 'expected_revision'>; revision: string }
function body(
  action: ResolveBody['action'],
  partId: string | null,
  bindingId: string | null = null,
  attemptId: string | null = null,
  observationIds: string[] = [],
  resolution: ResolveBody['resolution'] = null,
): ActionChoice['body'] {
  return {
    action,
    part_id: partId,
    binding_id: bindingId,
    attempt_id: attemptId,
    observation_ids: observationIds,
    resolution,
  }
}
export function TelegramDeliveryHistory({
  selectedId,
  onSelect,
  owner,
}: {
  selectedId: string | null
  onSelect: (id: string | null) => void
  owner: string
}) {
  const i18n = useContext(I18nContext)
  const locale = i18n?.locale ?? 'ru'
  const w = words[locale]
  const label = (key: string | null) =>
    key === null ? '—' : ((labels[locale] as Record<string, string>)[key] ?? w.unknown)
  const [expanded, setExpanded] = useState(false)
  const [filter, setFilter] = useState('')
  const [applied, setApplied] = useState<OperationFilters>({})
  const [fields, setFields] = useState({ binding_id: '', internal_chat_id: '', bot_id: '', from: '', to: '' })
  const [filterInvalid, setFilterInvalid] = useState(false)
  const [cursors, setCursors] = useState<(string | null)[]>([null])
  const [reason, setReason] = useState('')
  const [choice, setChoice] = useState<ActionChoice | null>(null)
  const [error, setError] = useState('')
  const [success, setSuccess] = useState(false)
  const [migrationDone, setMigrationDone] = useState(false)
  const [busy, setBusy] = useState(false)
  const [uncertain, setUncertain] = useState<{ body: ResolveBody; key: string } | null>(null)
  const lock = useRef(false)
  const list = useQuery({
    queryKey: ['telegram', 'operations', owner, applied, cursors[cursors.length - 1]],
    queryFn: ({ signal }) =>
      getOperations(
        {
          ...applied,
          ...(cursors[cursors.length - 1] ? { cursor: cursors[cursors.length - 1]! } : {}),
        },
        signal,
      ),
    retry: false,
    enabled: expanded || !!selectedId,
  })
  const detail = useQuery({
    queryKey: ['telegram', 'operation', owner, selectedId],
    queryFn: ({ signal }) => getOperation(selectedId!, signal),
    enabled: !!selectedId,
    retry: false,
  })
  const run = async (payload: ResolveBody, key: string, repeat: boolean) => {
    if (!selectedId || lock.current) return
    lock.current = true
    setBusy(true)
    setError('')
    setSuccess(false)
    try {
      await resolveOperation(selectedId, payload, key)
      setUncertain(null)
      setChoice(null)
      setReason('')
      setSuccess(true)
      await Promise.all([detail.refetch(), list.refetch()])
    } catch (cause) {
      const failure = projectApiError(cause)
      if (failure.status === 409 && failure.code === 'revision_conflict' && !repeat) {
        setUncertain(null)
        setChoice(null)
        await detail.refetch()
        setError(w.changed)
      } else if (!repeat && [401, 403, 409, 422].includes(failure.status ?? 0)) {
        setUncertain(null)
        setError(deliveryErrorMessage(failure, locale, i18n?.t))
      } else {
        setUncertain({ body: payload, key })
        setError(w.uncertain)
      }
    } finally {
      setBusy(false)
      lock.current = false
    }
  }
  const choose = (label: string, next: ActionChoice['body']) => {
    if (!detail.data) return
    setChoice({ label, body: next, revision: detail.data.revision })
    setSuccess(false)
    setError('')
  }
  const select = (id: string | null) => {
    if (uncertain) return
    setChoice(null)
    setReason('')
    setError('')
    setSuccess(false)
    onSelect(id)
  }
  return (
    <section aria-label={w.title}>
      <button type="button" onClick={() => setExpanded(!expanded)}>
        {w.title}
      </button>
      {(expanded || selectedId) && (
        <>
          <h2>{w.title}</h2>
          <p>{w.intro}</p>
          <label>
            {w.status}
            <select value={filter} onChange={(event) => setFilter(event.target.value)}>
              <option value="">{w.all}</option>
              {['pending', 'in_flight', 'completed', 'partial', 'rejected', 'unknown', 'cancelled'].map((s) => (
                <option key={s} value={s}>
                  {s}
                </option>
              ))}
            </select>
          </label>
          {(['binding_id', 'internal_chat_id', 'bot_id', 'from', 'to'] as const).map((name) => (
            <label key={name}>
              {name === 'binding_id'
                ? w.binding
                : name === 'internal_chat_id'
                  ? w.internal
                  : name === 'bot_id'
                    ? w.botFilter
                    : name === 'from'
                      ? w.from
                      : w.to}
              <input value={fields[name]} onChange={(event) => setFields({ ...fields, [name]: event.target.value })} />
            </label>
          ))}
          {filterInvalid && <p role="alert">{w.invalidFilter}</p>}
          <button
            type="button"
            onClick={() => {
              const internal = fields.internal_chat_id ? Number(fields.internal_chat_id) : undefined
              const valid =
                (!fields.binding_id || z.string().uuid().safeParse(fields.binding_id).success) &&
                (!fields.internal_chat_id ||
                  (/^[1-9][0-9]*$/.test(fields.internal_chat_id) && Number.isSafeInteger(internal))) &&
                (!fields.bot_id || tgId.safeParse(fields.bot_id).success) &&
                (!fields.from || z.string().datetime({ offset: true }).safeParse(fields.from).success) &&
                (!fields.to || z.string().datetime({ offset: true }).safeParse(fields.to).success)
              if (!valid) {
                setFilterInvalid(true)
                return
              }
              setFilterInvalid(false)
              setApplied({
                ...(filter ? { status: filter as Operation['status'] } : {}),
                ...(fields.binding_id ? { binding_id: fields.binding_id } : {}),
                ...(internal ? { internal_chat_id: internal } : {}),
                ...(fields.bot_id ? { bot_id: fields.bot_id } : {}),
                ...(fields.from ? { from: fields.from } : {}),
                ...(fields.to ? { to: fields.to } : {}),
              })
              setCursors([null])
            }}
          >
            {w.apply}
          </button>
          <button
            type="button"
            onClick={() => {
              void list.refetch()
              if (selectedId) void detail.refetch()
            }}
          >
            {w.refresh}
          </button>
          {list.isFetching && <p role="status">{w.loading}</p>}
          {list.isError && <p role="alert">{deliveryErrorMessage(list.error, locale, i18n?.t)}</p>}
          {list.data && !list.isError && !list.isFetching && !list.data.items.length && <p>{w.empty}</p>}
          <ul>
            {!list.isError &&
              !list.isFetching &&
              list.data?.items.map((item) => (
                <li key={item.operationId}>
                  {item.createdAt} · {label(item.status)} · {w.bot}: {item.botName} ({item.botId}) ·{' '}
                  {item.recipients
                    .map(
                      (recipient) =>
                        `${recipient.internalName} (${recipient.internalChatId}) — ${recipient.telegramTitle ?? w.unknown} (${recipient.telegramChatId})`,
                    )
                    .join('; ')}{' '}
                  <button type="button" disabled={!!uncertain} onClick={() => select(item.operationId)}>
                    {w.open}
                  </button>
                </li>
              ))}
          </ul>
          {cursors.length > 1 && (
            <button type="button" onClick={() => setCursors(cursors.slice(0, -1))}>
              {w.previous}
            </button>
          )}
          {!list.isError && !list.isFetching && list.data?.nextCursor && (
            <button type="button" onClick={() => setCursors([...cursors, list.data!.nextCursor])}>
              {w.next}
            </button>
          )}
          {selectedId && (
            <div>
              <button type="button" disabled={!!uncertain} onClick={() => select(null)}>
                {w.close}
              </button>
              {detail.isFetching && <p role="status">{w.loading}</p>}
              {detail.isError && (
                <p role="alert">
                  {deliveryErrorMessage(detail.error, locale, i18n?.t)}{' '}
                  <button type="button" onClick={() => void detail.refetch()}>
                    {w.refresh}
                  </button>
                </p>
              )}
              {detail.data && !detail.isError && !detail.isFetching && (
                <>
                  <p>
                    {detail.data.operationId} · {detail.data.createdAt} · {detail.data.updatedAt} ·{' '}
                    {label(detail.data.status)} · {w.bot}: {detail.data.botName} ({detail.data.botId}) ·{' '}
                    {label(detail.data.deliveryMode)}
                  </p>
                  {migrationDone && <p role="status">{w.migrationSuccess}</p>}
                  <p>{w.cancelHint}</p>
                  <button
                    type="button"
                    disabled={
                      busy ||
                      !!uncertain ||
                      !detail.data.recipients.some((r) =>
                        r.parts.some((p) => !p.cancelled && (p.status === 'pending' || p.status === 'rejected')),
                      )
                    }
                    onClick={() => choose(w.cancelAll, body('cancel_remaining', null))}
                  >
                    {w.cancelAll}
                  </button>
                  {detail.data.recipients.map((recipient) => (
                    <article key={recipient.bindingId}>
                      <h3>
                        {w.recipient}: {recipient.internalName} (ID {recipient.internalChatId}) —{' '}
                        {recipient.telegramTitle ?? w.unknown} ({recipient.telegramChatId})
                      </h3>
                      <p>
                        {label(recipient.state)} · {w.bot}: {recipient.botId} · {w.pause}:{' '}
                        {label(recipient.pauseReason)}
                      </p>
                      <button
                        type="button"
                        disabled={
                          busy ||
                          !!uncertain ||
                          !recipient.parts.some(
                            (p) => !p.cancelled && (p.status === 'pending' || p.status === 'rejected'),
                          )
                        }
                        onClick={() => choose(w.cancelRecipient, body('cancel_remaining', null, recipient.bindingId))}
                      >
                        {w.cancelRecipient}
                      </button>
                      <TelegramMigrationReview
                        owner={owner}
                        chatId={recipient.telegramChatId}
                        onOpenOperation={(id) => select(id)}
                        onConfirmed={() => {
                          setMigrationDone(true)
                          void detail.refetch()
                          void list.refetch()
                        }}
                      />
                      {recipient.parts.map((part) => (
                        <section key={part.partId}>
                          <h4>
                            {w.part} {part.order}: {label(part.kind)} · {label(part.status)}
                          </h4>
                          {part.text !== null && <p style={{ whiteSpace: 'pre-wrap' }}>{part.text}</p>}
                          {part.file && (
                            <p>
                              {part.file.name} · {w.mime}: {part.file.mimeType ?? w.unknown} · {part.file.sizeBytes} ·{' '}
                              {part.file.sha256}
                            </p>
                          )}
                          <p>
                            {w.pause}: {label(part.pauseReason)} · {w.risk}: {label(part.duplicateRisk)} · {w.conflict}:{' '}
                            {String(part.lateConflict)}
                          </p>
                          {part.attempts.map((attempt) => (
                            <div key={attempt.attemptId}>
                              <p>
                                {w.attempt}: {attempt.attemptId} · {label(attempt.state)} · {attempt.startedAt ?? '—'} ·{' '}
                                {attempt.completedAt ?? '—'} ·{' '}
                                {attempt.telegramMessageId ?? (attempt.telegramMessageIdZero ? '0' : '—')} ·{' '}
                                {attempt.retryAfterSeconds ?? '—'} · {attempt.nextAttemptAt ?? '—'} ·{' '}
                                {attempt.cancelled ? label('cancelled') : ''} · {label(attempt.reasonCode)}
                              </p>
                              {attempt.state === 'unknown' &&
                                !attempt.cancelled &&
                                !attempt.lateConflict &&
                                !part.decisions.some(
                                  (decision) =>
                                    decision.attemptId === attempt.attemptId &&
                                    ['confirm_sent', 'confirm_rejected', 'resolve_late_conflict'].includes(
                                      decision.action,
                                    ),
                                ) && (
                                  <>
                                    <button
                                      type="button"
                                      disabled={busy || !!uncertain}
                                      onClick={() =>
                                        choose(w.sent, body('confirm_sent', part.partId, null, attempt.attemptId))
                                      }
                                    >
                                      {w.sent}
                                    </button>
                                    <button
                                      type="button"
                                      disabled={busy || !!uncertain}
                                      onClick={() =>
                                        choose(
                                          w.rejected,
                                          body('confirm_rejected', part.partId, null, attempt.attemptId),
                                        )
                                      }
                                    >
                                      {w.rejected}
                                    </button>
                                  </>
                                )}
                              {attempt.lateConflict && (
                                <>
                                  <p>
                                    {w.conflict}: {attempt.attemptId} · {attempt.conflictObservationIds.join(', ')}
                                  </p>
                                  {(['confirm_sent', 'confirm_rejected'] as const).map((resolution) => (
                                    <button
                                      key={resolution}
                                      type="button"
                                      disabled={busy || !!uncertain}
                                      onClick={() =>
                                        choose(
                                          resolution === 'confirm_sent' ? w.lateSent : w.lateRejected,
                                          body(
                                            'resolve_late_conflict',
                                            part.partId,
                                            null,
                                            attempt.attemptId,
                                            attempt.conflictObservationIds,
                                            resolution,
                                          ),
                                        )
                                      }
                                    >
                                      {resolution === 'confirm_sent' ? w.lateSent : w.lateRejected}
                                    </button>
                                  ))}
                                </>
                              )}
                            </div>
                          ))}
                          {part.lateObservations.map((observation) => (
                            <p key={observation.observationId}>
                              {w.observation}: {observation.observationId} · {observation.attemptId} · {observation.at}{' '}
                              · {label(observation.result)} · {observation.telegramMessageId ?? '—'} ·{' '}
                              {label(observation.reasonCode)}
                            </p>
                          ))}
                          {part.decisions.map((decision) => (
                            <p key={decision.decisionId}>
                              {w.decision}: {label(decision.action)} · {label(decision.resolution)} ·{' '}
                              {decision.attemptId ?? '—'} · {decision.observationIds.join(', ')} · {decision.reason} ·{' '}
                              {decision.actorId} · {decision.at}
                            </p>
                          ))}
                          {part.status === 'rejected' &&
                            !part.cancelled &&
                            !part.lateConflict &&
                            part.duplicateRisk !== 'unresolved' && (
                              <button
                                type="button"
                                disabled={busy || !!uncertain}
                                onClick={() => choose(w.retry, body('retry_rejected', part.partId))}
                              >
                                {w.retry}
                              </button>
                            )}
                          {part.duplicateRisk === 'unresolved' &&
                            !part.lateConflict &&
                            part.attempts.every(
                              (a) =>
                                a.cancelled ||
                                (a.state !== 'in_flight' &&
                                  a.state !== 'pending' &&
                                  (a.state !== 'unknown' ||
                                    part.decisions.some(
                                      (d) =>
                                        d.attemptId === a.attemptId &&
                                        (d.action === 'confirm_sent' ||
                                          d.action === 'confirm_rejected' ||
                                          d.action === 'resolve_late_conflict'),
                                    ))),
                            ) && (
                              <button
                                type="button"
                                disabled={busy || !!uncertain}
                                onClick={() => choose(w.ack, body('acknowledge_duplicate', part.partId))}
                              >
                                {w.ack}
                              </button>
                            )}
                        </section>
                      ))}
                    </article>
                  ))}
                </>
              )}
              {error && <p role="alert">{error}</p>}
              {success && <p role="status">{w.success}</p>}
              {uncertain && (
                <div>
                  <p>{w.uncertain}</p>
                  <button type="button" disabled={busy} onClick={() => void detail.refetch()}>
                    {w.checking}
                  </button>
                  <button type="button" disabled={busy} onClick={() => void run(uncertain.body, uncertain.key, true)}>
                    {w.retryDecision}
                  </button>
                </div>
              )}
              {choice && !uncertain && detail.data && !detail.isError && !detail.isFetching && (
                <div>
                  <h3>
                    {w.action}: {choice.label}
                  </h3>
                  {choice.revision !== detail.data.revision && <p role="alert">{w.changed}</p>}
                  <label>
                    {w.reason}
                    <textarea value={reason} onChange={(event) => setReason(event.target.value)} maxLength={500} />
                  </label>
                  <button
                    type="button"
                    disabled={busy || !reason.trim() || reason.length > 500 || choice.revision !== detail.data.revision}
                    onClick={() => {
                      if (window.confirm(w.confirm))
                        void run(
                          { ...choice.body, reason, expected_revision: choice.revision },
                          crypto.randomUUID(),
                          false,
                        )
                    }}
                  >
                    {w.submit}
                  </button>
                </div>
              )}
            </div>
          )}
        </>
      )}
    </section>
  )
}
