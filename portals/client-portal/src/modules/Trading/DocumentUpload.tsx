import { useEffect, useRef, useState, type FormEvent } from 'react'
import { z } from 'zod'
import { useAuth } from '@/core/auth/useAuth'
import { apiClient } from '@/core/api/apiClient'
import { decodeApiResponse } from '@/core/api/errors'
import { lifecycleStorageKey, storageOwner, uploadKey, uploadOwnerPrefix, uploadShareKey } from './storageKeys'
import { cardSchema } from './tradingSchema'
import { CardDetails } from './CardDetails'
import { Documents } from './Documents'

type Card = z.infer<typeof cardSchema>
type Evidence = { name: string; size: number; sha256: string }
type Pending = {
  offerType?: string
  invoiceId?: number | null
  date: string
  termId: number
  version: string
  files: Evidence[]
  before: number[]
  confirmed: boolean
  added: number[]
  invalid?: boolean
}
const inflight = new Set<string>()
const selectedFiles = new Set<string>()
// Shared with lifecycle so an unfinished file selection cannot be lost on withdrawal.
// eslint-disable-next-line react-refresh/only-export-components
export function hasDocumentWork(key: string) {
  return inflight.has(key) || inflight.has(uploadShareKey(key)) || selectedFiles.has(key)
}
// The queue must preserve native file selections across navigation and refresh.
// eslint-disable-next-line react-refresh/only-export-components
export function hasAnyDocumentWork(owner: string) {
  const prefix = uploadOwnerPrefix(owner)
  return [...inflight, ...selectedFiles].some((key) => key.startsWith(prefix))
}
const pendingEvent = 'trading-upload-state-changed'
const pendingSchema = z.object({
  offerType: z.enum(['company', 'invoice']).optional(),
  invoiceId: z.number().int().positive().nullable().optional(),
  date: z.string(),
  termId: z.number().int().positive(),
  version: z.string().min(1),
  files: z
    .array(
      z.object({ name: z.string(), size: z.number().int().positive(), sha256: z.string().regex(/^[0-9a-f]{64}$/) }),
    )
    .min(1),
  before: z.array(z.number().int().positive()),
  confirmed: z.boolean(),
  added: z.array(z.number().int().positive()),
})
function stored(key: string): Pending | null {
  const value = sessionStorage.getItem(key)
  if (value === null) return null
  try {
    return pendingSchema.parse(JSON.parse(value))
  } catch {
    return {
      date: '',
      termId: 0,
      version: 'неизвестна',
      files: [],
      before: [],
      confirmed: false,
      added: [],
      invalid: true,
    }
  }
}
function documentIds(card: Card): number[] | null {
  if (!Array.isArray(card.documents) || !Array.isArray(card.company_documents)) return null
  const docs = [...card.documents, ...card.company_documents]
  if (docs.some((doc) => !doc || typeof doc !== 'object' || !Number.isSafeInteger(doc.id) || doc.id <= 0)) return null
  return Array.from(new Set(docs.map((doc) => doc.id as number)))
}
// eslint-disable-next-line react-refresh/only-export-components
export function validateDocumentFiles(files: File[]): string {
  if (
    !files.length ||
    files.length > 10 ||
    files.some((f) => f.size === 0 || f.size > 10 * 1024 * 1024) ||
    files.reduce((sum, f) => sum + f.size, 0) > 20 * 1024 * 1024
  )
    return 'Выберите от 1 до 10 файлов: каждый до 10 МиБ, всего до 20 МиБ; пустые файлы не принимаются.'
  if (
    files.some((f) => {
      const n = f.name
      const last = n.lastIndexOf('.')
      const suffix = last > 0 && last < n.length - 1 ? n.slice(last) : ''
      return (
        !n ||
        n.length > 200 ||
        n === '.' ||
        n === '..' ||
        n.includes('/') ||
        n.includes('\\') ||
        Array.from(n).some((c) => c.charCodeAt(0) < 32 || c.charCodeAt(0) === 127) ||
        suffix.length > 32
      )
    })
  )
    return 'Недопустимое имя или слишком длинное расширение файла.'
  return ''
}
function readFile(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () =>
      typeof reader.result === 'string' && reader.result.includes(',')
        ? resolve(reader.result.split(',', 2)[1])
        : reject(new Error('read'))
    reader.onerror = () => reject(new Error('read'))
    reader.onabort = () => reject(new Error('read'))
    reader.readAsDataURL(file)
  })
}
async function fingerprint(base64: string): Promise<string> {
  const raw = atob(base64)
  const bytes = Uint8Array.from(raw, (char) => char.charCodeAt(0))
  const digest = await crypto.subtle.digest('SHA-256', bytes)
  return Array.from(new Uint8Array(digest), (b) => b.toString(16).padStart(2, '0')).join('')
}
const resultSchema = z.object({
  version: z.string().min(1),
  documents: z.array(z.object({ document_id: z.number().int().positive(), status: z.literal('unverified') })),
})
const currentSchema = cardSchema.extend({ version: z.string().min(1) })
export function DocumentUpload({
  card,
  onUpdated,
  initialFiles,
  autoUpload = false,
  paused = false,
}: {
  card: Card
  onUpdated: () => void
  initialFiles?: File[]
  autoUpload?: boolean
  paused?: boolean
}) {
  const { user } = useAuth()
  if (
    !user ||
    !['company', 'invoice'].includes(card.offer_type) ||
    (card.offer_type === 'invoice' && !z.object({ id: z.number().int().positive() }).safeParse(card.invoice).success) ||
    typeof card.version !== 'string' ||
    !card.version
  )
    return null
  const owner = storageOwner(user.clientAccountId, user.userId)
  const key = uploadKey(owner, card.date, card.term_id)
  return (
    <Upload
      key={key}
      card={card}
      storageKey={key}
      lifecycleKey={lifecycleStorageKey(owner)}
      onUpdated={onUpdated}
      initialFiles={initialFiles}
      autoUpload={autoUpload}
      paused={paused}
    />
  )
}
function Upload({
  card,
  storageKey,
  lifecycleKey,
  onUpdated,
  initialFiles,
  autoUpload,
  paused,
}: {
  card: Card
  storageKey: string
  lifecycleKey: string
  onUpdated: () => void
  initialFiles?: File[]
  autoUpload: boolean
  paused: boolean
}) {
  const [sharePending, setSharePending] = useState(() => sessionStorage.getItem(uploadShareKey(storageKey)))
  const [inputKey, setInputKey] = useState(0)
  const [files, setFiles] = useState<File[]>(() => initialFiles ?? [])
  const [pending, setPending] = useState(() => stored(storageKey))
  const [latest, setLatest] = useState<Card | null>(null)
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  const [, updateFlight] = useState(0)
  const currentVersion = useRef(String(card.version))
  const currentCard = useRef(card)
  const alive = useRef(true)
  const lock = useRef(false)
  useEffect(() => {
    alive.current = true
    const listener = (event: Event) => {
      if ((event as CustomEvent).detail === storageKey) {
        setPending(stored(storageKey))
        updateFlight((value) => value + 1)
      }
      if ((event as CustomEvent).detail === uploadShareKey(storageKey))
        setSharePending(sessionStorage.getItem(uploadShareKey(storageKey)))
    }
    window.addEventListener(pendingEvent, listener)
    return () => {
      alive.current = false
      selectedFiles.delete(storageKey)
      window.removeEventListener(pendingEvent, listener)
    }
  }, [storageKey])
  const announce = () => window.dispatchEvent(new CustomEvent(pendingEvent, { detail: storageKey }))
  const refresh = async () => {
    if (lock.current) return
    lock.current = true
    setBusy(true)
    setLatest(null)
    setMessage('')
    try {
      const response = await apiClient.get('/api/client/v1/trading/search', { params: { date: card.date } })
      const cards = decodeApiResponse(
        response,
        (data) => z.object({ results: z.array(cardSchema) }).parse(data).results,
      )
      const found = currentSchema.safeParse(cards.find((item) => item.term_id === card.term_id))
      if (
        !found.success ||
        found.data.offer_type !== (pending?.offerType ?? 'company') ||
        (found.data.offer_type === 'invoice' &&
          (!z.object({ id: z.number().int().positive() }).safeParse(found.data.invoice).success ||
            (found.data.invoice as { id: number }).id !==
              (pending?.invoiceId ?? (currentCard.current.invoice as { id: number }).id))) ||
        found.data.date !== card.date ||
        documentIds(found.data) === null
      ) {
        setMessage('Карточка недоступна. Повторная загрузка остаётся заблокированной.')
        return
      }
      setLatest(found.data)
      setMessage('Сверьте список и сохранённые сведения о попытке. Совпадение имён не доказывает совпадение файлов.')
    } catch {
      setMessage('Не удалось обновить карточку. Повторная загрузка остаётся заблокированной.')
    } finally {
      lock.current = false
      setBusy(false)
    }
  }
  const upload = async (event?: FormEvent) => {
    event?.preventDefault()
    if (
      paused ||
      lock.current ||
      pending ||
      sharePending ||
      sessionStorage.getItem(lifecycleKey) ||
      inflight.has(storageKey) ||
      inflight.has(uploadShareKey(storageKey))
    )
      return
    const invalid = validateDocumentFiles(files)
    if (invalid) {
      setMessage(invalid)
      return
    }
    const before = documentIds(currentCard.current)
    if (before === null) {
      setMessage('Список документов неполон. Обновите карточку перед загрузкой.')
      return
    }
    lock.current = true
    inflight.add(storageKey)
    announce()
    setBusy(true)
    setMessage('')
    try {
      const encoded = await Promise.all(
        files.map(async (file) => {
          const data = await readFile(file)
          return { name: file.name, size: file.size, data, sha256: await fingerprint(data) }
        }),
      )
      if (!alive.current) return
      const record: Pending = {
        offerType: currentCard.current.offer_type,
        invoiceId:
          currentCard.current.offer_type === 'invoice' ? (currentCard.current.invoice as { id: number }).id : null,
        date: card.date,
        termId: card.term_id,
        version: currentVersion.current,
        files: encoded.map(({ name, size, sha256 }) => ({ name, size, sha256 })),
        before,
        confirmed: false,
        added: [],
      }
      sessionStorage.setItem(storageKey, JSON.stringify(record))
      setPending(record)
      inflight.add(storageKey)
      announce()
      const response = await apiClient.post(
        `/api/client/v1/trading/terms/${card.term_id}/documents`,
        { date: card.date, version: record.version, files: encoded.map(({ name, data }) => ({ name, data })) },
        { skipAuthRefresh: true },
      )
      const result = decodeApiResponse(response, (data) => resultSchema.parse(data))
      const ids = result.documents.map((d) => d.document_id)
      if (
        ids.length !== files.length ||
        new Set(ids).size !== ids.length ||
        ids.some((id) => record.before.includes(id))
      )
        throw new Error('invalid response')
      const confirmed = { ...record, confirmed: true, added: ids }
      sessionStorage.setItem(storageKey, JSON.stringify(confirmed))
      announce()
      if (alive.current) {
        setMessage('Загрузка подтверждена. Обновите карточку и сверьте документы.')
        onUpdated()
      }
    } catch {
      if (alive.current)
        setMessage(
          stored(storageKey)
            ? 'Результат загрузки не подтверждён или запрос отклонён. Обновите карточку и сверьте документы перед повтором.'
            : 'Не удалось прочитать файлы или сохранить сведения о попытке. Запрос не отправлен.',
        )
    } finally {
      inflight.delete(storageKey)
      announce()
      lock.current = false
      if (alive.current) setBusy(false)
    }
  }
  // The selected File objects exist only for this mounted creation result.
  useEffect(() => {
    if (autoUpload && initialFiles?.length) {
      selectedFiles.add(storageKey)
      void upload()
    }
    // Mount-only on purpose: the automatic upload of the selected files must start once.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])
  return (
    <section>
      <Sharing
        card={card}
        storageKey={storageKey}
        onUpdated={onUpdated}
        uploadPending={
          paused || !!pending || busy || inflight.has(storageKey) || !!sessionStorage.getItem(lifecycleKey)
        }
      />
      <h4>Загрузить файлы {card.offer_type === 'invoice' ? 'счёта' : 'компании'}</h4>
      <p>До 10 файлов, каждый от 1 байта до 10 МиБ, всего до 20 МиБ. Новые файлы не считаются проверенными.</p>
      {pending && (
        <div role="status">
          <p>
            {pending.confirmed
              ? 'Загрузка подтверждена сервером; требуется сверка карточки.'
              : 'Результат загрузки неизвестен или отклонён; требуется сверка карточки.'}
          </p>
          {pending.invalid && <p>Сведения о попытке повреждены. Проверьте документы вручную перед продолжением.</p>}
          <p>
            Версия до загрузки: {pending.version}. Идентификаторы документов до загрузки:{' '}
            {pending.invalid ? 'неизвестно' : pending.before.join(', ') || 'нет'}.
          </p>
          <ul>
            {pending.files.map((file, index) => (
              <li key={index}>
                {file.name} · {file.size} байт · SHA-256 {file.sha256}
              </li>
            ))}
          </ul>
          {pending.confirmed && <p>Получены идентификаторы: {pending.added.join(', ')}.</p>}
        </div>
      )}
      <form
        onSubmit={(event) => {
          void upload(event)
        }}
      >
        <label>
          Файлы {card.offer_type === 'invoice' ? 'счёта' : 'компании'}
          <input
            key={inputKey}
            type="file"
            multiple
            disabled={paused || busy || !!pending || !!sharePending || inflight.has(storageKey)}
            onChange={(e) => {
              const chosen = Array.from(e.target.files ?? [])
              if (chosen.length) selectedFiles.add(storageKey)
              else selectedFiles.delete(storageKey)
              setFiles(chosen)
            }}
          />
        </label>
        <button
          type="submit"
          disabled={paused || busy || !!pending || !!sharePending || inflight.has(storageKey) || !files.length}
        >
          Загрузить файлы
        </button>
      </form>
      {files.length > 0 && !pending && !busy && !inflight.has(storageKey) && (
        <button
          type="button"
          onClick={() => {
            selectedFiles.delete(storageKey)
            setFiles([])
            setInputKey((value) => value + 1)
            setMessage('Выбор файлов сброшен.')
            announce()
          }}
        >
          Сбросить выбранные файлы
        </button>
      )}
      {message && <p role="status">{message}</p>}
      {pending && (
        <button
          type="button"
          className="secondary"
          disabled={busy || inflight.has(storageKey)}
          onClick={() => {
            void refresh()
          }}
        >
          Обновить карточку для сверки файлов
        </button>
      )}
      {latest && pending && (
        <div>
          <p>Актуальная карточка и документы:</p>
          <CardDetails card={latest} open />
          <Documents documents={latest.documents} companyDocuments={latest.company_documents} />
          <p>Текущие идентификаторы документов: {documentIds(latest)?.join(', ') || 'нет'}.</p>
          <p>
            До подтверждения проверьте содержимое файлов. Одинаковые имена не доказывают, что загрузилась именно эта
            попытка.
          </p>
          <button
            type="button"
            disabled={busy || inflight.has(storageKey)}
            onClick={() => {
              currentVersion.current = String(latest.version)
              currentCard.current = latest
              sessionStorage.removeItem(storageKey)
              setPending(null)
              setLatest(null)
              setMessage('Сверка подтверждена. Если нужно, выберите файлы заново перед новой загрузкой.')
              selectedFiles.delete(storageKey)
              setFiles([])
              setInputKey((value) => value + 1)
              onUpdated()
            }}
          >
            Сверил документы и завершить попытку
          </button>
        </div>
      )}
    </section>
  )
}

const sharePendingSchema = z.object({
  documentId: z.number().int().positive(),
  selected: z.boolean(),
  date: z.string(),
  version: z.string(),
  offerType: z.string(),
  invoiceId: z.number().int().positive().nullable(),
  confirmed: z.boolean(),
})
const shareResultSchema = z.object({
  term_id: z.number().int().positive(),
  document_id: z.number().int().positive(),
  selected: z.boolean(),
  url: z.string().nullable(),
})
function Sharing({
  card,
  storageKey,
  onUpdated,
  uploadPending,
}: {
  card: Card
  storageKey: string
  onUpdated: () => void
  uploadPending: boolean
}) {
  const key = uploadShareKey(storageKey)
  const [raw, setRaw] = useState(() => sessionStorage.getItem(key))
  const [view, setView] = useState(card)
  const [latest, setLatest] = useState<Card | null>(null)
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  const lock = useRef(false)
  const alive = useRef(true)
  useEffect(() => {
    alive.current = true
    const listener = (event: Event) => {
      if ((event as CustomEvent).detail === key) setRaw(sessionStorage.getItem(key))
    }
    window.addEventListener(pendingEvent, listener)
    return () => {
      alive.current = false
      window.removeEventListener(pendingEvent, listener)
    }
  }, [key])
  const previousCard = useRef(card)
  useEffect(() => {
    if (card !== previousCard.current) {
      previousCard.current = card
      if (!raw && !busy) setView(card)
    }
  }, [card, raw, busy])
  let record: z.infer<typeof sharePendingSchema> | null = null
  try {
    if (raw) record = sharePendingSchema.parse(JSON.parse(raw))
  } catch {
    /* corrupted snapshot remains locked */
  }
  const announce = () => window.dispatchEvent(new CustomEvent(pendingEvent, { detail: key }))
  const change = async (documentId: number, selected: boolean) => {
    if (
      lock.current ||
      raw ||
      uploadPending ||
      inflight.has(key) ||
      inflight.has(storageKey) ||
      sessionStorage.getItem(storageKey)
    )
      return
    const snapshot = {
      documentId,
      selected,
      date: view.date,
      version: String(view.version),
      offerType: view.offer_type,
      invoiceId: view.offer_type === 'invoice' ? (view.invoice as { id: number }).id : null,
      confirmed: false,
    }
    sessionStorage.setItem(key, JSON.stringify(snapshot))
    setRaw(JSON.stringify(snapshot))
    inflight.add(key)
    announce()
    lock.current = true
    setBusy(true)
    setMessage('')
    try {
      const response = await apiClient.post(
        `/api/client/v1/trading/terms/${view.term_id}/documents/${documentId}/share`,
        { selected },
        { skipAuthRefresh: true },
      )
      const result = decodeApiResponse(response, (data) => shareResultSchema.parse(data))
      if (result.term_id !== view.term_id || result.document_id !== documentId || result.selected !== selected)
        throw new Error('invalid response')
      sessionStorage.setItem(key, JSON.stringify({ ...snapshot, confirmed: true }))
      announce()
      if (alive.current) {
        setMessage(
          selected && !result.url
            ? 'Отметка сохранена. Публичный адрес файлов не настроен.'
            : selected
              ? 'Отметка сохранена; сверьте карточку.'
              : 'Отметка снята; сверьте карточку.',
        )
        onUpdated()
      }
    } catch {
      if (alive.current)
        setMessage('Результат изменения отметки не подтверждён. Обновите карточку и сверьте состояние.')
    } finally {
      inflight.delete(key)
      announce()
      lock.current = false
      if (alive.current) setBusy(false)
    }
  }
  const refresh = async () => {
    if (lock.current || inflight.has(key)) return
    lock.current = true
    setBusy(true)
    setLatest(null)
    setMessage('')
    try {
      const response = await apiClient.get('/api/client/v1/trading/search', { params: { date: card.date } })
      const cards = decodeApiResponse(
        response,
        (data) => z.object({ results: z.array(cardSchema) }).parse(data).results,
      )
      const found = currentSchema.safeParse(cards.find((item) => item.term_id === card.term_id))
      if (
        !found.success ||
        found.data.date !== card.date ||
        !record ||
        found.data.offer_type !== record.offerType ||
        (record.offerType === 'invoice' &&
          (!z.object({ id: z.number().int().positive() }).safeParse(found.data.invoice).success ||
            (found.data.invoice as { id: number }).id !== record.invoiceId)) ||
        !Array.isArray(found.data.documents) ||
        !found.data.documents.some(
          (file) =>
            file &&
            typeof file === 'object' &&
            file.id === record?.documentId &&
            typeof file.share_selected === 'boolean',
        )
      ) {
        setMessage('Карточка или состояние файла недоступны. Повтор заблокирован.')
        return
      }
      setLatest(found.data)
      setMessage('Сверьте текущее состояние отметки и подтвердите продолжение.')
    } catch {
      setMessage('Не удалось обновить карточку. Повтор заблокирован.')
    } finally {
      lock.current = false
      setBusy(false)
    }
  }
  const docs = Array.isArray(view.documents) ? view.documents : []
  const eligible = docs.filter(
    (file): file is Record<string, unknown> =>
      !!file &&
      typeof file === 'object' &&
      Number.isSafeInteger(file.id) &&
      Number(file.id) > 0 &&
      typeof file.name === 'string' &&
      typeof file.share_selected === 'boolean',
  )
  if (!eligible.length && !raw) return null
  return (
    <section>
      <h4>Файлы для отправки</h4>
      <p>Отметка не подтверждает проверку файла; снятие отключает ссылку.</p>
      {eligible.map((file) => (
        <div key={Number(file.id)}>
          <label>
            <input
              type="checkbox"
              checked={file.share_selected === true}
              disabled={
                busy ||
                !!raw ||
                uploadPending ||
                (file.share_selected !== true &&
                  (file.intact !== true || !['verified', 'unverified'].includes(String(file.status))))
              }
              onChange={(e) => {
                void change(Number(file.id), e.target.checked)
              }}
            />{' '}
            Для отправки: {String(file.name)}
          </label>
          {file.share_selected === true && !file.share_url && (
            <span> Ссылка пока недоступна: публичный адрес файлов не настроен.</span>
          )}
        </div>
      ))}
      {raw && (
        <p role="status">
          {record
            ? `${record.confirmed ? 'Ответ получен' : 'Результат неизвестен или отклонён'}: файл ${record.documentId}, ${record.selected ? 'выбрать для отправки' : 'снять отметку'}.`
            : 'Сведения о попытке повреждены; проверьте файл вручную.'}{' '}
          Требуется сверка.
        </p>
      )}
      {message && <p role="status">{message}</p>}
      {raw && (
        <button
          type="button"
          disabled={busy || inflight.has(key)}
          onClick={() => {
            void refresh()
          }}
        >
          Обновить отметку для сверки
        </button>
      )}
      {latest && record && (
        <div>
          <p>
            Текущее состояние:{' '}
            {(latest.documents as Array<Record<string, unknown>>).find((file) => file.id === record?.documentId)
              ?.share_selected
              ? 'выбран для отправки'
              : 'не выбран для отправки'}
            .
          </p>
          <button
            type="button"
            disabled={busy}
            onClick={() => {
              setView(latest)
              setLatest(null)
              sessionStorage.removeItem(key)
              setRaw(null)
              setMessage('Сверка подтверждена.')
              onUpdated()
            }}
          >
            Сверил отметку и продолжить
          </button>
        </div>
      )}
    </section>
  )
}
