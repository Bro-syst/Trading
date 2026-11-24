import { useCallback, useContext, useEffect, useRef, useState } from 'react'
import { projectApiError } from '@/core/api/errors'
import { deliveryErrorMessage } from '../model/telegramDeliveryError'
import { I18nContext } from '@/core/i18n/i18nContext'
import { getOperationByKey, sendMessage } from '../api/telegramDeliveryApi'
import type { Preview } from '../api/telegramComposeApi'
import { clearSentDraftFileIntents } from '../model/telegramComposeState'
import { clearSendIntent, readSendIntents, saveSendIntent, type SendIntent } from '../model/telegramSendIntent'

const words = {
  ru: {
    title: 'Подтверждение отправки',
    guard: 'Карантин доставки',
    unknown: 'Неизвестно',
    clear: 'Ограничений не обнаружено',
    restricted: 'Есть ограничения',
    intro:
      'Состояние не разрешает отправку: сервер проверит допуск повторно. Общий адресный барьер может задержать нового бота из-за старых unknown и поздних конфликтов; проверьте историю и разрешите их либо отмените допустимый остаток. Независимые адреса проверяются отдельно.',
    storage: 'Хранилище намерений недоступно или повреждено. Подтверждение заблокировано.',
    checking: 'Сверяем исход отправки…',
    unresolved:
      'Результат запроса неизвестен. Отсутствие операции при поиске не доказывает, что запрос не выполняется.',
    check: 'Сверить по ключу',
    retry: 'Явно повторить исходный запрос',
    send: 'Подтвердить отправку',
    confirm: 'Подтвердить отправку показанного предпросмотра?',
    excluded: 'Исключите непригодных получателей и сформируйте новый предпросмотр.',
    empty: 'Нет пригодных получателей для подтверждения.',
    accepted: 'Операция принята сервером. Результаты доступны в истории; это не означает прочтения.',
    open: 'Открыть операцию',
    failed: 'Запрос не подтверждён. Состав сохранён.',
    checkFirst: 'Сначала выполните сверку по исходному ключу.',
    reason: {
      restore_review: 'Проверка восстановления',
      owner_unconfirmed: 'Владелец не подтверждён',
      history_incomplete: 'История неполна',
      webhook_unconfirmed: 'Webhook не подтверждён',
      other_guard: 'Другое ограничение',
    },
    scope: { instance: 'Весь экземпляр', affected: 'Затронутая область', unknown: 'Область неизвестна' },
  },
  en: {
    title: 'Confirm sending',
    guard: 'Delivery quarantine',
    unknown: 'Unknown',
    clear: 'No restrictions observed',
    restricted: 'Restrictions present',
    intro:
      'This status is not permission to send; the server checks again. The shared address barrier can delay a new bot for old unknown attempts or late conflicts; review history and resolve them or cancel eligible remaining work. Independent addresses are checked separately.',
    storage: 'Intent storage is unavailable or damaged. Confirmation is blocked.',
    checking: 'Checking the send outcome…',
    unresolved: 'The request outcome is unknown. A missing operation does not prove the request is not running.',
    check: 'Check by key',
    retry: 'Explicitly retry the original request',
    send: 'Confirm sending',
    confirm: 'Send the displayed preview?',
    excluded: 'Remove excluded recipients and create a new preview.',
    empty: 'There are no eligible recipients to confirm.',
    accepted: 'The server accepted the operation. Results are in history; acceptance does not mean it was read.',
    open: 'Open operation',
    failed: 'The request was not confirmed. The composition is retained.',
    checkFirst: 'Check the original key first.',
    reason: {
      restore_review: 'Restore review',
      owner_unconfirmed: 'Owner unconfirmed',
      history_incomplete: 'History incomplete',
      webhook_unconfirmed: 'Webhook unconfirmed',
      other_guard: 'Other restriction',
    },
    scope: { instance: 'Entire instance', affected: 'Affected area', unknown: 'Unknown scope' },
  },
} as const
export type DeliveryGuard = {
  state: string
  restrictions: { reason: string; scope: string }[]
  checkedAt: string | null
}
export function TelegramSendConfirmation({
  owner,
  draftId,
  preview,
  guard,
  guardCurrent,
  onOpen,
  onAccepted,
}: {
  owner: string
  draftId: string
  preview: Preview | null
  guard: DeliveryGuard | null
  guardCurrent: boolean
  onOpen: (id: string) => void
  onAccepted: (previewId: string, draftId: string) => void
}) {
  const i18n = useContext(I18nContext)
  const w = words[i18n?.locale ?? 'ru']
  const [intents, setIntents] = useState<SendIntent[]>([])
  const [storageError, setStorageError] = useState(false)
  const [busy, setBusy] = useState(false)
  const [checked, setChecked] = useState(false)
  const [error, setError] = useState('')
  const [operationId, setOperationId] = useState<string | null>(null)
  const lock = useRef(false)
  const onAcceptedRef = useRef(onAccepted)
  onAcceptedRef.current = onAccepted
  const translateRef = useRef(i18n?.t)
  const localeRef = useRef(i18n?.locale ?? 'ru')
  localeRef.current = i18n?.locale ?? 'ru'
  translateRef.current = i18n?.t
  const refresh = useCallback(() => {
    try {
      const items = readSendIntents(owner)
      setIntents(items)
      setStorageError(false)
      return items
    } catch {
      setStorageError(true)
      return []
    }
  }, [owner])
  const check = useCallback(
    async (intent: SendIntent) => {
      if (lock.current) return
      lock.current = true
      setBusy(true)
      setError('')
      try {
        const operation = await getOperationByKey(intent.key)
        try {
          clearSentDraftFileIntents(owner, intent.draft_id)
          clearSendIntent(owner, intent.draft_id, intent.key)
        } catch (error) {
          setStorageError(true)
          throw error
        }
        onAcceptedRef.current(intent.preview_id, intent.draft_id)
        setOperationId(operation.operationId)
        refresh()
        setChecked(false)
      } catch (cause) {
        const failure = projectApiError(cause)
        setChecked(failure.status === 404)
        if (failure.status !== 404) setError(deliveryErrorMessage(failure, localeRef.current, translateRef.current))
      } finally {
        setBusy(false)
        lock.current = false
      }
    },
    [owner, refresh],
  )
  useEffect(() => {
    const items = refresh()
    if (items.length) void check(items[0])
  }, [check, refresh]) // initial recovery is read-only
  const execute = async (intent: SendIntent, retry: boolean) => {
    if (lock.current) return
    lock.current = true
    setBusy(true)
    setError('')
    setChecked(false)
    try {
      const result = await sendMessage(
        { preview_id: intent.preview_id, expected_revision: intent.expected_revision },
        intent.key,
      )
      try {
        clearSentDraftFileIntents(owner, intent.draft_id)
        clearSendIntent(owner, intent.draft_id, intent.key)
      } catch (error) {
        setStorageError(true)
        throw error
      }
      onAccepted(intent.preview_id, intent.draft_id)
      setOperationId(result.operationId)
      refresh()
    } catch (cause) {
      const failure = projectApiError(cause)
      if (!retry && [401, 403, 409, 422].includes(failure.status ?? 0)) {
        if (failure.status === 409 && failure.code === 'snapshot_stale') onAccepted(intent.preview_id, intent.draft_id)
        try {
          clearSendIntent(owner, intent.draft_id, intent.key)
          refresh()
        } catch {
          setStorageError(true)
        }
      }
      setError(deliveryErrorMessage(failure, i18n?.locale ?? 'ru', i18n?.t))
    } finally {
      setBusy(false)
      lock.current = false
    }
  }
  const start = () => {
    if (
      !preview ||
      lock.current ||
      intents.length ||
      storageError ||
      !guardCurrent ||
      preview.excluded.length ||
      !preview.recipients.length
    )
      return
    if (!window.confirm(w.confirm)) return
    const intent: SendIntent = {
      owner,
      draft_id: draftId,
      key: crypto.randomUUID(),
      preview_id: preview.previewId,
      expected_revision: preview.revision,
      created_at: new Date().toISOString(),
    }
    try {
      saveSendIntent(intent)
      setIntents(readSendIntents(owner))
      setOperationId(null)
    } catch {
      setStorageError(true)
      return
    }
    void execute(intent, false)
  }
  const pending = intents[0]
  return (
    <section aria-label={w.title}>
      <h3>{w.title}</h3>
      <p>
        {w.guard}:{' '}
        {!guardCurrent || !guard
          ? w.unknown
          : guard.state === 'clear'
            ? w.clear
            : guard.state === 'restricted'
              ? w.restricted
              : w.unknown}
      </p>
      {guardCurrent &&
        guard?.restrictions.map((item, index) => (
          <p key={`${item.reason}:${item.scope}:${index}`}>
            {w.reason[item.reason as keyof typeof w.reason] ?? w.unknown} —{' '}
            {w.scope[item.scope as keyof typeof w.scope] ?? w.unknown}
          </p>
        ))}
      <p>{w.intro}</p>
      {storageError && <p role="alert">{w.storage}</p>}
      {error && (
        <p role="alert">
          {w.failed} {error}
        </p>
      )}
      {busy && <p role="status">{w.checking}</p>}
      {pending && (
        <div>
          <p>{w.unresolved}</p>
          <button type="button" disabled={busy} onClick={() => void check(pending)}>
            {w.check}
          </button>
          <button type="button" disabled={busy || !checked || storageError} onClick={() => void execute(pending, true)}>
            {w.retry}
          </button>
          {!checked && <p>{w.checkFirst}</p>}
        </div>
      )}
      {operationId && (
        <p>
          {w.accepted}{' '}
          <button type="button" onClick={() => onOpen(operationId!)}>
            {w.open}
          </button>
        </p>
      )}
      {preview && preview.excluded.length > 0 && <p>{w.excluded}</p>}
      {preview && preview.recipients.length === 0 && <p>{w.empty}</p>}
      <button
        type="button"
        disabled={
          !preview ||
          !!pending ||
          busy ||
          storageError ||
          !guardCurrent ||
          preview.excluded.length > 0 ||
          preview.recipients.length === 0
        }
        onClick={start}
      >
        {w.send}
      </button>
    </section>
  )
}
