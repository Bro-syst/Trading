import { useContext, useEffect, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { projectApiError, safeErrorMessage } from '@/core/api/errors'
import { I18nContext } from '@/core/i18n/i18nContext'
import { getRoute, putRoute } from '../api/telegramRoutesApi'
import { getTelegramCandidates, type Candidate } from '../api/telegramCandidatesApi'
import { readRouteDraft, writeRouteDraft, type RouteDraft } from '../model/telegramRouteState'
import type { ChatDirectoryEntry } from '../api/tradingTransferApi'

const words = {
  ru: {
    title: 'Обычные получатели источника',
    description:
      'Это изменяемый предвыбор, а не право отправки или отправка. Сохранение изменит будущий выбор получателей источника; существующие операции не изменятся. Источнику не нужна Telegram-привязка или предложения.',
    loading: 'Загрузка маршрута…',
    empty: 'Сохранённый список пуст.',
    listEmpty: 'Нет доступных получателей в справочнике.',
    saved: 'Сохранённый выбор',
    revision: 'Ревизия маршрута',
    current: 'Выбранный набор',
    refresh: 'Перечитать маршрут',
    save: 'Сохранить выбор',
    retry: 'Повторить исходный запрос',
    conflict: 'Маршрут изменился. Текущая ревизия перечитана; сравните и явно сохраните свой выбор заново.',
    uncertain: 'Результат неизвестен. Перечитайте состояние и явно повторите тот же запрос.',
    unavailable: 'Данные недоступны: выбор сохранён, запись заблокирована до успешного чтения.',
    changed: 'Маршрут сохранён.',
    notFound: 'Чат отсутствует в справочнике',
    hidden: 'Скрыт; при необходимости измените видимость в управлении чатами',
    notRecipient: 'Роль получателя снята; проверьте роли чата',
    unbound: 'Нет подтверждённой привязки; проверьте событие и привязку',
    bindingUnavailable: 'Привязка недоступна или конфликтует; проверьте привязку',
    bindingUnknown: 'Состояние привязки неизвестно; перечитайте диагностику',
    bound: 'Привязка найдена; право отправки проверяется отдельно',
    limit: 'Можно выбрать не более 1000 получателей.',
    storage: 'Не удалось сохранить черновик в этой вкладке; запись заблокирована.',
    source: 'Источник',
    compose: 'Подготовить сообщение с этим маршрутом',
  },
  en: {
    title: 'Usual recipients of the source',
    description:
      'This is an editable preselection, not permission to send or a sent message. Saving changes future recipient selection for this source, not existing operations. The source needs neither a Telegram binding nor offers.',
    loading: 'Loading route…',
    empty: 'The saved list is empty.',
    listEmpty: 'No recipients are available in the directory.',
    saved: 'Saved selection',
    revision: 'Route revision',
    current: 'Selected set',
    refresh: 'Refresh route',
    save: 'Save selection',
    retry: 'Retry original request',
    conflict:
      'The route changed. The current revision was read again; compare and explicitly save your selection again.',
    uncertain: 'The result is unknown. Refresh the state and explicitly retry the same request.',
    unavailable: 'Data is unavailable: your selection is retained; saving is blocked until reading succeeds.',
    changed: 'Route saved.',
    notFound: 'Chat is missing from the directory',
    hidden: 'Hidden; change visibility in chat management if needed',
    notRecipient: 'Recipient role was removed; review chat roles',
    unbound: 'No confirmed binding; check the event and binding',
    bindingUnavailable: 'Binding is unavailable or in conflict; review the binding',
    bindingUnknown: 'Binding state is unknown; refresh diagnostics',
    bound: 'Binding found; permission to send is checked separately',
    limit: 'Select at most 1000 recipients.',
    storage: 'The draft could not be saved in this tab; saving is blocked.',
    source: 'Source',
    compose: 'Compose with this route',
  },
} as const
async function readBindings(signal: AbortSignal): Promise<Candidate[]> {
  const result: Candidate[] = []
  const seen = new Set<string>()
  let cursor: string | null = null
  do {
    const page = await getTelegramCandidates(cursor, signal)
    result.push(...page.items)
    cursor = page.nextCursor
    if (cursor !== null && (seen.has(cursor) || seen.size >= 1000)) throw { kind: 'unknown' }
    if (cursor !== null) seen.add(cursor)
  } while (cursor !== null)
  return result
}
export function TelegramRouteEditor({
  owner,
  sourceId,
  sourceName,
  directory,
  directoryReady,
  includeHidden,
  onCompose,
}: {
  owner: string | null
  sourceId: number
  sourceName: string
  directory: ChatDirectoryEntry[]
  directoryReady: boolean
  includeHidden: boolean
  onCompose?: (sourceId: number, recipientIds: number[]) => void
}) {
  const i18n = useContext(I18nContext)
  const w = words[i18n?.locale ?? 'ru']
  const [stored] = useState(() => (owner ? readRouteDraft(owner, sourceId) : 'damaged'))
  const [storageBlocked, setStorageBlocked] = useState(stored === 'damaged')
  const initial = stored && stored !== 'damaged' ? stored : null
  const [selected, setSelected] = useState<number[]>(initial?.recipientIds ?? [])
  const [pending, setPending] = useState<RouteDraft['pending']>(initial?.pending ?? null)
  const [reconciled, setReconciled] = useState(!initial?.pending)
  const [message, setMessage] = useState('')
  const [busy, setBusy] = useState(false)
  const lock = useRef(false)
  const [draftReady, setDraftReady] = useState(initial !== null)
  const route = useQuery({
    queryKey: ['telegram', 'route', sourceId],
    queryFn: ({ signal }) => getRoute(sourceId, signal),
    retry: false,
  })
  const bindings = useQuery({
    queryKey: ['telegram', 'route-bindings'],
    queryFn: ({ signal }) => readBindings(signal),
    retry: false,
  })
  useEffect(() => {
    if (!draftReady && !storageBlocked && route.data && !route.isError && !route.isFetching) {
      setSelected(route.data.recipientIds)
      setDraftReady(true)
    }
  }, [draftReady, storageBlocked, route.data, route.isError, route.isFetching])
  useEffect(() => {
    if (!owner || storageBlocked || !draftReady) return
    try {
      writeRouteDraft(owner, sourceId, { recipientIds: selected, pending })
    } catch {
      setStorageBlocked(true)
    }
  }, [owner, sourceId, selected, pending, storageBlocked, draftReady])
  const ready = !!route.data && !route.isError && !route.isFetching && directoryReady && !busy && !storageBlocked
  const refresh = async () => {
    if (lock.current) return
    lock.current = true
    setBusy(true)
    setMessage('')
    const [result] = await Promise.all([route.refetch(), bindings.refetch()])
    if (result.isError) setMessage(w.unavailable)
    else setReconciled(true)
    lock.current = false
    setBusy(false)
  }
  const write = async (intent: NonNullable<RouteDraft['pending']>) => {
    if (!owner || storageBlocked || lock.current) return
    try {
      writeRouteDraft(owner, sourceId, { recipientIds: selected, pending: intent })
    } catch {
      setStorageBlocked(true)
      setMessage(w.storage)
      return
    }
    lock.current = true
    setBusy(true)
    setPending(intent)
    setMessage('')
    try {
      await putRoute(sourceId, intent.recipientIds, intent.expectedRevision, intent.key)
      writeRouteDraft(owner, sourceId, { recipientIds: selected, pending: null })
      setPending(null)
      const result = await route.refetch()
      setMessage(result.isError ? w.unavailable : w.changed)
    } catch (cause) {
      const e = projectApiError(cause)
      if (pending && (e.kind === 'unauthorized' || e.kind === 'forbidden' || e.kind === 'validation')) {
        // A refusal before idempotency lookup says nothing about the original attempt.
        setReconciled(false)
        setMessage(w.uncertain)
      } else if (
        e.code === 'revision_conflict' ||
        e.kind === 'unauthorized' ||
        e.kind === 'forbidden' ||
        e.kind === 'validation'
      ) {
        try {
          writeRouteDraft(owner, sourceId, { recipientIds: selected, pending: null })
          setPending(null)
        } catch {
          setStorageBlocked(true)
        }
        if (e.code === 'revision_conflict') {
          const updated = await route.refetch()
          setMessage(updated.isError ? w.unavailable : w.conflict)
        } else setMessage(safeErrorMessage(e, 'general', i18n?.t))
      } else {
        setReconciled(false)
        setMessage(w.uncertain)
      }
    } finally {
      lock.current = false
      setBusy(false)
    }
  }
  const save = () => {
    if (ready && !pending && route.data && selected.length <= 1000)
      void write({ recipientIds: selected, expectedRevision: route.data.revision, key: crypto.randomUUID() })
  }
  const candidates = (directoryReady ? directory : []).filter(
    (chat) =>
      (chat.recipient || selected.includes(chat.id)) && (!chat.hidden || includeHidden || selected.includes(chat.id)),
  )
  const missing = directoryReady ? selected.filter((id) => !directory.some((chat) => chat.id === id)) : []
  const stateFor = (id: number) => {
    if (bindings.isError || bindings.isFetching || !bindings.data) return w.bindingUnknown
    const found = bindings.data.filter((item) => item.currentLink?.internalChatId === id && item.lifecycle === 'active')
    if (
      found.some(
        (item) => item.state === 'unavailable' || item.state === 'conflict' || item.sendCapability === 'denied',
      )
    )
      return w.bindingUnavailable
    if (found.some((item) => item.state === 'bound' && item.sendCapability === 'allowed')) return w.bound
    if (found.some((item) => item.state === 'bound')) return w.bindingUnknown
    return w.unbound
  }
  const toggle = (id: number) =>
    setSelected((old) => (old.includes(id) ? old.filter((value) => value !== id) : [...old, id]))
  return (
    <section className="card" aria-labelledby={`route-title-${sourceId}`}>
      <h3 id={`route-title-${sourceId}`}>{w.title}</h3>
      <p>
        {w.source}: {sourceName} (ID {sourceId})
      </p>
      <p>{w.description}</p>
      {route.isPending && <p role="status">{w.loading}</p>}
      {route.isError && <p role="alert">{safeErrorMessage(route.error, 'general', i18n?.t)}</p>}
      {message && <p role="alert">{message}</p>}
      {pending && !message && <p role="status">{w.uncertain}</p>}
      {storageBlocked && <p role="alert">{w.storage}</p>}
      <button type="button" disabled={busy} onClick={() => void refresh()}>
        {w.refresh}
      </button>
      {route.data && !route.isError && !route.isFetching && (
        <p>
          {w.saved}: {route.data.recipientIds.length ? route.data.recipientIds.join(', ') : w.empty}; {w.revision}:{' '}
          {route.data.revision}
        </p>
      )}
      <p>
        {w.current}: {selected.length}
      </p>
      {directoryReady && candidates.length === 0 && missing.length === 0 && <p>{w.listEmpty}</p>}
      {!directoryReady && <p>{w.unavailable}</p>}
      <ul>
        {candidates.map((chat) => (
          <li key={chat.id}>
            <label>
              <input
                type="checkbox"
                checked={selected.includes(chat.id)}
                disabled={
                  !ready ||
                  !!pending ||
                  (!chat.recipient && !selected.includes(chat.id)) ||
                  (selected.length >= 1000 && !selected.includes(chat.id))
                }
                onChange={() => toggle(chat.id)}
              />
              {chat.name} (ID {chat.id})
            </label>{' '}
            — {chat.hidden ? `${w.hidden}; ` : ''}
            {!chat.recipient ? `${w.notRecipient}; ` : ''}
            {stateFor(chat.id)}
          </li>
        ))}
        {missing.map((id) => (
          <li key={id}>
            <label>
              <input type="checkbox" checked disabled={!ready || !!pending} onChange={() => toggle(id)} />
              {w.notFound} (ID {id})
            </label>
          </li>
        ))}
      </ul>
      {selected.length >= 1000 && <p>{w.limit}</p>}
      {onCompose && (
        <button
          type="button"
          disabled={!ready || !!pending || !route.data}
          onClick={() => {
            if (route.data) onCompose(sourceId, route.data.recipientIds)
          }}
        >
          {w.compose}
        </button>
      )}
      <button type="button" disabled={!ready || !!pending || !draftReady} onClick={save}>
        {w.save}
      </button>
      {pending && (
        <button type="button" disabled={!ready || !reconciled} onClick={() => void write(pending)}>
          {w.retry}
        </button>
      )}
    </section>
  )
}
