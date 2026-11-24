import { useContext, useEffect, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { projectApiError, safeErrorMessage } from '@/core/api/errors'
import { I18nContext } from '@/core/i18n/i18nContext'
import { readConnectionsState, writeConnectionsState, type Intent } from '../model/telegramConnectionsState'
import { fetchChatDirectory, postChatOperation } from '../api/tradingTransferApi'
import { TelegramArchive } from './TelegramArchive'
import { TelegramRouteEditor } from './TelegramRouteEditor'
import { getTelegramCandidates } from '../api/telegramCandidatesApi'
import { getSources, getRoles, postBinding, putRoles, type BindingChange, type Roles } from '../api/telegramBindingsApi'

const labels = {
  ru: {
    open: 'Источники и привязки Telegram',
    close: 'Закрыть источники и привязки',
    warning:
      'Роли не подтверждают внешний адрес. История неполна: события вне периода и с неизвестной датой не доказывают связь. Отвязка сохраняет роли и историю и не подтверждает право отправки.',
    sources: 'Каталог источников',
    search: 'Поиск источников',
    hidden: 'Показывать скрытые',
    noSources: 'На этой странице нет источников.',
    next: 'Следующая страница',
    previous: 'Предыдущая страница',
    retry: 'Обновить',
    retryIntent: 'Повторить исходный запрос',
    checkedCreate: 'Список проверен: продолжить выбор',
    loading: 'Загрузка…',
    chooseChat: 'Выберите внутренний чат',
    chooseCandidate: 'Выберите Telegram-кандидата',
    noChat: 'Не выбран',
    newName: 'Название нового чата',
    create: 'Создать внутренний чат',
    created: 'Проверьте каталог и явно выберите чат; совпадение имени не подтверждает создание нового.',
    duplicate: 'Имя уже встречается: явно выберите существующий чат или исправьте имя.',
    createUnknown: 'Результат создания неизвестен. Проверьте каталог до новых действий.',
    createInvalid: 'Данные чата не приняты. Проверьте название.',
    createAuth: 'Сессия завершилась. Войдите снова и проверьте введённые данные.',
    source: 'Источник',
    sourceDecision: 'Явно подтвердить значение роли источника',
    recipient: 'Получатель',
    reason: 'Основание решения (1–500 символов)',
    save: 'Сохранить роли',
    bind: 'Подтвердить привязку и роли',
    unbind: 'Подтвердить отвязку',
    roles: 'Роли внутреннего чата',
    revision: 'Ревизия ролей',
    basis: 'Основание роли источника',
    candidates: 'Telegram-кандидаты',
    noCandidates: 'На этой странице нет кандидатов.',
    provenance: 'Идентичность',
    archive: 'Архив',
    observation: 'Наблюдение',
    observer: 'Наблюдавший бот',
    group: 'Группа',
    supergroup: 'Супергруппа',
    private: 'Личный',
    other: 'Другой',
    unknown: 'Неизвестно',
    confirmed: 'Подтверждена',
    mismatch: 'Не совпадает',
    conflict: 'Данные изменились. Перечитайте роли и привязку, затем подтвердите действие заново.',
    uncertain: 'Результат неизвестен. Сверьте состояние; автоматического повтора нет.',
    unconfirmed: 'Привязка доступна только после подтверждённого наблюдения. Проверьте событие; обнаружение неполное.',
    current: 'Текущая связь',
    history: 'Прошлые связи',
    from: 'Начало',
    to: 'Окончание',
    roleOnly:
      'Роль не подтверждает Telegram-адрес. Изменение ролей влияет на доступные источники и выбор получателей; сохранённые маршруты не меняются автоматически.',
    migration_from_offer: 'По прежнему предложению',
    observed_offer: 'По новому предложению',
    user: 'Решение пользователя',
    none: 'Не назначена',
    yes: 'Да',
    no: 'Нет',
    stale: 'Чтение недоступно или устарело; запись заблокирована.',
  },
  en: {
    open: 'Telegram sources and bindings',
    close: 'Close sources and bindings',
    warning:
      'Roles do not confirm an external address. History is incomplete: events outside a link period or with unknown dates do not prove a link. Unbinding retains roles and history and does not prove permission to send.',
    sources: 'Source catalog',
    search: 'Search sources',
    hidden: 'Include hidden chats',
    noSources: 'No sources on this page.',
    next: 'Next page',
    previous: 'Previous page',
    retry: 'Refresh',
    retryIntent: 'Retry original request',
    checkedCreate: 'Catalog reviewed: continue selection',
    loading: 'Loading…',
    chooseChat: 'Choose an internal chat',
    chooseCandidate: 'Choose a Telegram candidate',
    noChat: 'None selected',
    newName: 'New internal chat name',
    create: 'Create internal chat',
    created: 'Review the catalog and explicitly select a chat; a matching name does not prove a new chat was created.',
    duplicate: 'This name already exists: explicitly select an existing chat or change the name.',
    createUnknown: 'The creation result is unknown. Review the catalog before further actions.',
    createInvalid: 'The chat details were rejected. Check the name.',
    createAuth: 'The session has ended. Sign in again and review the input.',
    source: 'Source',
    sourceDecision: 'Explicitly confirm the source role value',
    recipient: 'Recipient',
    reason: 'Reason (1–500 characters)',
    save: 'Save roles',
    bind: 'Confirm binding and roles',
    unbind: 'Confirm unbinding',
    roles: 'Internal chat roles',
    revision: 'Roles revision',
    basis: 'Source role basis',
    candidates: 'Telegram candidates',
    noCandidates: 'No candidates on this page.',
    provenance: 'Identity',
    archive: 'Archive',
    observation: 'Observation',
    observer: 'Observer bot',
    group: 'Group',
    supergroup: 'Supergroup',
    private: 'Private',
    other: 'Other',
    unknown: 'Unknown',
    confirmed: 'Confirmed',
    mismatch: 'Mismatch',
    conflict: 'Data changed. Refresh roles and binding, then explicitly confirm again.',
    uncertain: 'The result is unknown. Reconcile the state; there is no automatic retry.',
    unconfirmed: 'Binding requires a confirmed observation. Check the event; discovery is incomplete.',
    current: 'Current link',
    history: 'Past links',
    from: 'Start',
    to: 'End',
    roleOnly:
      'A role does not confirm a Telegram address. Changing roles affects available sources and recipient selection; saved routes do not change automatically.',
    migration_from_offer: 'Previous offer',
    observed_offer: 'New offer',
    user: 'User decision',
    none: 'Not assigned',
    yes: 'Yes',
    no: 'No',
    stale: 'Reading is unavailable or stale; writing is blocked.',
  },
} as const
export function TelegramConnections({
  owner = null,
  onCompose,
}: {
  owner?: string | null
  onCompose?: (sourceId: number, recipientIds: number[]) => void
}) {
  const locale = useContext(I18nContext)?.locale ?? 'ru'
  const w = labels[locale]
  const [open, setOpen] = useState(false)
  const [opened, setOpened] = useState(false)
  return (
    <section>
      <button
        type="button"
        onClick={() => {
          setOpened(true)
          setOpen(!open)
        }}
      >
        {open ? w.close : w.open}
      </button>
      {opened && (
        <div hidden={!open}>
          <ConnectionsPanel owner={owner} onCompose={onCompose} />
        </div>
      )}
    </section>
  )
}
function ConnectionsPanel({
  owner,
  onCompose,
}: {
  owner: string | null
  onCompose?: (sourceId: number, recipientIds: number[]) => void
}) {
  const i18n = useContext(I18nContext)
  const w = labels[i18n?.locale ?? 'ru']
  const [saved] = useState(() => (owner ? readConnectionsState(owner) : 'damaged'))
  const initial = saved !== 'damaged' ? saved : null
  const [search, setSearch] = useState('')
  const [hidden, setHidden] = useState(false)
  const [sourceCursors, setSourceCursors] = useState<(string | null)[]>([null])
  const [candidateCursors, setCandidateCursors] = useState<(string | null)[]>([null])
  const [chatId, setChatId] = useState<number | null>(initial?.chatId ?? null)
  const [candidateId, setCandidateId] = useState(initial?.candidateId ?? '')
  const [roles, setRoles] = useState<Roles | null>(null)
  const [source, setSource] = useState(initial?.source ?? false)
  const [recipient, setRecipient] = useState(initial?.recipient ?? false)
  const [sourceTouched, setSourceTouched] = useState(initial?.sourceTouched ?? false)
  const [reason, setReason] = useState(initial?.reason ?? '')
  const [name, setName] = useState(initial?.name ?? '')
  const [message, setMessage] = useState('')
  const [busy, setBusy] = useState(false)
  const [uncertain, setUncertain] = useState(saved === 'damaged' || !!initial?.intent)
  const [storageBlocked, setStorageBlocked] = useState(saved === 'damaged')
  const [reconciled, setReconciled] = useState(!initial?.intent)
  const [intent, setIntent] = useState<Intent | null>(initial?.intent ?? null)
  useEffect(() => {
    if (!owner || storageBlocked) return
    try {
      writeConnectionsState(owner, { chatId, candidateId, source, recipient, sourceTouched, reason, name, intent })
    } catch {
      setStorageBlocked(true)
    }
  }, [owner, storageBlocked, chatId, candidateId, source, recipient, sourceTouched, reason, name, intent])
  const sourceQuery = useQuery({
    queryKey: ['telegram', 'sources', search, hidden, sourceCursors.at(-1)],
    queryFn: ({ signal }) => getSources(search, hidden, sourceCursors.at(-1) ?? null, signal),
    retry: false,
  })
  const candidateQuery = useQuery({
    queryKey: ['telegram', 'binding-candidates', candidateCursors.at(-1)],
    queryFn: ({ signal }) => getTelegramCandidates(candidateCursors.at(-1) ?? null, signal),
    retry: false,
  })
  const directoryQuery = useQuery({
    queryKey: ['telegram', 'internal-directory'],
    queryFn: fetchChatDirectory,
    retry: false,
  })
  const candidate = candidateQuery.data?.items.find((item) => item.bindingId === candidateId)
  const selected = directoryQuery.data?.find((item) => item.id === chatId)
  const readsStale =
    directoryQuery.isError || directoryQuery.isFetching || candidateQuery.isError || candidateQuery.isFetching
  const validReason = reason.trim().length > 0 && [...reason].length <= 500
  const loadRoles = async (id: number, initialize: boolean) => {
    setBusy(true)
    setMessage('')
    setRoles(null)
    try {
      const current = await getRoles(id)
      setRoles(current)
      if (initialize) {
        setSource(current.source)
        setRecipient(current.recipient)
        setSourceTouched(false)
      }
    } catch (e) {
      setMessage(safeErrorMessage(e, 'general', i18n?.t))
    } finally {
      setBusy(false)
    }
  }
  const selectChat = (id: number | null) => {
    setChatId(id)
    setRoles(null)
    if (id !== null) void loadRoles(id, true)
  }
  const refresh = async (targetChatId: number | null = chatId ?? candidate?.currentLink?.internalChatId ?? null) => {
    setBusy(true)
    setMessage('')
    const result = await Promise.allSettled([
      candidateQuery.refetch(),
      directoryQuery.refetch(),
      sourceQuery.refetch(),
      ...(targetChatId === null ? [] : [getRoles(targetChatId)]),
    ])
    const last = result[3]
    if (last?.status === 'fulfilled' && last.value && 'internalChatId' in last.value) setRoles(last.value as Roles)
    else if (targetChatId !== null) setRoles(null)
    if (
      result.some((r) => r.status === 'rejected') ||
      result.some((r) => r.status === 'fulfilled' && r.value && 'isError' in r.value && r.value.isError)
    )
      setMessage(w.stale)
    const ok = (r: (typeof result)[number] | undefined) =>
      r?.status === 'fulfilled' && !(r.value && 'isError' in r.value && r.value.isError)
    const roleRead = targetChatId !== null && ok(result[3])
    const relevant =
      intent?.kind === 'roles'
        ? ok(result[1]) && roleRead
        : intent?.kind === 'create'
          ? ok(result[1])
          : result.every(ok)
    setReconciled(relevant)
    setBusy(false)
  }
  const fail = async (e: unknown, targetChatId: number | null) => {
    const error = projectApiError(e)
    if (error.kind === 'conflict') {
      await refresh(targetChatId)
      setMessage(w.conflict)
    } else if (['network', 'timeout', 'server', 'unknown'].includes(error.kind)) {
      setUncertain(true)
      setMessage(w.uncertain)
    } else {
      if (error.kind === 'unauthorized') setRoles(null)
      setMessage(safeErrorMessage(error, 'general', i18n?.t))
    }
  }
  const execute = async (command: Exclude<Intent, { kind: 'create' }>) => {
    if (!owner || storageBlocked) {
      setMessage(w.stale)
      return
    }
    try {
      writeConnectionsState(owner, {
        chatId,
        candidateId,
        source,
        recipient,
        sourceTouched,
        reason,
        name,
        intent: command,
      })
    } catch {
      setStorageBlocked(true)
      setMessage(w.stale)
      return
    }
    setIntent(command)
    setBusy(true)
    setMessage('')
    try {
      if (command.kind === 'roles') await putRoles(command.chatId, command.body, command.key)
      else await postBinding(command.body, command.key)
      setIntent(null)
      setUncertain(false)
      setSourceTouched(false)
      await refresh()
    } catch (e) {
      const error = projectApiError(e)
      if (
        ['network', 'timeout', 'server', 'unknown', 'unauthorized'].includes(error.kind) ||
        error.code === 'idempotency_conflict'
      ) {
        setIntent(command)
        setUncertain(true)
        setReconciled(false)
        if (error.kind === 'unauthorized') setRoles(null)
        setMessage(w.uncertain)
      } else {
        setIntent(null)
        setUncertain(false)
        const conflictChat =
          command.kind === 'roles'
            ? command.chatId
            : (command.body.internal_chat_id ?? candidate?.currentLink?.internalChatId ?? null)
        await fail(e, conflictChat)
      }
    } finally {
      setBusy(false)
    }
  }
  const save = async () => {
    if (!roles || !validReason || busy || uncertain) return
    await execute({
      kind: 'roles',
      chatId: roles.internalChatId,
      body: {
        source,
        recipient,
        source_action: sourceTouched ? 'set' : 'preserve',
        expected_revision: roles.revision,
        reason,
      },
      key: crypto.randomUUID(),
    })
  }
  const bindingAction = async (action: 'bind' | 'unbind') => {
    if (
      !candidate ||
      !validReason ||
      busy ||
      uncertain ||
      (action === 'bind' &&
        (!roles ||
          candidate.provenance?.identity !== 'confirmed' ||
          candidate.lifecycle !== 'active' ||
          (!source && !recipient)))
    )
      return
    const body: BindingChange = {
      action,
      binding_id: candidate.bindingId,
      expected_revision: candidate.revision,
      internal_chat_id: action === 'bind' ? roles!.internalChatId : null,
      expected_chat_revision: action === 'bind' ? roles!.revision : null,
      source: action === 'bind' ? source : false,
      recipient: action === 'bind' ? recipient : false,
      source_action: action === 'bind' && sourceTouched ? 'set' : 'preserve',
      reason,
    }
    await execute({ kind: 'binding', body, key: crypto.randomUUID() })
  }
  const create = async () => {
    if (!name.trim() || busy || uncertain || storageBlocked || !owner || !directoryQuery.data) return
    if (directoryQuery.data.some((chat) => chat.name === name.trim())) {
      setMessage(w.duplicate)
      return
    }
    const command: Intent = { kind: 'create', name: name.trim() }
    try {
      writeConnectionsState(owner, {
        chatId,
        candidateId,
        source,
        recipient,
        sourceTouched,
        reason,
        name,
        intent: command,
      })
    } catch {
      setStorageBlocked(true)
      setMessage(w.stale)
      return
    }
    setIntent(command)
    setBusy(true)
    setMessage('')
    try {
      await postChatOperation('create', { name: name.trim(), platform: 'telegram' })
      setIntent(null)
      await directoryQuery.refetch()
      setMessage(w.created)
    } catch (cause) {
      const failure = projectApiError(cause)
      if (failure.status === 401 || failure.status === 403 || failure.status === 409 || failure.status === 422) {
        // Retire the reservation synchronously: a 401 can unmount this panel before React effects run.
        try {
          writeConnectionsState(owner, {
            chatId,
            candidateId,
            source,
            recipient,
            sourceTouched,
            reason,
            name,
            intent: null,
          })
          setIntent(null)
          setUncertain(false)
          if (failure.status === 409) {
            await directoryQuery.refetch()
            setMessage(w.duplicate)
          } else if (failure.status === 422) setMessage(w.createInvalid)
          else if (failure.status === 401) setMessage(w.createAuth)
          else setMessage(safeErrorMessage(failure, 'general', i18n?.t))
        } catch {
          setStorageBlocked(true)
          setUncertain(true)
          setMessage(w.stale)
        }
      } else {
        setUncertain(true)
        setReconciled(false)
        setMessage(w.createUnknown)
        await directoryQuery.refetch()
      }
    } finally {
      setBusy(false)
    }
  }
  const label = (value: string) => (w as Record<string, string>)[value] ?? w.unknown
  return (
    <div className="card">
      <h2>{w.open}</h2>
      <p>{w.warning}</p>
      {message && <p role="alert">{message}</p>}
      {(uncertain || storageBlocked) && !message && <p role="status">{w.uncertain}</p>}
      {intent?.kind === 'create' && reconciled && directoryQuery.data?.some((chat) => chat.name === intent.name) && (
        <button
          type="button"
          disabled={busy}
          onClick={() => {
            setIntent(null)
            setUncertain(false)
            setMessage(w.created)
          }}
        >
          {w.checkedCreate}
        </button>
      )}
      {intent && intent.kind !== 'create' && (
        <button type="button" disabled={busy || !reconciled || storageBlocked} onClick={() => void execute(intent)}>
          {w.retryIntent}
        </button>
      )}
      <button type="button" disabled={busy} onClick={() => void refresh()}>
        {w.retry}
      </button>
      <h3>{w.sources}</h3>
      <label>
        {w.search}
        <input
          value={search}
          onChange={(e) => {
            setSearch(e.target.value)
            setSourceCursors([null])
          }}
        />
      </label>
      <label>
        <input
          type="checkbox"
          checked={hidden}
          onChange={(e) => {
            setHidden(e.target.checked)
            setSourceCursors([null])
          }}
        />
        {w.hidden}
      </label>
      {sourceQuery.isFetching && <p role="status">{w.loading}</p>}
      {sourceQuery.isError && <p role="alert">{safeErrorMessage(sourceQuery.error, 'general', i18n?.t)}</p>}
      {!sourceQuery.isError && !sourceQuery.isFetching && sourceQuery.data && (
        <>
          {sourceQuery.data.items.length === 0 && <p>{w.noSources}</p>}
          <ul>
            {sourceQuery.data.items.map((item) => (
              <li key={item.internalChatId}>
                <button type="button" disabled={busy || uncertain} onClick={() => selectChat(item.internalChatId)}>
                  {item.name} (ID {item.internalChatId})
                </button>{' '}
                — {w.basis}: {label(item.sourceBasis)}
                {item.hidden ? ` (${w.hidden})` : ''}
              </li>
            ))}
          </ul>
          {sourceCursors.length > 1 && (
            <button type="button" onClick={() => setSourceCursors((old) => old.slice(0, -1))}>
              {w.previous}
            </button>
          )}
          {sourceQuery.data.nextCursor !== null && (
            <button type="button" onClick={() => setSourceCursors((old) => [...old, sourceQuery.data.nextCursor])}>
              {w.next}
            </button>
          )}
        </>
      )}
      {directoryQuery.isError && <p role="alert">{safeErrorMessage(directoryQuery.error, 'general', i18n?.t)}</p>}
      <label>
        {w.chooseChat}
        <select
          disabled={busy || uncertain || storageBlocked || directoryQuery.isError || directoryQuery.isFetching}
          value={chatId ?? ''}
          onChange={(e) => selectChat(e.target.value ? Number(e.target.value) : null)}
        >
          <option value="">{w.noChat}</option>
          {!directoryQuery.isError &&
            !directoryQuery.isFetching &&
            directoryQuery.data
              ?.filter((item) => hidden || !item.hidden)
              .map((item) => (
                <option key={item.id} value={item.id}>
                  {item.name} (ID {item.id}){item.hidden ? ` (${w.hidden})` : ''}
                </option>
              ))}
        </select>
      </label>
      <label>
        {w.newName}
        <input value={name} onChange={(e) => setName(e.target.value)} />
      </label>
      <button
        type="button"
        disabled={
          busy || uncertain || storageBlocked || directoryQuery.isError || directoryQuery.isFetching || !name.trim()
        }
        onClick={() => void create()}
      >
        {w.create}
      </button>
      {roles && selected && (
        <>
          <h3>
            {w.roles}: {roles.name} (ID {roles.internalChatId})
          </h3>
          <p>
            {w.revision}: {roles.revision}
          </p>
          <p>
            {w.roleOnly} {w.basis}: {label(roles.sourceBasis)}
          </p>
          <label>
            <input
              type="checkbox"
              checked={source}
              onChange={(e) => {
                setSource(e.target.checked)
                setSourceTouched(true)
              }}
            />
            {w.source}
          </label>
          <label>
            <input
              type="checkbox"
              checked={sourceTouched}
              disabled={source !== roles.source}
              onChange={(e) => setSourceTouched(e.target.checked)}
            />
            {w.sourceDecision}
          </label>
          <label>
            <input type="checkbox" checked={recipient} onChange={(e) => setRecipient(e.target.checked)} />
            {w.recipient}
          </label>
          <button
            type="button"
            disabled={
              busy || uncertain || storageBlocked || directoryQuery.isError || directoryQuery.isFetching || !validReason
            }
            onClick={() => void save()}
          >
            {w.save}
          </button>
        </>
      )}
      {roles?.source && selected && (
        <TelegramArchive key={`archive:${roles.internalChatId}`} internalChatId={roles.internalChatId} />
      )}
      {roles?.source && selected && (
        <TelegramRouteEditor
          key={`${owner}:${roles.internalChatId}`}
          owner={owner}
          sourceId={roles.internalChatId}
          sourceName={roles.name}
          directory={directoryQuery.data ?? []}
          directoryReady={!directoryQuery.isError && !directoryQuery.isFetching && !!directoryQuery.data}
          includeHidden={hidden}
          onCompose={onCompose}
        />
      )}
      <label>
        {w.reason}
        <textarea value={reason} onChange={(e) => setReason(e.target.value)} />
      </label>
      <h3>{w.candidates}</h3>
      {candidateQuery.isFetching && <p role="status">{w.loading}</p>}
      {candidateQuery.isError && <p role="alert">{safeErrorMessage(candidateQuery.error, 'general', i18n?.t)}</p>}
      {!candidateQuery.isError && !candidateQuery.isFetching && candidateQuery.data && (
        <>
          {candidateQuery.data.items.length === 0 && <p>{w.noCandidates}</p>}
          <label>
            {w.chooseCandidate}
            <select disabled={busy || uncertain} value={candidateId} onChange={(e) => setCandidateId(e.target.value)}>
              <option value="">{w.noChat}</option>
              {candidateQuery.data.items.map((item) => (
                <option key={item.bindingId} value={item.bindingId}>
                  {item.telegramTitle ?? w.unknown} — ID {item.telegramChatId} ({item.bindingId})
                </option>
              ))}
            </select>
          </label>
          {candidateCursors.length > 1 && (
            <button
              type="button"
              onClick={() => {
                setCandidateId('')
                setCandidateCursors((old) => old.slice(0, -1))
              }}
            >
              {w.previous}
            </button>
          )}
          {candidateQuery.data.nextCursor !== null && (
            <button
              type="button"
              onClick={() => {
                setCandidateId('')
                setCandidateCursors((old) => [...old, candidateQuery.data.nextCursor])
              }}
            >
              {w.next}
            </button>
          )}
        </>
      )}
      {candidate && !candidateQuery.isError && !candidateQuery.isFetching && (
        <>
          <p>
            {w.provenance}: {label(candidate.provenance?.identity ?? 'unknown')} — {label(candidate.chatType)} — ID{' '}
            {candidate.telegramChatId}
          </p>
          <p>
            {w.archive}: {candidate.provenance?.archiveNamespace ?? w.unknown}; {w.observation}:{' '}
            {candidate.provenance?.observationId ?? w.unknown}
          </p>
          {candidate.provenance?.identity === 'confirmed' && (
            <p>
              {w.observer}: {candidate.provenance.observerBotId ?? w.unknown}
            </p>
          )}
          {candidate.provenance?.identity !== 'confirmed' && <p>{w.unconfirmed}</p>}
          {candidate.currentLink && (
            <p>
              {w.current}: ID {candidate.currentLink.internalChatId}, {w.from}: {candidate.currentLink.linkedAt}
            </p>
          )}
          <h4>{w.history}</h4>
          <ul>
            {candidate.historicalLinks.map((link, index) => (
              <li key={`${link.internalChatId}-${index}`}>
                ID {link.internalChatId}: {w.from} {link.linkedAt}; {w.to} {link.unlinkedAt}
              </li>
            ))}
          </ul>
          {candidate.state === 'unbound' && (
            <button
              type="button"
              disabled={
                busy ||
                uncertain ||
                storageBlocked ||
                readsStale ||
                !roles ||
                !validReason ||
                candidate.provenance?.identity !== 'confirmed' ||
                candidate.lifecycle !== 'active' ||
                (!source && !recipient)
              }
              onClick={() => void bindingAction('bind')}
            >
              {w.bind}
            </button>
          )}
          {candidate.state === 'bound' && (
            <button
              type="button"
              disabled={
                busy || uncertain || storageBlocked || readsStale || !validReason || candidate.lifecycle !== 'active'
              }
              onClick={() => void bindingAction('unbind')}
            >
              {w.unbind}
            </button>
          )}
        </>
      )}
    </div>
  )
}
