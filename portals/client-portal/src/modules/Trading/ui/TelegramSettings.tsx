import { useContext, useEffect, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { projectApiError, safeErrorMessage } from '@/core/api/errors'
import { I18nContext } from '@/core/i18n/i18nContext'
import { getTelegramStatus, revealTelegramToken, saveTelegramBot } from '../api/telegramApi'
import { TelegramTransitionGuide } from './TelegramTransitionGuide'
import { TelegramDiagnostics } from './TelegramDiagnostics'

const text = {
  ru: {
    title: 'Настройка Telegram',
    close: 'Закрыть',
    loading: 'Загрузка состояния…',
    retry: 'Обновить состояние',
    stale: 'Актуальное состояние недоступно; диагностика скрыта до успешного обновления.',
    empty: 'Бот не настроен',
    token: 'Токен бота',
    save: 'Проверить и сохранить',
    disconnect: 'Отключить',
    reveal: 'Показать сохранённый токен',
    hide: 'Скрыть токен',
    revision: 'Ревизия настройки',
    botRevision: 'Ревизия бота',
    switchWarning:
      'Новый токен может принадлежать тому же или другому bot_id. При замене неначатый остаток может быть приостановлен; уже начатый HTTP не отменяется. Для личного чата с новым ботом требуется новый Start, возможен разрыв приёма.',
    archive: 'Архив',
    namespace: 'ID архива',
    observer: 'ID наблюдавшего бота',
    evidenceAt: 'Время свидетельства идентичности',
    identity: 'Идентичность сборщика',
    webhook: 'Webhook',
    receiving: 'Последнее фактическое событие',
    quarantine: 'Защитные состояния',
    eventState: 'Наблюдение приёма',
    checked: 'Время проверки',
    restore_review: 'Сверка восстановления',
    owner_unconfirmed: 'Владелец не подтверждён',
    history_incomplete: 'История требует сверки',
    webhook_unconfirmed: 'Webhook не подтверждён',
    other_guard: 'Другое защитное ограничение',
    instance: 'Весь экземпляр',
    affected: 'Затронутая часть',
    incoming: 'Приём',
    delivery: 'Доставка',
    warning:
      'Настройка не запускает сборщик и не устанавливает webhook. Проверка бота не подтверждает приём событий. Защитное состояние не гарантирует работоспособность или право запуска.',
    instructions: 'Инструкция по подключению',
    uncertain:
      'Результат неизвестен. Повторите исходное действие с исходным токеном; новый запрос заблокирован до разрешения результата.',
    conflict: 'Настройка изменилась. Состояние перечитано; проверьте его и повторите действие явно.',
    invalid: 'Токен не принят. Проверьте ввод.',
    unavailable: 'Сервис проверки Telegram недоступен. Ввод сохранён.',
    sameBot: 'Сохранён новый токен того же bot_id; прежние роли и маршруты сохраняются.',
    newBot:
      'Сохранён новый bot_id. Неначатый остаток прежнего бота может быть приостановлен; уже начатый HTTP не отменён. Для личного чата нужен новый Start.',
    firstBot: 'Бот сохранён. Настройте приём отдельно и подтвердите фактическое событие.',
    unknown: 'Неизвестно',
    unconfigured: 'Не настроен',
    available: 'Доступен',
    unavailableValue: 'Недоступен',
    confirmed: 'Подтверждена',
    mismatch: 'Не совпадает',
    configured: 'Настроен',
    different: 'Другой',
    observed: 'Наблюдалось',
    clear: 'Ограничения не обнаружены',
    restricted: 'Есть ограничения',
  },
  en: {
    title: 'Telegram settings',
    close: 'Close',
    loading: 'Loading status…',
    retry: 'Refresh status',
    stale: 'Current status is unavailable; diagnostics are hidden until refresh succeeds.',
    empty: 'Bot is not configured',
    token: 'Bot token',
    save: 'Check and save',
    disconnect: 'Disconnect',
    reveal: 'Reveal saved token',
    hide: 'Hide token',
    revision: 'Settings revision',
    botRevision: 'Bot revision',
    switchWarning:
      'The new token may belong to the same or a different bot ID. Replacement may pause unstarted work; an HTTP request already started is not cancelled. Private chats need a new Start and receiving may have a gap.',
    archive: 'Archive',
    namespace: 'Archive ID',
    observer: 'Observer bot ID',
    evidenceAt: 'Identity evidence time',
    identity: 'Collector identity',
    webhook: 'Webhook',
    receiving: 'Last observed event',
    quarantine: 'Protective states',
    eventState: 'Receipt observation',
    checked: 'Checked at',
    restore_review: 'Restore review',
    owner_unconfirmed: 'Owner unconfirmed',
    history_incomplete: 'History requires review',
    webhook_unconfirmed: 'Webhook unconfirmed',
    other_guard: 'Other protective restriction',
    instance: 'Entire instance',
    affected: 'Affected subset',
    incoming: 'Receiving',
    delivery: 'Delivery',
    warning:
      'Saving settings does not start the collector or configure the webhook. Checking the bot does not confirm receipt of events. Protective state does not guarantee operation or permission to start.',
    instructions: 'Connection instructions',
    uncertain:
      'The result is unknown. Retry the original action with the original token; a new request is blocked until the result is resolved.',
    conflict: 'Settings changed. Status was refreshed; review it and explicitly retry.',
    invalid: 'The token was rejected. Check your input.',
    unavailable: 'The Telegram verification service is unavailable. Your input is retained.',
    sameBot: 'A new token for the same bot ID was saved; existing roles and routes remain.',
    newBot:
      'A new bot ID was saved. Unstarted work for the old bot may be paused; an HTTP request already started is not cancelled. Private chats need a new Start.',
    firstBot: 'Bot saved. Configure receiving separately and verify an actual event.',
    unknown: 'Unknown',
    unconfigured: 'Not configured',
    available: 'Available',
    unavailableValue: 'Unavailable',
    confirmed: 'Confirmed',
    mismatch: 'Mismatch',
    configured: 'Configured',
    different: 'Different',
    observed: 'Observed',
    clear: 'No restrictions found',
    restricted: 'Restrictions present',
  },
} as const
type Intent = { action: 'connect' | 'disconnect'; revision: string; key: string; previousBotId: string | null }
export function TelegramSettings() {
  const locale = useContext(I18nContext)?.locale ?? 'ru'
  const [open, setOpen] = useState(false)
  const [uncertain, setUncertain] = useState<Intent | null>(null)
  const [pending, setPending] = useState(false)
  const w = text[locale]
  return (
    <section>
      <button type="button" disabled={pending} onClick={() => setOpen(!open)}>
        {open ? w.close : w.title}
      </button>
      {open && (
        <TelegramPanel uncertain={uncertain} setUncertain={setUncertain} pending={pending} setPending={setPending} />
      )}
    </section>
  )
}
function TelegramPanel({
  uncertain,
  setUncertain,
  pending,
  setPending,
}: {
  uncertain: Intent | null
  setUncertain: (value: Intent | null) => void
  pending: boolean
  setPending: (value: boolean) => void
}) {
  const i18n = useContext(I18nContext)
  const locale = i18n?.locale ?? 'ru'
  const t = i18n?.t
  const w = text[locale]
  const [token, setToken] = useState('')
  const [revealed, setRevealed] = useState('')
  const [uncertainToken, setUncertainToken] = useState<string | null>(null)
  const [error, setError] = useState('')
  const [changeResult, setChangeResult] = useState<'same' | 'new' | 'first' | null>(null)
  const query = useQuery({
    queryKey: ['telegram', 'status'],
    queryFn: ({ signal }) => getTelegramStatus(signal),
    retry: false,
  })
  useEffect(() => {
    if (projectApiError(query.error).kind === 'forbidden') setRevealed('')
    if (projectApiError(query.error).kind === 'unauthorized') {
      setToken('')
      setRevealed('')
      setUncertainToken(null)
    }
  }, [query.error])
  const status = query.data
  const statusAvailable = !query.isError && !query.isFetching
  useEffect(() => {
    if (status && (!status.bot || !status.localTokenRevealAllowed)) setRevealed('')
  }, [status])
  const label = (value: string) =>
    value === 'unavailable' ? w.unavailableValue : ((w as Record<string, string>)[value] ?? w.unknown)
  const fail = async (cause: unknown) => {
    const e = projectApiError(cause)
    if (e.kind === 'forbidden') setRevealed('')
    if (e.kind === 'unauthorized') {
      setToken('')
      setRevealed('')
      setUncertainToken(null)
    }
    if (e.code === 'revision_conflict') {
      const refreshed = await query.refetch()
      setError(refreshed.isError ? safeErrorMessage(refreshed.error, 'general', t) : w.conflict)
    } else if (e.code === 'invalid_bot_token') setError(w.invalid)
    else if (e.code === 'telegram_unavailable') setError(w.unavailable)
    else setError(safeErrorMessage(e, 'general', t))
  }
  const change = async (action: 'connect' | 'disconnect') => {
    if (!status) return
    const intent = uncertain ?? {
      action,
      revision: status.botSettingsRevision,
      key: crypto.randomUUID(),
      previousBotId: status.bot?.botId ?? null,
    }
    if (intent.action !== action) return
    setPending(true)
    setError('')
    setRevealed('')
    try {
      const saved = await saveTelegramBot(
        action === 'connect'
          ? { action, token, expected_revision: intent.revision }
          : { action, expected_revision: intent.revision },
        intent.key,
      )
      if (action === 'connect' && saved?.bot)
        setChangeResult(
          intent.previousBotId === null ? 'first' : intent.previousBotId === saved.bot.botId ? 'same' : 'new',
        )
      else setChangeResult(null)
      setUncertain(null)
      setUncertainToken(null)
      setToken('')
      await query.refetch()
    } catch (cause) {
      const failure = projectApiError(cause)
      const unknownResult =
        failure.kind === 'unknown' ||
        failure.kind === 'network' ||
        failure.kind === 'timeout' ||
        failure.code === 'api_response_contract_invalid' ||
        (failure.kind === 'server' && failure.code !== 'telegram_unavailable')
      const terminal =
        failure.code === 'invalid_bot_token' ||
        failure.code === 'telegram_unavailable' ||
        failure.code === 'revision_conflict'
      const retainUnknown =
        !terminal &&
        (unknownResult ||
          (uncertain !== null &&
            ([401, 403, 409, 422, 503].includes(failure.status ?? 0) ||
              failure.code === 'idempotency_conflict' ||
              failure.kind === 'unauthorized')))
      if (retainUnknown && action === 'connect') setUncertainToken(token)
      else if (!retainUnknown) setUncertainToken(null)
      setUncertain(retainUnknown ? intent : null)
      await fail(cause)
    } finally {
      setPending(false)
    }
  }
  const reveal = async () => {
    if (!status) return
    setPending(true)
    setError('')
    try {
      setRevealed(await revealTelegramToken(status.botSettingsRevision))
    } catch (cause) {
      await fail(cause)
    } finally {
      setPending(false)
    }
  }
  return (
    <div className="card" aria-label={w.title}>
      <h2>{w.title}</h2>
      <p>{w.warning}</p>
      <TelegramTransitionGuide />
      {changeResult && (
        <p role="status">{changeResult === 'same' ? w.sameBot : changeResult === 'new' ? w.newBot : w.firstBot}</p>
      )}
      <a href="https://core.telegram.org/bots/tutorial" target="_blank" rel="noreferrer">
        {w.instructions}
      </a>
      {query.isPending && <p role="status">{w.loading}</p>}
      {uncertain && <p role="status">{w.uncertain}</p>}
      {(error || query.error) && <p role="alert">{error || safeErrorMessage(query.error, 'general', t)}</p>}
      <button type="button" disabled={pending} onClick={() => void query.refetch()}>
        {w.retry}
      </button>
      {!statusAvailable && !query.isPending && (
        <div role="status">
          <p>{w.stale}</p>
          <p>
            {w.incoming}: {w.unknown}
          </p>
          <p>
            {w.delivery}: {w.unknown}
          </p>
        </div>
      )}
      {status && (
        <>
          {statusAvailable && (
            <>
              <p>
                {status.bot
                  ? `${status.bot.displayName} (${status.bot.username ?? '—'}, ID: ${status.bot.botId})`
                  : w.empty}
              </p>
              {status.bot && (
                <p>
                  {w.botRevision}: {status.bot.revision}
                </p>
              )}
              <p>
                {w.revision}: {status.botSettingsRevision}
              </p>
              <p>
                {w.archive}: {label(status.collector.archiveAccess)}
              </p>
              <p>
                {w.namespace}: {status.collector.archiveNamespace ?? w.unknown}
              </p>
              <p>
                {w.identity}: {label(status.collector.identity)}
              </p>
              {status.collector.identity === 'confirmed' && (
                <p>
                  {w.observer}: {status.collector.observerBotId ?? w.unknown}
                </p>
              )}
              <p>
                {w.evidenceAt}: {status.collector.evidenceAt ?? w.unknown}
              </p>
              <p>
                {w.webhook}: {label(status.collector.webhook)}
              </p>
              <p>
                {w.eventState}: {label(status.collector.receiving)}
              </p>
              <p>
                {w.receiving}: {status.collector.lastObservedAt ?? w.unknown}
              </p>
              <h3>{w.quarantine}</h3>
              {(['receiving', 'delivery'] as const).map((direction) => (
                <p key={direction}>
                  {direction === 'receiving' ? w.incoming : w.delivery}: {label(status.quarantine[direction].state)}{' '}
                  {status.quarantine[direction].restrictions
                    .map((r) => `${label(r.scope)}: ${label(r.reason)}`)
                    .join(', ')}
                  ; {w.checked}: {status.quarantine[direction].checkedAt ?? w.unknown}
                </p>
              ))}
              <TelegramDiagnostics archiveAccess={status.collector.archiveAccess} />
            </>
          )}
          {status.bot && <p>{w.switchWarning}</p>}
          <label>
            {w.token}
            <input
              type="password"
              autoComplete="off"
              value={token}
              onChange={(event) => setToken(event.target.value)}
            />
          </label>
          <button
            type="button"
            disabled={
              pending ||
              !statusAvailable ||
              !token ||
              !!(uncertain && (uncertain.action !== 'connect' || (uncertainToken !== null && uncertainToken !== token)))
            }
            onClick={() => void change('connect')}
          >
            {w.save}
          </button>
          {(status.bot || uncertain?.action === 'disconnect') && (
            <button
              type="button"
              disabled={pending || !statusAvailable || !!(uncertain && uncertain.action !== 'disconnect')}
              onClick={() => void change('disconnect')}
            >
              {w.disconnect}
            </button>
          )}
          {status.localTokenRevealAllowed && status.bot && (
            <button
              type="button"
              disabled={pending || !statusAvailable}
              onClick={() => (revealed ? setRevealed('') : void reveal())}
            >
              {revealed ? w.hide : w.reveal}
            </button>
          )}
          {revealed && status.bot && status.localTokenRevealAllowed && statusAvailable && <output>{revealed}</output>}
        </>
      )}
    </div>
  )
}
