import { isDraftSendPending, subscribeSendIntents } from '../model/telegramSendIntent'
import { TelegramSendConfirmation } from './TelegramSendConfirmation'
import { useContext, useEffect, useRef, useState, useSyncExternalStore } from 'react'
import { useQuery } from '@tanstack/react-query'
import { z } from 'zod'
import { projectApiError, safeErrorMessage } from '@/core/api/errors'
import { I18nContext } from '@/core/i18n/i18nContext'
import { getTelegramStatus } from '../api/telegramApi'
import { getTelegramCandidates, type Candidate } from '../api/telegramCandidatesApi'
import { createPreview } from '../api/telegramComposeApi'
import { searchOffers } from '../api/tradingApi'
import {
  activateCompose,
  currentCompose,
  subscribeCompose,
  updateCompose,
  type ComposeDraft,
} from '../model/telegramComposeState'
import {
  addRegistered,
  addUploads,
  moveAttachment,
  prepare,
  recoverFiles,
  removeAttachment,
  verifyFiles,
} from '../model/telegramComposeFiles'
const strings = {
  ru: {
    open: 'Подготовить сообщение Telegram',
    close: 'Закрыть подготовку',
    intro: 'Проверьте предпросмотр и подтвердите отправку отдельно.',
    recipients: 'Получатели',
    recipientsHelp: 'Выберите подтверждённые привязки. Доступность входящего архива не определяет право отправки.',
    text: 'Текст сообщения',
    files: 'Файлы',
    upload: 'Выбрать файлы с устройства',
    searchOpen: 'Найти документ предложения',
    searchClose: 'Закрыть поиск документов',
    date: 'Дата предложения',
    search: 'Поиск предложения',
    submitSearch: 'Найти',
    offerDocs: 'Документы предложения',
    companyDocs: 'Документы компании',
    unknown: 'Неизвестно',
    noDocs: 'Документов в этом списке нет.',
    invoice: 'ID счёта',
    addDocuments: 'Подготовить выбранные документы',
    addError: 'Файлы не добавлены: проверьте лимиты, данные и доступность хранилища.',
    duplicateFile: 'Два выбранных снимка имеют одинаковый ID. Исключите один из них.',
    storage: 'Хранилище намерений недоступно или повреждено. Подготовка файлов заблокирована.',
    recovery: 'Сверяем выбранные файлы…',
    recover: 'Сверить файлы',
    unresolved: 'Результат подготовки неизвестен; 404 не доказывает завершение запроса.',
    retry: 'Повторить исходное копирование',
    retryInitial: 'Подготовить выбранный файл',
    missingFile: 'Для новой загрузки исключите это намерение и заново выберите файл.',
    remove: 'Исключить файл',
    removeConfirm: 'Результат может ещё появиться. Исключить это намерение? Поздний результат не будет добавлен.',
    up: 'Вверх',
    down: 'Вниз',
    preparing: 'Подготовка',
    unstarted: 'Подготовка не начата',
    ready: 'Готов',
    unavailable: 'Недоступен',
    corrupt: 'Повреждён',
    rejected: 'Подготовка отклонена',
    size: 'Размер, байт',
    tooLarge: 'Файл или запрос превышает действующий предел. Проверьте размер и выберите другой файл.',
    fileTooLarge: 'Файл превышает 10 МиБ. Выберите файл меньшего размера.',
    requestTooLarge:
      'Тело запроса превышает 14 МиБ; предел клиентского ingress — 15 МиБ. Выберите файл меньшего размера.',
    missingSnapshot: 'Подготовленный файл не найден или недоступен. Проверьте выбор; не считайте файл удалённым.',
    deniedSnapshot: 'Нет доступа к проверке подготовленного файла.',
    storageSnapshot: 'Хранилище подготовленных файлов недоступно.',
    networkSnapshot: 'Не удалось проверить подготовленный файл из-за сети.',
    checkSnapshot: 'Не удалось безопасно проверить подготовленный файл.',
    hash: 'SHA-256',
    separate: 'Отдельные текст и файлы',
    caption: 'Текст как подпись к файлу',
    captionFile: 'Файл с подписью',
    captionLong: 'Подпись превышает 1024 единицы UTF-16. Сократите текст или явно выберите отдельный режим.',
    invalidText: 'Текст содержит непарный суррогат. Исправьте текст.',
    textLong: 'Текст превышает 20 000 символов.',
    totalLarge: 'Общий размер выбранных файлов превышает предел.',
    changedDuringPreview: 'Состав изменился во время проверки. Запросите новый предпросмотр.',
    preview: 'Показать предпросмотр',
    previewTitle: 'Предпросмотр сервера',
    coverage: 'Охват',
    coveragePartial: 'Частичный',
    coverageUnknown: 'Неизвестен',
    previewMode: 'Режим предпросмотра',
    excluded: 'Исключённые получатели',
    noRecipients: 'Нет допустимых получателей.',
    part: 'Часть',
    binding: 'ID привязки',
    bot: 'ID бота',
    source: 'Источник',
    unresolvedRoute:
      'Для внутреннего чата нет однозначной подтверждённой привязки. Выберите получателя вручную или исключите чат.',
    removeRoute: 'Исключить внутренний чат',
    missingBinding: 'Выбранная привязка сейчас не найдена или недоступна; сервер покажет причину при проверке.',
    removeBinding: 'Исключить привязку',
    clearRoute: 'Исключить все неподобранные чаты',
    unbound: 'Связь или её доступность требуют проверки; сервер повторно проверит выбранный адрес.',
    error: 'Не удалось подготовить предпросмотр. Состав сохранён; проверьте выбранные файлы.',
    loading: 'Загрузка…',
    retryStatus: 'Обновить состояние',
    retryRecipients: 'Обновить получателей',
    leave: 'Введённый текст и выбранные файлы могут быть потеряны при уходе. Продолжить?',
    empty: 'Нет доступных получателей на загруженных страницах.',
    none: 'Не указан',
    not_bound: 'Нет действующей привязки',
    not_recipient: 'Не назначен получателем',
    unsupported_chat: 'Тип чата не поддерживается',
    bot_mismatch: 'Другой бот',
    capability_denied: 'Нет разрешения',
    binding_conflict: 'Конфликт привязки',
    textKind: 'Текст',
    fileKind: 'Файл',
    file_caption: 'Файл с подписью',
    limits: 'Не более 10 файлов, 10 МиБ на файл и 20 МиБ всего.',
    selectFirst: 'Сначала выберите получателя и текст или файл.',
    archive: 'Входящий архив недоступен; сохранённые привязки проверяются отдельно.',
  },
  en: {
    open: 'Prepare Telegram message',
    close: 'Close preparation',
    intro: 'Review the preview and confirm sending separately.',
    recipients: 'Recipients',
    recipientsHelp: 'Choose confirmed bindings. Incoming archive availability does not determine permission to send.',
    text: 'Message text',
    files: 'Files',
    upload: 'Choose files from device',
    searchOpen: 'Find an offer document',
    searchClose: 'Close document search',
    date: 'Offer date',
    search: 'Search offers',
    submitSearch: 'Search',
    offerDocs: 'Offer documents',
    companyDocs: 'Company documents',
    unknown: 'Unknown',
    noDocs: 'No documents in this list.',
    invoice: 'Invoice ID',
    addDocuments: 'Prepare selected documents',
    addError: 'Files were not added: check limits, data and storage availability.',
    duplicateFile: 'Two selected snapshots have the same ID. Exclude one of them.',
    storage: 'Intent storage is unavailable or damaged. File preparation is blocked.',
    recovery: 'Reconciling selected files…',
    recover: 'Reconcile files',
    unresolved: 'The preparation result is unknown; 404 does not prove the request has stopped.',
    retry: 'Retry original copy',
    retryInitial: 'Prepare selected file',
    missingFile: 'To upload again, exclude this intent and choose the file again.',
    remove: 'Exclude file',
    removeConfirm: 'The result may still appear. Exclude this intent? A late result will not be added.',
    up: 'Move up',
    down: 'Move down',
    preparing: 'Preparing',
    unstarted: 'Preparation not started',
    ready: 'Ready',
    unavailable: 'Unavailable',
    corrupt: 'Corrupt',
    rejected: 'Preparation rejected',
    size: 'Size, bytes',
    tooLarge: 'The file or request exceeds the current limit. Check the size and choose another file.',
    fileTooLarge: 'The file exceeds 10 MiB. Choose a smaller file.',
    requestTooLarge: 'The request body exceeds 14 MiB; the client ingress limit is 15 MiB. Choose a smaller file.',
    missingSnapshot:
      'The prepared file was not found or is unavailable. Review the selection; do not assume it was deleted.',
    deniedSnapshot: 'Access to check the prepared file was denied.',
    storageSnapshot: 'The prepared-file storage is unavailable.',
    networkSnapshot: 'The prepared file could not be checked because of the network.',
    checkSnapshot: 'The prepared file could not be checked safely.',
    hash: 'SHA-256',
    separate: 'Separate text and files',
    caption: 'Text as a file caption',
    captionFile: 'Caption file',
    captionLong: 'The caption exceeds 1024 UTF-16 units. Shorten it or explicitly choose separate mode.',
    invalidText: 'Text contains an unpaired surrogate. Correct the text.',
    textLong: 'Text exceeds 20,000 characters.',
    totalLarge: 'The selected files exceed the total size limit.',
    changedDuringPreview: 'The composition changed during verification. Request a new preview.',
    preview: 'Show preview',
    previewTitle: 'Server preview',
    coverage: 'Coverage',
    coveragePartial: 'Partial',
    coverageUnknown: 'Unknown',
    previewMode: 'Preview mode',
    excluded: 'Excluded recipients',
    noRecipients: 'No eligible recipients.',
    part: 'Part',
    binding: 'Binding ID',
    bot: 'Bot ID',
    source: 'Source',
    unresolvedRoute:
      'There is no unique confirmed binding for this internal chat. Select a recipient manually or exclude the chat.',
    removeRoute: 'Exclude internal chat',
    missingBinding: 'The selected binding is missing or unavailable; the server will report the reason during preview.',
    removeBinding: 'Exclude binding',
    clearRoute: 'Exclude all unmatched chats',
    unbound: 'The binding or its availability needs review; the server will recheck the selected address.',
    error: 'Preview could not be prepared. Your composition is retained; check selected files.',
    loading: 'Loading…',
    retryStatus: 'Refresh status',
    retryRecipients: 'Refresh recipients',
    leave: 'Your text and selected files may be lost when leaving. Continue?',
    empty: 'No recipients on the loaded pages.',
    none: 'Not specified',
    not_bound: 'No active binding',
    not_recipient: 'Not a recipient',
    unsupported_chat: 'Unsupported chat type',
    bot_mismatch: 'Different bot',
    capability_denied: 'Permission denied',
    binding_conflict: 'Binding conflict',
    textKind: 'Text',
    fileKind: 'File',
    file_caption: 'File with caption',
    limits: 'At most 10 files, 10 MiB each and 20 MiB total.',
    selectFirst: 'Choose a recipient and text or file first.',
    archive: 'The incoming archive is unavailable; saved bindings are checked separately.',
  },
} as const
type Words = (typeof strings)[keyof typeof strings]
export type ComposeSeed = { owner: string; nonce: string; sourceId: number; recipientIds: number[] }
async function recipients(signal: AbortSignal): Promise<Candidate[]> {
  const items: Candidate[] = []
  const seen = new Set<string>()
  let cursor: string | null = null
  do {
    const page = await getTelegramCandidates(cursor, signal)
    items.push(...page.items)
    cursor = page.nextCursor
    if (cursor !== null && (seen.has(cursor) || seen.size >= 1000)) throw { kind: 'unknown' }
    if (cursor !== null) seen.add(cursor)
  } while (cursor !== null)
  return items.filter(
    (item) =>
      item.lifecycle === 'active' &&
      item.internalChatId !== null &&
      item.recipient &&
      item.provenance?.identity === 'confirmed',
  )
}
const shortDoc = z
  .object({
    id: z.number().int().positive().safe(),
    name: z.string(),
    intact: z.boolean(),
    invoice_id: z.number().int().positive().safe().nullable().optional(),
    classification: z.string().optional(),
  })
  .passthrough()
export function TelegramComposer({
  owner,
  seed,
  onOpenOperation = () => {},
}: {
  owner: string | null
  seed: ComposeSeed | null
  onOpenOperation?: (id: string) => void
}) {
  const w = strings[useContext(I18nContext)?.locale ?? 'ru']
  const [open, setOpen] = useState(false)
  const [activated, setActivated] = useState(false)
  useEffect(() => {
    if (!owner || !seed || seed.owner !== owner) return
    const draft = activateCompose(owner)
    if (!isDraftSendPending(owner, draft.draftId))
      updateCompose(owner, { routeSourceId: seed.sourceId, routeIds: seed.recipientIds, bindingIds: [], preview: null })
    setActivated(true)
    setOpen(true)
    void draft
  }, [owner, seed])
  return (
    <section>
      <button
        type="button"
        disabled={!owner}
        onClick={() => {
          if (owner) activateCompose(owner)
          setActivated(true)
          setOpen(!open)
        }}
      >
        {open ? w.close : w.open}
      </button>
      {activated && owner && (
        <div hidden={!open}>
          <ComposerPanel owner={owner} onOpenOperation={onOpenOperation} />
        </div>
      )}
    </section>
  )
}
function ComposerPanel({ owner, onOpenOperation }: { owner: string; onOpenOperation: (id: string) => void }) {
  const i18n = useContext(I18nContext)
  const w = strings[i18n?.locale ?? 'ru']
  const draft = useSyncExternalStore(subscribeCompose, currentCompose, currentCompose)
  const sendLocked = useSyncExternalStore(
    subscribeSendIntents,
    () => !!draft && isDraftSendPending(owner, draft.draftId),
    () => true,
  )
  const [busy, setBusy] = useState(false)
  const [recovering, setRecovering] = useState(false)
  const [message, setMessage] = useState('')
  const status = useQuery({
    queryKey: ['telegram', 'status'],
    queryFn: ({ signal }) => getTelegramStatus(signal),
    retry: false,
  })
  const chats = useQuery({
    queryKey: ['telegram', 'compose-recipients'],
    queryFn: ({ signal }) => recipients(signal),
    retry: false,
  })
  const lock = useRef(false)
  useEffect(() => {
    let live = true
    const current = currentCompose()
    if (!current || current.owner !== owner || !current.attachments.some((item) => item.status !== 'ready')) return
    setRecovering(true)
    void recoverFiles(owner)
      .then(() => verifyFiles(owner))
      .finally(() => {
        if (live) setRecovering(false)
      })
    return () => {
      live = false
    }
  }, [owner])
  useEffect(() => {
    const current = currentCompose()
    if (
      !current ||
      current.owner !== owner ||
      !chats.data ||
      chats.isError ||
      chats.isFetching ||
      !current.routeIds.length ||
      isDraftSendPending(owner, current.draftId)
    )
      return
    const selected = [...current.bindingIds]
    const unresolved: number[] = []
    for (const id of current.routeIds) {
      const matches = chats.data.filter((item) => item.internalChatId === id)
      if (matches.length === 1 && (selected.includes(matches[0].bindingId) || selected.length < 100)) {
        if (!selected.includes(matches[0].bindingId)) selected.push(matches[0].bindingId)
      } else unresolved.push(id)
    }
    if (unresolved.length !== current.routeIds.length)
      updateCompose(owner, { bindingIds: selected, routeIds: unresolved, preview: null })
  }, [owner, chats.data, chats.isError, chats.isFetching, draft?.routeIds, sendLocked])
  useEffect(() => {
    const current = currentCompose()
    if (
      !current ||
      current.owner !== owner ||
      isDraftSendPending(owner, current.draftId) ||
      current.captionChosen ||
      !current.text ||
      !current.attachments.length
    )
      return
    const first = current.attachments.find((item) => item.status === 'ready' && item.file)?.file
    if (first) updateCompose(owner, { mode: 'caption', captionFileId: first.fileId })
  }, [owner, draft?.text, draft?.attachments, draft?.captionChosen, sendLocked])
  useEffect(() => {
    const warning = (event: BeforeUnloadEvent) => {
      const current = currentCompose()
      if (
        current?.owner === owner &&
        (current.text ||
          current.bindingIds.length ||
          current.routeIds.length ||
          current.attachments.length ||
          current.selectedDocs.length)
      ) {
        event.preventDefault()
        event.returnValue = ''
      }
    }
    const navigate = (event: MouseEvent) => {
      const current = currentCompose()
      const target = event.target instanceof Element ? event.target.closest('a[href]') : null
      if (
        !target ||
        !current ||
        current.owner !== owner ||
        !(
          current.text ||
          current.bindingIds.length ||
          current.routeIds.length ||
          current.attachments.length ||
          current.selectedDocs.length
        )
      )
        return
      const link = target as HTMLAnchorElement
      if (link.origin === location.origin && link.pathname !== location.pathname && !window.confirm(w.leave)) {
        event.preventDefault()
        event.stopPropagation()
      }
    }
    window.addEventListener('beforeunload', warning)
    document.addEventListener('click', navigate, true)
    return () => {
      window.removeEventListener('beforeunload', warning)
      document.removeEventListener('click', navigate, true)
    }
  }, [owner, w.leave])
  if (!draft || draft.owner !== owner) return null
  const patch = (change: Partial<ComposeDraft>) => {
    if (!isDraftSendPending(owner, draft.draftId)) updateCompose(owner, { ...change, preview: null })
  }
  const guardedUpdate = (change: Partial<ComposeDraft>) => {
    if (!isDraftSendPending(owner, draft.draftId)) updateCompose(owner, change)
  }
  const files = draft.attachments.map((item) => item.file).filter((file): file is NonNullable<typeof file> => !!file)
  const allReady = draft.attachments.every((item) => item.status === 'ready' && item.file?.state === 'available')
  const total = files.reduce((sum, file) => sum + file.sizeBytes, 0)
  const duplicateFile = new Set(files.map((file) => file.fileId)).size !== files.length
  const limitFiles = Math.min(10, status.data?.uploadLimits.maxFiles ?? 10)
  const limitOne = Math.min(10 * 1024 * 1024, status.data?.uploadLimits.maxFileBytes ?? 10 * 1024 * 1024)
  const limitTotal = Math.min(20 * 1024 * 1024, status.data?.uploadLimits.maxTotalBytes ?? 20 * 1024 * 1024)
  const captionLong = draft.mode === 'caption' && draft.text.length > 1024
  const badUnicode = /[\uD800-\uDBFF](?![\uDC00-\uDFFF])|(?<![\uD800-\uDBFF])[\uDC00-\uDFFF]/u.test(draft.text)
  const canPreview =
    !busy &&
    !recovering &&
    !draft.storageDamaged &&
    !status.isError &&
    !status.isFetching &&
    !!status.data &&
    !chats.isError &&
    !chats.isFetching &&
    draft.bindingIds.length > 0 &&
    draft.bindingIds.length <= 100 &&
    draft.routeIds.length === 0 &&
    (!!draft.text || files.length > 0) &&
    [...draft.text].length <= 20000 &&
    !badUnicode &&
    allReady &&
    !duplicateFile &&
    files.length <= limitFiles &&
    files.every((file) => file.sizeBytes <= limitOne) &&
    total <= limitTotal &&
    !captionLong &&
    (draft.mode === 'separate' ||
      (!!draft.text && !!draft.captionFileId && files.some((file) => file.fileId === draft.captionFileId)))
  const runRecover = async () => {
    if (lock.current || isDraftSendPending(owner, draft.draftId)) return
    lock.current = true
    setRecovering(true)
    try {
      await recoverFiles(owner)
      await verifyFiles(owner)
    } finally {
      setRecovering(false)
      lock.current = false
    }
  }
  const selectFiles = async (selected: File[]) => {
    if (lock.current || isDraftSendPending(owner, draft.draftId) || !status.data || status.isError || status.isFetching)
      return
    if (
      selected.length + draft.attachments.length > limitFiles ||
      selected.some((file) => file.size > limitOne) ||
      total + selected.reduce((sum, file) => sum + file.size, 0) > limitTotal
    ) {
      setMessage(w.addError)
      return
    }
    lock.current = true
    setBusy(true)
    setMessage('')
    try {
      if (!(await addUploads(owner, selected))) setMessage(w.addError)
    } finally {
      setBusy(false)
      lock.current = false
    }
  }
  const find = async () => {
    if (!draft.searchDate || lock.current || isDraftSendPending(owner, draft.draftId)) return
    lock.current = true
    setBusy(true)
    setMessage('')
    try {
      const result = await searchOffers({ date: draft.searchDate, q: draft.searchText }, new AbortController().signal)
      const latest = currentCompose()
      if (
        latest?.owner === owner &&
        latest.draftId === draft.draftId &&
        latest.searchDate === draft.searchDate &&
        latest.searchText === draft.searchText &&
        !isDraftSendPending(owner, draft.draftId)
      )
        updateCompose(owner, { searchCards: result.results, selectedDocs: [] })
    } catch (e) {
      setMessage(safeErrorMessage(e, 'general', i18n?.t))
    } finally {
      setBusy(false)
      lock.current = false
    }
  }
  const addDocs = async () => {
    if (lock.current || isDraftSendPending(owner, draft.draftId) || !draft.selectedDocs.length) return
    lock.current = true
    setBusy(true)
    setMessage('')
    try {
      if (!(await addRegistered(owner, draft.selectedDocs))) setMessage(w.addError)
      else updateCompose(owner, { selectedDocs: [] })
    } finally {
      setBusy(false)
      lock.current = false
    }
  }
  const submit = async () => {
    if (!canPreview || lock.current || isDraftSendPending(owner, draft.draftId)) return
    lock.current = true
    setBusy(true)
    setMessage('')
    const input = {
      binding_ids: draft.bindingIds,
      text: draft.text,
      file_ids: files.map((file) => file.fileId),
      delivery_mode: draft.mode,
      caption_file_id: draft.mode === 'caption' ? draft.captionFileId : null,
    }
    updateCompose(owner, { preview: null })
    try {
      const result = await createPreview(input)
      const latest = currentCompose()
      const latestFiles = latest?.attachments.map((item) => item.file?.fileId)
      const unchanged =
        latest?.owner === owner &&
        latest.draftId === draft.draftId &&
        latest.routeIds.length === 0 &&
        latest.text === input.text &&
        latest.mode === input.delivery_mode &&
        (latest.mode === 'caption' ? latest.captionFileId : null) === input.caption_file_id &&
        latest.bindingIds.length === input.binding_ids.length &&
        latest.bindingIds.every((id, index) => id === input.binding_ids[index]) &&
        latest.attachments.every((item) => item.status === 'ready' && item.file?.state === 'available') &&
        latestFiles?.length === input.file_ids.length &&
        latestFiles.every((id, index) => id === input.file_ids[index])
      if (unchanged) updateCompose(owner, { preview: result })
      else setMessage(w.changedDuringPreview)
    } catch (cause) {
      const error = projectApiError(cause)
      if (error.kind !== 'unauthorized') await verifyFiles(owner)
      setMessage(`${w.error} ${safeErrorMessage(error, 'general', i18n?.t)}`)
    } finally {
      setBusy(false)
      lock.current = false
    }
  }
  return (
    <div className="card">
      <h2>{w.open}</h2>
      <p>{w.intro}</p>
      <p>{w.limits}</p>
      {message && <p role="alert">{message}</p>}
      {draft.storageDamaged && <p role="alert">{w.storage}</p>}
      {recovering && <p role="status">{w.recovery}</p>}
      {(status.isPending || chats.isPending) && <p role="status">{w.loading}</p>}
      {status.isError && (
        <>
          <p role="alert">{safeErrorMessage(status.error, 'general', i18n?.t)}</p>
          <button type="button" onClick={() => void status.refetch()}>
            {w.retryStatus}
          </button>
        </>
      )}
      {chats.isError && (
        <>
          <p role="alert">{safeErrorMessage(chats.error, 'general', i18n?.t)}</p>
          <button type="button" onClick={() => void chats.refetch()}>
            {w.retryRecipients}
          </button>
        </>
      )}
      {status.data && !status.isError && !status.isFetching && status.data.collector.archiveAccess !== 'available' && (
        <p>{w.archive}</p>
      )}
      {sendLocked && (
        <p role="status">
          {i18n?.locale === 'en'
            ? 'This draft is locked while the send outcome is reconciled.'
            : 'Черновик заблокирован до сверки результата отправки.'}
        </p>
      )}
      <fieldset disabled={sendLocked}>
        <h3>{w.recipients}</h3>
        <p>{w.recipientsHelp}</p>
        {!chats.isError && !chats.isFetching && chats.data?.length === 0 && <p>{w.empty}</p>}
        {draft.routeSourceId !== null && (
          <p>
            {w.source}: {draft.routeSourceId}
          </p>
        )}
        {draft.routeIds.map((id) => (
          <p key={id}>
            ID {id}: {w.unresolvedRoute}{' '}
            <button type="button" onClick={() => patch({ routeIds: draft.routeIds.filter((value) => value !== id) })}>
              {w.removeRoute} {id}
            </button>
          </p>
        ))}
        {draft.routeIds.length > 0 && (
          <button type="button" onClick={() => patch({ routeIds: [] })}>
            {w.clearRoute}
          </button>
        )}
        <ul>
          {!chats.isError &&
            !chats.isFetching &&
            chats.data?.map((item) => (
              <li key={item.bindingId}>
                <label>
                  <input
                    type="checkbox"
                    checked={draft.bindingIds.includes(item.bindingId)}
                    disabled={busy || (!draft.bindingIds.includes(item.bindingId) && draft.bindingIds.length >= 100)}
                    onChange={() =>
                      patch({
                        bindingIds: draft.bindingIds.includes(item.bindingId)
                          ? draft.bindingIds.filter((value) => value !== item.bindingId)
                          : [...draft.bindingIds, item.bindingId],
                      })
                    }
                  />
                  {item.internalName ?? w.unknown} (ID {item.internalChatId}) — {item.telegramTitle ?? w.unknown} (
                  {item.telegramChatId}, {item.bindingId})
                </label>
                {item.state !== 'bound' && <> — {w.unbound}</>}
              </li>
            ))}
        </ul>
        {draft.bindingIds
          .filter((id) => chats.isError || chats.isFetching || !chats.data?.some((item) => item.bindingId === id))
          .map((id) => (
            <p key={id}>
              {id}: {w.missingBinding}{' '}
              <button
                type="button"
                onClick={() => patch({ bindingIds: draft.bindingIds.filter((value) => value !== id) })}
              >
                {w.removeBinding}
              </button>
            </p>
          ))}
        <label>
          {w.text}
          <textarea value={draft.text} onChange={(event) => patch({ text: event.target.value })} />
        </label>
        <h3>{w.files}</h3>
        <label>
          {w.upload}
          <input
            type="file"
            multiple
            disabled={busy || recovering || draft.storageDamaged || status.isError || status.isFetching || !status.data}
            onChange={(event) => {
              const files = Array.from(event.target.files ?? [])
              event.target.value = ''
              void selectFiles(files)
            }}
          />
        </label>
        <button type="button" onClick={() => guardedUpdate({ searchOpen: !draft.searchOpen })}>
          {draft.searchOpen ? w.searchClose : w.searchOpen}
        </button>
        {draft.searchOpen && (
          <section>
            <label>
              {w.date}
              <input
                type="date"
                value={draft.searchDate}
                onChange={(event) => {
                  guardedUpdate({ searchDate: event.target.value, searchCards: null, selectedDocs: [] })
                }}
              />
            </label>
            <label>
              {w.search}
              <input
                value={draft.searchText}
                onChange={(event) => {
                  guardedUpdate({ searchText: event.target.value, searchCards: null, selectedDocs: [] })
                }}
              />
            </label>
            <button type="button" disabled={busy || !draft.searchDate} onClick={() => void find()}>
              {w.submitSearch}
            </button>
            {draft.searchCards?.map((card) => (
              <article key={card.term_id}>
                <h4>
                  {card.company} · {card.inn ?? w.none} · {card.date}
                </h4>
                {(['documents', 'company_documents'] as const).map((scope) => {
                  const raw = card[scope]
                  const list = Array.isArray(raw)
                    ? raw.flatMap((item) => {
                        const parsed = shortDoc.safeParse(item)
                        return parsed.success ? [parsed.data] : []
                      })
                    : []
                  const docScope = scope === 'documents' ? 'offer' : 'company'
                  return (
                    <div key={scope}>
                      <h5>{scope === 'documents' ? w.offerDocs : w.companyDocs}</h5>
                      {!list.length && <p>{w.noDocs}</p>}
                      {list.map((doc) => {
                        const item = {
                          document_id: doc.id,
                          term_id: card.term_id,
                          offer_date: card.date,
                          document_scope: docScope as 'offer' | 'company',
                        }
                        const checked = draft.selectedDocs.some(
                          (row) =>
                            row.document_id === item.document_id &&
                            row.term_id === item.term_id &&
                            row.document_scope === item.document_scope,
                        )
                        return (
                          <label key={doc.id}>
                            <input
                              type="checkbox"
                              disabled={
                                !doc.intact ||
                                busy ||
                                !Number.isSafeInteger(card.term_id) ||
                                card.term_id <= 0 ||
                                card.date !== draft.searchDate
                              }
                              checked={checked}
                              onChange={() =>
                                guardedUpdate({
                                  selectedDocs: checked
                                    ? draft.selectedDocs.filter(
                                        (row) =>
                                          !(
                                            row.document_id === item.document_id &&
                                            row.term_id === item.term_id &&
                                            row.document_scope === item.document_scope
                                          ),
                                      )
                                    : [...draft.selectedDocs, item],
                                })
                              }
                            />
                            {doc.name} · {doc.classification ?? w.none} · {w.invoice}: {doc.invoice_id ?? w.none}
                          </label>
                        )
                      })}
                    </div>
                  )
                })}
              </article>
            ))}
            <button
              type="button"
              disabled={
                busy ||
                recovering ||
                draft.storageDamaged ||
                status.isError ||
                status.isFetching ||
                !status.data ||
                draft.selectedDocs.length === 0 ||
                draft.selectedDocs.length + draft.attachments.length > limitFiles
              }
              onClick={() => void addDocs()}
            >
              {w.addDocuments}
            </button>
          </section>
        )}
        {draft.attachments.length > 0 && (
          <button type="button" disabled={busy || recovering} onClick={() => void runRecover()}>
            {w.recover}
          </button>
        )}
        <ol>
          {draft.attachments.map((item, index) => (
            <li key={item.intent.key}>
              {item.file?.name ?? item.browserFile?.name ?? w.unknown} —{' '}
              {item.status === 'unstarted'
                ? w.unstarted
                : item.status === 'ready'
                  ? w.ready
                  : item.status === 'preparing'
                    ? w.preparing
                    : item.status === 'unavailable'
                      ? w.unavailable
                      : item.status === 'corrupt'
                        ? w.corrupt
                        : item.status === 'rejected'
                          ? w.rejected
                          : item.status === 'missing'
                            ? w.missingSnapshot
                            : item.status === 'access_denied'
                              ? w.deniedSnapshot
                              : item.status === 'storage_error'
                                ? w.storageSnapshot
                                : item.status === 'network_error'
                                  ? w.networkSnapshot
                                  : item.status === 'check_error'
                                    ? w.checkSnapshot
                                    : w.unresolved}
              {item.errorStatus === 413 && (
                <p role="alert">
                  {item.errorCode === 'file_too_large'
                    ? w.fileTooLarge
                    : item.errorCode === 'request_too_large'
                      ? w.requestTooLarge
                      : w.tooLarge}
                </p>
              )}
              {item.file && (
                <>
                  {' '}
                  · {w.size}: {item.file.sizeBytes} · {w.hash}: {item.file.sha256}
                </>
              )}
              {item.status !== 'ready' && item.intent.kind === 'upload' && !item.file && !item.browserFile && (
                <p>{w.missingFile}</p>
              )}
              {(item.status === 'unstarted' || item.status === 'unknown') &&
                !item.file &&
                (item.intent.kind === 'registered' || !!item.browserFile) && (
                  <button
                    type="button"
                    disabled={busy || recovering || draft.storageDamaged}
                    onClick={() => {
                      if (isDraftSendPending(owner, draft.draftId)) return
                      lock.current = true
                      setBusy(true)
                      void prepare(owner, item.intent.key).finally(() => {
                        setBusy(false)
                        lock.current = false
                      })
                    }}
                  >
                    {item.status === 'unstarted'
                      ? w.retryInitial
                      : item.intent.kind === 'registered'
                        ? w.retry
                        : w.retryInitial}
                  </button>
                )}
              <button
                type="button"
                disabled={busy || recovering || index === 0}
                aria-label={`${w.up}: ${item.file?.name ?? item.browserFile?.name ?? w.unknown} ${index + 1}`}
                onClick={() => {
                  if (!isDraftSendPending(owner, draft.draftId)) moveAttachment(owner, index, -1)
                }}
              >
                {w.up}
              </button>
              <button
                type="button"
                disabled={busy || recovering || index === draft.attachments.length - 1}
                aria-label={`${w.down}: ${item.file?.name ?? item.browserFile?.name ?? w.unknown} ${index + 1}`}
                onClick={() => {
                  if (!isDraftSendPending(owner, draft.draftId)) moveAttachment(owner, index, 1)
                }}
              >
                {w.down}
              </button>
              <button
                type="button"
                disabled={busy || recovering}
                aria-label={`${w.remove}: ${item.file?.name ?? item.browserFile?.name ?? w.unknown} ${index + 1}`}
                onClick={() => {
                  if (
                    !isDraftSendPending(owner, draft.draftId) &&
                    ((item.status !== 'unknown' && item.status !== 'unstarted' && item.status !== 'preparing') ||
                      window.confirm(w.removeConfirm))
                  )
                    removeAttachment(owner, item.intent.key)
                }}
              >
                {w.remove}
              </button>
            </li>
          ))}
        </ol>
        <fieldset>
          <legend>{w.captionFile}</legend>
          <label>
            <input
              type="radio"
              name="telegram-mode"
              checked={draft.mode === 'separate'}
              onChange={() => patch({ mode: 'separate', captionFileId: null, captionChosen: true })}
            />
            {w.separate}
          </label>
          <label>
            <input
              type="radio"
              name="telegram-mode"
              checked={draft.mode === 'caption'}
              disabled={!draft.text || !files.length}
              onChange={() => patch({ mode: 'caption', captionFileId: files[0]?.fileId ?? null, captionChosen: true })}
            />
            {w.caption}
          </label>
          {draft.mode === 'caption' && (
            <select
              aria-label={w.captionFile}
              value={draft.captionFileId ?? ''}
              onChange={(event) => patch({ captionFileId: event.target.value || null, captionChosen: true })}
            >
              <option value="">{w.none}</option>
              {files.map((file, index) => (
                <option key={`${file.fileId}:${index}`} value={file.fileId}>
                  {file.name} ({file.fileId})
                </option>
              ))}
            </select>
          )}
        </fieldset>
        {captionLong && <p role="alert">{w.captionLong}</p>}
        {badUnicode && <p role="alert">{w.invalidText}</p>}
        {[...draft.text].length > 20000 && <p role="alert">{w.textLong}</p>}
        {total > limitTotal && <p role="alert">{w.totalLarge}</p>}
        {duplicateFile && <p role="alert">{w.duplicateFile}</p>}
        <button type="button" disabled={!canPreview} onClick={() => void submit()}>
          {w.preview}
        </button>
        {draft.preview && <PreviewPanel preview={draft.preview} candidates={chats.data ?? []} w={w} />}
        {draft.preview && draft.preview.excluded.length > 0 && (
          <button
            type="button"
            onClick={() =>
              patch({
                bindingIds: draft.bindingIds.filter(
                  (id) => !draft.preview!.excluded.some((item) => item.bindingId === id),
                ),
              })
            }
          >
            {i18n?.locale === 'en'
              ? 'Remove excluded recipients and create a new preview'
              : 'Исключить непригодных получателей и создать новый предпросмотр'}
          </button>
        )}
      </fieldset>
      <TelegramSendConfirmation
        owner={owner}
        draftId={draft.draftId}
        preview={draft.preview}
        guard={status.data?.quarantine?.delivery ?? null}
        guardCurrent={!status.isError && !status.isFetching && !!status.data}
        onOpen={onOpenOperation}
        onAccepted={(previewId, draftId) => {
          const current = currentCompose()
          if (current?.owner === owner && current.draftId === draftId && current.preview?.previewId === previewId)
            updateCompose(owner, { preview: null })
        }}
      />
    </div>
  )
}
function PreviewPanel({
  preview,
  candidates,
  w,
}: {
  preview: NonNullable<ComposeDraft['preview']>
  candidates: Candidate[]
  w: Words
}) {
  return (
    <section aria-label={w.previewTitle}>
      <h3>{w.previewTitle}</h3>
      <p>
        {w.intro} {w.coverage}: {preview.coverage === 'partial' ? w.coveragePartial : w.coverageUnknown}
      </p>
      <p>
        {w.previewMode}: {preview.deliveryMode === 'caption' ? w.caption : w.separate}
        {preview.deliveryMode === 'caption' && (
          <>
            ; {w.captionFile}: {preview.captionFileId ?? w.none}
          </>
        )}
      </p>
      {preview.recipients.length === 0 && <p>{w.noRecipients}</p>}
      {preview.excluded.length > 0 && <h4>{w.excluded}</h4>}
      <ul>
        {preview.excluded.map((item) => (
          <li key={item.bindingId}>
            {candidates.find((candidate) => candidate.bindingId === item.bindingId)?.internalName ?? w.unknown} (
            {item.bindingId}) —{' '}
            {candidates.find((candidate) => candidate.bindingId === item.bindingId)?.telegramTitle ?? w.unknown} (
            {candidates.find((candidate) => candidate.bindingId === item.bindingId)?.telegramChatId ?? w.unknown}):{' '}
            {(w as Record<string, string>)[item.reasonCode] ?? w.unknown}
          </li>
        ))}
      </ul>
      {preview.recipients.map((recipient) => (
        <article key={recipient.bindingId}>
          <h4>
            {recipient.internalName} (ID {recipient.internalChatId}) — {recipient.telegramTitle ?? w.unknown} (
            {recipient.telegramChatId})
          </h4>
          <p>
            {w.binding}: {recipient.bindingId}; {w.bot}: {recipient.botId}
          </p>
          <ol>
            {recipient.parts.map((part) => (
              <li key={part.partId}>
                {w.part} {part.order}:{' '}
                {part.kind === 'text' ? w.textKind : part.kind === 'file' ? w.fileKind : w.file_caption}
                {part.text !== null && <p style={{ whiteSpace: 'pre-wrap' }}>{part.text}</p>}
                {part.file && (
                  <p>
                    {part.file.name} · {part.file.mimeType ?? w.unknown} · {w.size}: {part.file.sizeBytes} · {w.hash}:{' '}
                    {part.file.sha256}
                  </p>
                )}
              </li>
            ))}
          </ol>
        </article>
      ))}
    </section>
  )
}
