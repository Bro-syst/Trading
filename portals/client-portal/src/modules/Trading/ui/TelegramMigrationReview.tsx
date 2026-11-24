import { useContext, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { projectApiError } from '@/core/api/errors'
import { I18nContext } from '@/core/i18n/i18nContext'
import { confirmMigrationReview, getMigrationReview } from '../api/telegramMigrationApi'
import { getMigrationPending, setMigrationPending, type PendingMigration } from '../model/telegramMigrationPending'
import { deliveryErrorMessage } from '../model/telegramDeliveryError'
const words = {
  ru: {
    open: 'Сверить миграцию чата',
    close: 'Закрыть сверку миграции',
    title: 'Сверка миграции чата',
    intro:
      'Проверьте связанные адреса и результаты всех попыток. Подтверждение снимает ограничение только после серверной проверки; историю попыток оно не изменяет.',
    loading: 'Загружаем факты миграции…',
    refresh: 'Обновить факты миграции',
    addresses: 'Связанные адреса Telegram',
    conflict: 'Сверка требуется',
    clear: 'Активного конфликта миграции нет',
    attempts: 'Связанные попытки',
    history: 'История сверок',
    empty: 'Записанных попыток нет.',
    operation: 'Открыть операцию',
    part: 'Часть',
    attempt: 'Попытка',
    state: 'Состояние',
    late: 'Поздний конфликт',
    risk: 'Риск дубля',
    cancelled: 'Отменена до допуска',
    reason: 'Основание фактической сверки',
    action: 'Подтвердить сверку миграции',
    confirm: 'Подтвердить сверку всех показанных адресов и попыток?',
    done: 'Сверка подтверждена сервером. Существующая история сохранена.',
    blocked:
      'Есть неизвестная или выполняющаяся попытка, поздний конфликт либо неразрешённый риск дубля. Сначала проверьте связанные операции.',
    reviewAgain: 'Я проверил обновлённые факты',
    changed: 'Факты изменились. Обновите и повторно проверьте их перед новым решением.',
    uncertain:
      'Результат подтверждения неизвестен. Сверьте факты и при необходимости явно повторите исходный запрос с тем же ключом.',
    retry: 'Повторить исходное подтверждение',
    retryCheck: 'Сначала обновите факты; это не повторяет подтверждение.',
    yes: 'Да',
    no: 'Нет',
    pending: 'Ожидает',
    in_flight: 'Выполняется',
    accepted: 'Принята',
    rejected: 'Отклонена',
    unknown: 'Неизвестно',
    none: 'Нет',
    unresolved: 'Не разрешён',
    acknowledged: 'Подтверждён',
  },
  en: {
    open: 'Review chat migration',
    close: 'Close migration review',
    title: 'Chat migration review',
    intro:
      'Review the linked addresses and results of every attempt. Confirmation removes the restriction only after server validation; attempt history is retained.',
    loading: 'Loading migration facts…',
    refresh: 'Refresh migration facts',
    addresses: 'Linked Telegram addresses',
    conflict: 'Review required',
    clear: 'No active migration conflict',
    attempts: 'Linked attempts',
    history: 'Review history',
    empty: 'No attempts recorded.',
    operation: 'Open operation',
    part: 'Part',
    attempt: 'Attempt',
    state: 'State',
    late: 'Late conflict',
    risk: 'Duplicate risk',
    cancelled: 'Cancelled before admission',
    reason: 'Basis of factual review',
    action: 'Confirm migration review',
    confirm: 'Confirm review of all displayed addresses and attempts?',
    done: 'The server confirmed the review. Existing history is retained.',
    blocked:
      'An attempt is unknown or in flight, has a late conflict, or an unresolved duplicate risk. Review the linked operations first.',
    reviewAgain: 'I reviewed the updated facts',
    changed: 'Facts changed. Refresh and review them again before a new decision.',
    uncertain:
      'The confirmation outcome is unknown. Check the facts and explicitly retry the original request with the same key if needed.',
    retry: 'Retry original confirmation',
    retryCheck: 'Refresh the facts first; this does not repeat the confirmation.',
    yes: 'Yes',
    no: 'No',
    pending: 'Pending',
    in_flight: 'In flight',
    accepted: 'Accepted',
    rejected: 'Rejected',
    unknown: 'Unknown',
    none: 'None',
    unresolved: 'Unresolved',
    acknowledged: 'Acknowledged',
  },
} as const
export function TelegramMigrationReview({
  owner,
  chatId,
  onOpenOperation,
  onConfirmed,
}: {
  owner: string
  chatId: string
  onOpenOperation: (id: string) => void
  onConfirmed?: () => void
}) {
  const i18n = useContext(I18nContext)
  const locale = i18n?.locale ?? 'ru'
  const w = words[locale]
  const [open, setOpen] = useState(false)
  const [restored] = useState(() => getMigrationPending(owner, chatId))
  const [reason, setReason] = useState(restored?.body.reason ?? '')
  const [reasonRevision, setReasonRevision] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [done, setDone] = useState(false)
  const [pending, setPendingState] = useState<PendingMigration | null>(restored)
  const setPending = (value: PendingMigration | null) => {
    setMigrationPending(owner, chatId, value)
    setPendingState(value)
  }
  const [checked, setChecked] = useState(false)
  const lock = useRef(false)
  const key = ['telegram', 'migration-review', owner, chatId] as const
  const query = useQuery({
    queryKey: key,
    queryFn: ({ signal }) => getMigrationReview(chatId, signal),
    enabled: open,
    retry: false,
  })
  const review = !query.isError && !query.isFetching ? query.data : undefined
  const blocked = !!review?.attempts.some(
    (attempt) =>
      attempt.lateConflict ||
      attempt.duplicateRisk === 'unresolved' ||
      (!attempt.cancelled && (attempt.state === 'unknown' || attempt.state === 'in_flight')),
  )
  const refresh = async () => {
    const result = await query.refetch()
    setChecked(!result.isError)
    if (!result.isError && !pending) setError('')
  }
  const run = async (intent: { key: string; body: { expected_revision: string; reason: string } }, repeat: boolean) => {
    if (lock.current) return
    lock.current = true
    setPending(intent)
    setBusy(true)
    setError('')
    setDone(false)
    setChecked(false)
    try {
      await confirmMigrationReview(chatId, intent.body, intent.key)
      setPending(null)
      setReason('')
      setReasonRevision(null)
      await query.refetch()
      setDone(true)
      onConfirmed?.()
    } catch (cause) {
      const failure = projectApiError(cause)
      if (!repeat && failure.status === 409 && failure.code === 'revision_conflict') {
        setPending(null)
        setReasonRevision(null)
        await query.refetch()
        setError(w.changed)
      } else if (!repeat && [401, 403, 409, 422].includes(failure.status ?? 0)) {
        setPending(null)
        setError(deliveryErrorMessage(failure, locale, i18n?.t))
      } else {
        setPending(intent)
        setError(w.uncertain)
      }
    } finally {
      setBusy(false)
      lock.current = false
    }
  }
  const submit = () => {
    if (
      !review ||
      !review.conflict ||
      blocked ||
      pending ||
      busy ||
      !reason.trim() ||
      reason.length > 500 ||
      reasonRevision !== review.revision
    )
      return
    if (!window.confirm(w.confirm)) return
    void run({ key: crypto.randomUUID(), body: { expected_revision: review.revision, reason } }, false)
  }
  return (
    <section aria-label={w.title}>
      <button type="button" disabled={open && !!pending} onClick={() => setOpen(!open)}>
        {open ? w.close : w.open}
      </button>
      {open && (
        <div>
          <h4>{w.title}</h4>
          <p>{w.intro}</p>
          <button type="button" disabled={busy} onClick={() => void refresh()}>
            {w.refresh}
          </button>
          {query.isFetching && <p role="status">{w.loading}</p>}
          {query.isError && <p role="alert">{deliveryErrorMessage(query.error, locale, i18n?.t)}</p>}
          {review && (
            <>
              <p>{review.conflict ? w.conflict : w.clear}</p>
              <p>
                {w.addresses}: {review.chatIds.join(', ')}
              </p>
              <h5>{w.attempts}</h5>
              {review.attempts.length === 0 && <p>{w.empty}</p>}
              <ul>
                {review.attempts.map((attempt) => (
                  <li key={attempt.attemptId}>
                    {attempt.operationId} · {w.part}: {attempt.partId} · {w.attempt}: {attempt.attemptId} · {w.state}:{' '}
                    {w[attempt.state]} · {w.cancelled}: {attempt.cancelled ? w.yes : w.no} · {w.late}:{' '}
                    {attempt.lateConflict ? w.yes : w.no} · {w.risk}: {w[attempt.duplicateRisk]}{' '}
                    <button
                      type="button"
                      disabled={!!pending || busy}
                      onClick={() => onOpenOperation(attempt.operationId)}
                    >
                      {w.operation}
                    </button>
                  </li>
                ))}
              </ul>
              <h5>{w.history}</h5>
              <ol>
                {review.decisions.map((decision) => (
                  <li key={decision.id}>
                    {decision.id} · {decision.at} · {decision.actorId} · {decision.reason}
                  </li>
                ))}
              </ol>
              {blocked && <p role="status">{w.blocked}</p>}
            </>
          )}
          {error && <p role="alert">{error}</p>}
          {done && <p role="status">{w.done}</p>}
          {pending && (
            <div>
              <p>{w.uncertain}</p>
              {!checked && <p>{w.retryCheck}</p>}
              <button type="button" disabled={busy || !checked} onClick={() => void run(pending, true)}>
                {w.retry}
              </button>
            </div>
          )}
          {review && reason && reasonRevision !== review.revision && (
            <button type="button" onClick={() => setReasonRevision(review.revision)}>
              {w.reviewAgain}
            </button>
          )}
          <label>
            {w.reason}
            <textarea
              value={reason}
              maxLength={500}
              disabled={busy || !!pending}
              onChange={(event) => {
                setReason(event.target.value)
                setReasonRevision(review?.revision ?? null)
              }}
            />
          </label>
          <button
            type="button"
            disabled={
              !review ||
              !review.conflict ||
              blocked ||
              !!pending ||
              busy ||
              !reason.trim() ||
              reason.length > 500 ||
              reasonRevision !== review.revision
            }
            onClick={submit}
          >
            {w.action}
          </button>
        </div>
      )}
    </section>
  )
}
