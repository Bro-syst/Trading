import { useContext, useEffect, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { safeErrorMessage } from '@/core/api/errors'
import { I18nContext } from '@/core/i18n/i18nContext'
import {
  downloadArchiveFile,
  getArchiveBindings,
  getArchiveConflicts,
  getArchiveMessages,
  getArchives,
  type ArchiveFile,
  type ArchiveMessage,
} from '../api/telegramArchiveApi'
import type { Candidate } from '../api/telegramCandidatesApi'
const text = {
  ru: {
    open: 'Входящие Telegram',
    close: 'Закрыть входящие',
    archive: 'Архив',
    chooseArchive: 'Выберите архив',
    chooseBinding: 'Выберите внешний чат / привязку',
    choose: 'Не выбрано',
    unknown: 'Неизвестно',
    active: 'Активный',
    historical: 'Исторический',
    available: 'Доступен',
    unavailable: 'Недоступен',
    archiveDown: 'Архив недоступен: это не означает отсутствие событий или файлов. Проверьте архив и повторите чтение.',
    warning:
      'Показан внешний чат целиком. История и обнаружение неполны; одна страница не означает полноты. Время вне периода или неизвестное время не доказывает принадлежность внутреннему источнику.',
    identityWarning: 'Происхождение события не подтверждено текущим ботом; проверьте архив и наблюдение.',
    loading: 'Загрузка…',
    retry: 'Повторить чтение',
    refresh: 'Начать выборку заново',
    previous: 'Предыдущая страница',
    next: 'Следующая страница',
    more: 'Доступна следующая страница.',
    emptyArchives: 'Зарегистрированных архивов нет.',
    emptyBindings: 'На этой странице нет чатов.',
    emptyMessages: 'На этой странице нет наблюдений; это не доказывает отсутствие событий.',
    bot: 'ID бота архива',
    bindingBot: 'ID бота привязки',
    chat: 'Telegram ID чата',
    binding: 'ID привязки / кандидата',
    source: 'Внутренний чат',
    from: 'Начало связи',
    to: 'Конец связи',
    current: 'Текущая связь',
    past: 'Прошлая связь',
    periods: 'Периоды связи',
    noPeriods: 'Связь не установлена; это кандидат архива.',
    dateFrom: 'Дата с',
    dateTo: 'Дата по',
    invalidDates: 'Начало периода позже окончания.',
    event: 'Событие',
    observation: 'ID наблюдения',
    message: 'ID сообщения',
    messageRef: 'ID сообщения в архиве',
    revision: 'Ревизия версии',
    fileId: 'ID файла',
    mime: 'Тип файла',
    update: 'ID обновления',
    author: 'Автор',
    originalAt: 'Время сообщения',
    editAt: 'Время правки',
    receivedAt: 'Время получения',
    version: 'Версия',
    currentVersion: 'Наблюдаемая текущая',
    olderVersion: 'Другая версия',
    confirmed_order: 'Порядок подтверждён',
    preliminary: 'Предварительно',
    provenance: 'Происхождение',
    confirmed: 'Подтверждено',
    mismatch: 'Несовпадение',
    observer: 'ID наблюдавшего бота',
    run: 'ID запуска',
    reply: 'Ответ на ID',
    mediaGroup: 'ID альбома',
    conflict: 'Конфликт',
    none_observed: 'Не обнаружен; скрытые конфликты не исключены',
    detected: 'Обнаружен',
    completeness: 'Полнота',
    partial: 'Частичная',
    coverage: 'Охват',
    periodUnknown: 'Время события неизвестно; отнести к периоду нельзя',
    inside: 'Время попадает в период; принадлежность не доказана',
    outside: 'Время вне периода',
    files: 'Файлы',
    noFiles: 'В этом событии известных файлов не обнаружено; история может быть неполной.',
    pending: 'Ожидание',
    saved: 'Проверенно доступен',
    error: 'Ошибка',
    unsupported: 'Не поддерживается',
    corrupt: 'Повреждён',
    file: 'Файл',
    download: 'Скачать проверенную версию',
    fileError: 'Файл не удалось получить. Состояние могло измениться; перечитайте архив.',
    showConflict: 'Открыть доказательства конфликта',
    hideConflict: 'Закрыть доказательства',
    original: 'Оригинал',
    alternative: 'Альтернатива',
    hash: 'SHA-256',
    json: 'Сохранённая строка JSON',
    noAlternative: 'На этой странице альтернатив нет.',
    dateEvent: 'Сопоставление времени с периодами',
    messageKind: 'Сообщение',
    edited_message: 'Правка сообщения',
    channel_post: 'Публикация канала',
    edited_channel_post: 'Правка публикации',
    message_label: 'Сообщение',
    fileSize: 'Размер, байт',
    fileHash: 'Хэш',
    fileVersion: 'Версия файла',
  },
  en: {
    open: 'Telegram incoming',
    close: 'Close incoming',
    archive: 'Archive',
    chooseArchive: 'Choose archive',
    chooseBinding: 'Choose external chat / binding',
    choose: 'Not selected',
    unknown: 'Unknown',
    active: 'Active',
    historical: 'Historical',
    available: 'Available',
    unavailable: 'Unavailable',
    archiveDown:
      'The archive is unavailable; this does not mean events or files did not exist. Check the archive and retry.',
    warning:
      'The entire external chat is shown. History and discovery are incomplete; one page is not complete coverage. A time outside a link period or an unknown time does not prove that an event belongs to an internal source.',
    identityWarning: 'This event’s provenance is not confirmed for the current bot; check the archive and observation.',
    loading: 'Loading…',
    retry: 'Retry reading',
    refresh: 'Start reading from the beginning',
    previous: 'Previous page',
    next: 'Next page',
    more: 'A next page is available.',
    emptyArchives: 'No archives are registered.',
    emptyBindings: 'No chats on this page.',
    emptyMessages: 'No observations on this page; this does not prove that events were absent.',
    bot: 'Archive bot ID',
    bindingBot: 'Binding bot ID',
    chat: 'Telegram chat ID',
    binding: 'Binding / candidate ID',
    source: 'Internal chat',
    from: 'Link start',
    to: 'Link end',
    current: 'Current link',
    past: 'Past link',
    periods: 'Link periods',
    noPeriods: 'No link is established; this is an archive candidate.',
    dateFrom: 'Date from',
    dateTo: 'Date to',
    invalidDates: 'Start date is after end date.',
    event: 'Event',
    observation: 'Observation ID',
    message: 'Message ID',
    messageRef: 'Archive message ID',
    revision: 'Version revision',
    fileId: 'File ID',
    mime: 'File type',
    update: 'Update ID',
    author: 'Author',
    originalAt: 'Message time',
    editAt: 'Edit time',
    receivedAt: 'Receipt time',
    version: 'Version',
    currentVersion: 'Observed current',
    olderVersion: 'Other version',
    confirmed_order: 'Order confirmed',
    preliminary: 'Preliminary',
    provenance: 'Provenance',
    confirmed: 'Confirmed',
    mismatch: 'Mismatch',
    observer: 'Observer bot ID',
    run: 'Run ID',
    reply: 'Reply to ID',
    mediaGroup: 'Album ID',
    conflict: 'Conflict',
    none_observed: 'Not observed; hidden conflicts are not excluded',
    detected: 'Detected',
    completeness: 'Completeness',
    partial: 'Partial',
    coverage: 'Coverage',
    periodUnknown: 'Event time is unknown; it cannot be placed in a period',
    inside: 'Time falls in the period; association is not proven',
    outside: 'Time is outside the period',
    files: 'Files',
    noFiles: 'No known files were detected in this event; history may be incomplete.',
    pending: 'Pending',
    saved: 'Verified available',
    error: 'Error',
    unsupported: 'Unsupported',
    corrupt: 'Corrupt',
    file: 'File',
    download: 'Download verified version',
    fileError: 'The file could not be retrieved. Its state may have changed; refresh the archive.',
    showConflict: 'Open conflict evidence',
    hideConflict: 'Close evidence',
    original: 'Original',
    alternative: 'Alternative',
    hash: 'SHA-256',
    json: 'Stored JSON string',
    noAlternative: 'No alternatives on this page.',
    dateEvent: 'Time compared with link periods',
    messageKind: 'Message',
    edited_message: 'Edited message',
    channel_post: 'Channel post',
    edited_channel_post: 'Edited channel post',
    message_label: 'Message',
    fileSize: 'Size, bytes',
    fileHash: 'Hash',
    fileVersion: 'File version',
  },
} as const
type Words = (typeof text)[keyof typeof text]
const label = (w: Words, key: string) => (w as Record<string, string>)[key] ?? w.unknown
export function TelegramArchive({ internalChatId }: { internalChatId?: number }) {
  const locale = useContext(I18nContext)?.locale ?? 'ru'
  const w = text[locale]
  const [open, setOpen] = useState(false)
  return (
    <section>
      <button type="button" onClick={() => setOpen(!open)}>
        {open ? w.close : w.open}
      </button>
      {open && <ArchivePanel internalChatId={internalChatId} />}
    </section>
  )
}
function ArchivePanel({ internalChatId }: { internalChatId?: number }) {
  const i18n = useContext(I18nContext)
  const w = text[i18n?.locale ?? 'ru']
  const [namespace, setNamespace] = useState('')
  const [bindingId, setBindingId] = useState('')
  const [pages, setPages] = useState<(string | null)[]>([null])
  const archives = useQuery({
    queryKey: ['telegram', 'archives'],
    queryFn: ({ signal }) => getArchives(signal),
    retry: false,
  })
  const archive = archives.data?.find((item) => item.archiveNamespace === namespace)
  const bindings = useQuery({
    queryKey: ['telegram', 'archive-bindings', namespace, internalChatId ?? null, pages.at(-1)],
    queryFn: ({ signal }) => getArchiveBindings(namespace, pages.at(-1) ?? null, signal, internalChatId),
    enabled: !!namespace && !archives.isError && !archives.isFetching && !!archive,
    retry: false,
  })
  const binding = bindings.data?.items.find((item) => item.bindingId === bindingId)
  const archiveReady = !!archive && archive.access === 'available' && !archives.isError && !archives.isFetching
  const changeArchive = (value: string) => {
    setNamespace(value)
    setBindingId('')
    setPages([null])
  }
  return (
    <div className="card">
      <h2>{w.open}</h2>
      <p>{w.warning}</p>
      {archives.isFetching && <p role="status">{w.loading}</p>}
      {archives.isError && <p role="alert">{safeErrorMessage(archives.error, 'general', i18n?.t)}</p>}
      <button type="button" onClick={() => void archives.refetch()}>
        {w.retry}
      </button>
      {!archives.isError && !archives.isFetching && archives.data && (
        <>
          {archives.data.length === 0 && <p>{w.emptyArchives}</p>}
          <label>
            {w.chooseArchive}
            <select value={namespace} onChange={(e) => changeArchive(e.target.value)}>
              <option value="">{w.choose}</option>
              {archives.data.map((item) => (
                <option key={item.archiveNamespace} value={item.archiveNamespace}>
                  {item.label} — {item.archiveNamespace} — {label(w, item.role)} — {label(w, item.access)}
                </option>
              ))}
            </select>
          </label>
        </>
      )}
      {archive && !archives.isError && !archives.isFetching && (
        <>
          <p>
            {w.archive}: {archive.label} ({archive.archiveNamespace}) — {label(w, archive.access)}
          </p>
          <p>
            {w.bot}: {archive.botId ?? w.unknown}
          </p>
          {archive.access === 'unavailable' && <p role="status">{w.archiveDown}</p>}
          {bindings.isFetching && <p role="status">{w.loading}</p>}
          {bindings.isError && (
            <>
              <p role="alert">{safeErrorMessage(bindings.error, 'general', i18n?.t)}</p>
              <button
                type="button"
                onClick={() => {
                  setBindingId('')
                  if (pages.length > 1) setPages([null])
                  else void bindings.refetch()
                }}
              >
                {w.refresh}
              </button>
            </>
          )}
          {!bindings.isError && !bindings.isFetching && bindings.data && (
            <>
              {bindings.data.items.length === 0 && <p>{w.emptyBindings}</p>}
              <label>
                {w.chooseBinding}
                <select value={bindingId} onChange={(e) => setBindingId(e.target.value)}>
                  <option value="">{w.choose}</option>
                  {bindings.data.items.map((item) => (
                    <option key={item.bindingId} value={item.bindingId}>
                      {item.telegramTitle ?? w.unknown} — {item.telegramChatId} — {item.bindingId} —{' '}
                      {label(w, item.lifecycle)}
                    </option>
                  ))}
                </select>
              </label>
              {pages.length > 1 && (
                <button
                  type="button"
                  onClick={() => {
                    setBindingId('')
                    setPages((old) => old.slice(0, -1))
                  }}
                >
                  {w.previous}
                </button>
              )}
              {bindings.data.nextCursor !== null && (
                <>
                  <p>{w.more}</p>
                  <button
                    type="button"
                    onClick={() => {
                      setBindingId('')
                      setPages((old) => [...old, bindings.data.nextCursor])
                    }}
                  >
                    {w.next}
                  </button>
                </>
              )}
            </>
          )}
          {binding && !bindings.isError && !bindings.isFetching && (
            <>
              {internalChatId !== undefined && (
                <p>
                  {w.source}: {internalChatId}
                </p>
              )}
              <p>
                {w.chat}: {binding.telegramChatId}
              </p>
              <p>
                {w.bindingBot}:{' '}
                {binding.provenance?.identity === 'confirmed' ? (binding.botId ?? w.unknown) : w.unknown}
              </p>
              <p>
                {w.binding}: {binding.bindingId}
              </p>
              <p>{w.periods}:</p>
              {!binding.currentLink && binding.historicalLinks.length === 0 && <p>{w.noPeriods}</p>}
              {binding.currentLink && (
                <p>
                  {w.current}: {w.source} {binding.currentLink.internalChatId} {binding.internalName ?? ''}; {w.from}:{' '}
                  {binding.currentLink.linkedAt}
                </p>
              )}
              {binding.historicalLinks.map((link, index) => (
                <p key={`${link.internalChatId}-${index}`}>
                  {w.past}: {w.source} {link.internalChatId}; {w.from}: {link.linkedAt}; {w.to}: {link.unlinkedAt}
                </p>
              ))}
              {archiveReady && <Messages key={`${namespace}:${bindingId}`} namespace={namespace} binding={binding} />}
            </>
          )}
        </>
      )}
    </div>
  )
}
function Messages({ namespace, binding }: { namespace: string; binding: Candidate }) {
  const i18n = useContext(I18nContext)
  const w = text[i18n?.locale ?? 'ru']
  const [from, setFrom] = useState('')
  const [to, setTo] = useState('')
  const [pages, setPages] = useState<(string | null)[]>([null])
  const invalid = !!from && !!to && from > to
  const query = useQuery({
    queryKey: ['telegram', 'archive-messages', namespace, binding.bindingId, from, to, pages.at(-1)],
    queryFn: ({ signal }) =>
      getArchiveMessages(binding.bindingId, namespace, binding.telegramChatId, pages.at(-1) ?? null, from, to, signal),
    enabled: !invalid,
    retry: false,
  })
  const reset = () => {
    if (pages.length === 1) void query.refetch()
    else setPages([null])
  }
  return (
    <section>
      <h3>{w.open}</h3>
      <label>
        {w.dateFrom}
        <input
          type="date"
          value={from}
          onChange={(e) => {
            setFrom(e.target.value)
            setPages([null])
          }}
        />
      </label>
      <label>
        {w.dateTo}
        <input
          type="date"
          value={to}
          onChange={(e) => {
            setTo(e.target.value)
            setPages([null])
          }}
        />
      </label>
      {invalid && <p role="alert">{w.invalidDates}</p>}
      <button type="button" disabled={invalid} onClick={reset}>
        {w.refresh}
      </button>
      {!invalid && query.isFetching && <p role="status">{w.loading}</p>}
      {!invalid && query.isError && <p role="alert">{safeErrorMessage(query.error, 'general', i18n?.t)}</p>}
      {!invalid && !query.isFetching && !query.isError && query.data && (
        <>
          <p>
            {w.coverage}: {label(w, query.data.coverage)}
          </p>
          {query.data.items.length === 0 && <p>{w.emptyMessages}</p>}
          {query.data.items.map((item) => (
            <Message key={item.observationId} item={item} binding={binding} namespace={namespace} />
          ))}
          {pages.length > 1 && (
            <button type="button" onClick={() => setPages((old) => old.slice(0, -1))}>
              {w.previous}
            </button>
          )}
          {query.data.nextCursor !== null && (
            <>
              <p>{w.more}</p>
              <button type="button" onClick={() => setPages((old) => [...old, query.data.nextCursor])}>
                {w.next}
              </button>
            </>
          )}
        </>
      )}
    </section>
  )
}
function Message({ item, binding, namespace }: { item: ArchiveMessage; binding: Candidate; namespace: string }) {
  const w = text[useContext(I18nContext)?.locale ?? 'ru']
  const [showConflict, setShowConflict] = useState(false)
  const eventTime = item.eventKind.startsWith('edited_') ? item.editAt : item.originalAt
  const periods = [...binding.historicalLinks, ...(binding.currentLink ? [binding.currentLink] : [])]
  return (
    <article>
      <h4>
        {w.event}: {label(w, item.eventKind === 'message' ? 'message_label' : item.eventKind)}
      </h4>
      <p>
        {w.observation}: {item.observationId}; {w.message}: {item.messageId}; {w.messageRef}: {item.messageRef};{' '}
        {w.update}: {item.updateId}; {w.revision}: {item.revision}
      </p>
      <p>
        {w.author}: {item.author ?? w.unknown}
      </p>
      <p>
        {w.originalAt}: {item.originalAt ?? w.unknown}; {w.editAt}: {item.editAt ?? w.unknown}; {w.receivedAt}:{' '}
        {item.receivedAt}
      </p>
      <p>
        {w.version}: {item.currentVersion ? w.currentVersion : w.olderVersion};{' '}
        {label(w, item.currentVersionConfidence)}; {w.completeness}: {label(w, item.completeness)}
      </p>
      <p>
        {w.provenance}: {label(w, item.provenance.identity)}
        {item.provenance.identity === 'confirmed' && (
          <>
            ; {w.observer}: {item.provenance.observerBotId ?? w.unknown}; {w.run}: {item.provenance.runId ?? w.unknown}
          </>
        )}
      </p>
      {item.provenance.identity !== 'confirmed' && <p>{w.identityWarning}</p>}
      <p>
        {w.reply}: {item.replyMessageId ?? w.unknown}; {w.mediaGroup}: {item.mediaGroupId ?? w.unknown}
      </p>
      {item.text !== null && <p style={{ whiteSpace: 'pre-wrap' }}>{item.text}</p>}
      {periods.length > 0 && (
        <>
          <p>{w.dateEvent}</p>
          <ul>
            {periods.map((period, index) => {
              const event = eventTime ? Date.parse(eventTime) : NaN
              const start = Date.parse(period.linkedAt)
              const end = period.unlinkedAt === null ? null : Date.parse(period.unlinkedAt)
              const known = Number.isFinite(event) && Number.isFinite(start) && (end === null || Number.isFinite(end))
              const inside = known && event >= start && (end === null || event < end)
              return (
                <li key={`${period.internalChatId}-${index}`}>
                  {w.source} {period.internalChatId}: {!known ? w.periodUnknown : inside ? w.inside : w.outside}
                </li>
              )
            })}
          </ul>
        </>
      )}
      <p>
        {w.conflict}: {label(w, item.conflict)}
      </p>
      {item.conflict === 'detected' && (
        <>
          <button type="button" onClick={() => setShowConflict(!showConflict)}>
            {showConflict ? w.hideConflict : w.showConflict}
          </button>
          {showConflict && <ConflictEvidence namespace={namespace} observationId={item.observationId} />}
        </>
      )}
      <h5>{w.files}</h5>
      {item.files.length === 0 && <p>{w.noFiles}</p>}
      <ul>
        {item.files.map((file, index) => (
          <ArchiveFileRow
            key={`${file.fileId ?? 'unknown'}-${index}`}
            file={file}
            namespace={namespace}
            observationId={item.observationId}
          />
        ))}
      </ul>
    </article>
  )
}
function ArchiveFileRow({
  file,
  namespace,
  observationId,
}: {
  file: ArchiveFile
  namespace: string
  observationId: string
}) {
  const i18n = useContext(I18nContext)
  const w = text[i18n?.locale ?? 'ru']
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const controller = useRef<AbortController | null>(null)
  useEffect(() => () => controller.current?.abort(), [])
  const download = async () => {
    if (!file.fileId || !file.fileVersionRef || file.state !== 'saved' || controller.current) return
    const request = new AbortController()
    controller.current = request
    setBusy(true)
    setError('')
    try {
      const blob = await downloadArchiveFile(observationId, file.fileId, namespace, file.fileVersionRef, request.signal)
      if (request.signal.aborted) return
      const url = URL.createObjectURL(blob)
      try {
        const link = document.createElement('a')
        link.href = url
        link.download =
          Array.from(file.name ?? w.file, (ch) =>
            ch === '/' || ch === '\\' || ch.charCodeAt(0) < 32 || ch.charCodeAt(0) === 127 ? '_' : ch,
          ).join('') || w.file
        document.body.appendChild(link)
        link.click()
        link.remove()
      } finally {
        URL.revokeObjectURL(url)
      }
    } catch (cause) {
      if (!request.signal.aborted) setError(`${w.fileError} ${safeErrorMessage(cause, 'general', i18n?.t)}`)
    } finally {
      controller.current = null
      if (!request.signal.aborted) setBusy(false)
    }
  }
  return (
    <li>
      {file.name ?? w.file} — {label(w, file.state)}; {w.fileId}: {file.fileId ?? w.unknown}; {w.mime}:{' '}
      {file.mimeType ?? w.unknown}; {w.fileSize}: {file.sizeBytes ?? w.unknown}; {w.fileHash}:{' '}
      {file.sha256 ?? w.unknown}; {w.fileVersion}: {file.fileVersionRef ?? w.unknown}{' '}
      {file.state === 'saved' && file.fileId && file.fileVersionRef && (
        <button type="button" disabled={busy} onClick={() => void download()}>
          {w.download}
        </button>
      )}
      {error && <p role="alert">{error}</p>}
    </li>
  )
}
function ConflictEvidence({ namespace, observationId }: { namespace: string; observationId: string }) {
  const i18n = useContext(I18nContext)
  const w = text[i18n?.locale ?? 'ru']
  const [pages, setPages] = useState<(string | null)[]>([null])
  const query = useQuery({
    queryKey: ['telegram', 'archive-conflict', namespace, observationId, pages.at(-1)],
    queryFn: ({ signal }) => getArchiveConflicts(observationId, namespace, pages.at(-1) ?? null, signal),
    retry: false,
  })
  return (
    <section>
      {query.isFetching && <p role="status">{w.loading}</p>}
      {query.isError && (
        <>
          <p role="alert">{safeErrorMessage(query.error, 'general', i18n?.t)}</p>
          <button type="button" onClick={() => void query.refetch()}>
            {w.retry}
          </button>
          {pages.length > 1 && (
            <button type="button" onClick={() => setPages([null])}>
              {w.refresh}
            </button>
          )}
        </>
      )}
      {!query.isError && !query.isFetching && query.data && (
        <>
          <h5>{w.original}</h5>
          <p>
            {w.hash}: {query.data.originalSha256}
          </p>
          <p>{w.json}:</p>
          <pre style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>{query.data.originalUpdateJson}</pre>
          {query.data.alternatives.length === 0 && <p>{w.noAlternative}</p>}
          {query.data.alternatives.map((item) => (
            <div key={item.sha256}>
              <h5>{w.alternative}</h5>
              <p>
                {w.hash}: {item.sha256}; {w.receivedAt}: {item.receivedAt}
              </p>
              <pre style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>{item.updateJson}</pre>
            </div>
          ))}
          {pages.length > 1 && (
            <button type="button" onClick={() => setPages((old) => old.slice(0, -1))}>
              {w.previous}
            </button>
          )}
          {query.data.nextCursor !== null && (
            <>
              <p>{w.more}</p>
              <button type="button" onClick={() => setPages((old) => [...old, query.data.nextCursor])}>
                {w.next}
              </button>
            </>
          )}
        </>
      )}
    </section>
  )
}
