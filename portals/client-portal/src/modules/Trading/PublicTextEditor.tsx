import { useEffect, useRef, useState, type FormEvent } from 'react'
import { z } from 'zod'
import { useAuth } from '@/core/auth/useAuth'
import { apiClient } from '@/core/api/apiClient'
import { decodeApiResponse, type ApiError } from '@/core/api/errors'
import { publicTextKey, storageOwner } from './storageKeys'
import { cardSchema } from './tradingSchema'
import { CardDetails } from './CardDetails'
import { unknownLabels } from './unknownLabels'

type Card = z.infer<typeof cardSchema>
const publicSchema = z
  .object({
    revision: z.number().int().positive().nullable(),
    text: z.string(),
    preview: z.string(),
    stale: z.boolean(),
    warnings: z.array(z.string()),
  })
  .passthrough()
const editableSchema = cardSchema.extend({ version: z.string().min(1), public_text: publicSchema })
const resultSchema = publicSchema.extend({
  term_id: z.number().int().positive(),
  version: z.string().min(1),
  revision: z.number().int().positive(),
})
type EditableCard = z.infer<typeof editableSchema>
type Draft = { text: string; version: string; revision: number | null; blocked: boolean; damaged?: boolean }
const draftSchema = z.object({
  text: z.string(),
  version: z.string().min(1),
  revision: z.number().int().positive().nullable(),
  blocked: z.boolean(),
})
function readDraft(key: string, card: EditableCard): Draft {
  const raw = sessionStorage.getItem(key)
  if (raw === null)
    return { text: card.public_text.text, version: card.version, revision: card.public_text.revision, blocked: false }
  try {
    return draftSchema.parse(JSON.parse(raw))
  } catch {
    return { text: '', version: card.version, revision: card.public_text.revision, blocked: true, damaged: true }
  }
}
const textInflight = new Set<string>()
export function PublicTextEditor({ card, onSaved }: { card: Card; onSaved: (card: Card) => void }) {
  const { user } = useAuth()
  const parsed = editableSchema.safeParse(card)
  if (!user || !parsed.success) return null
  const key = publicTextKey(storageOwner(user.clientAccountId, user.userId), card.date, card.term_id)
  return <Editor key={key} card={parsed.data} storageKey={key} onSaved={onSaved} />
}
function Editor({
  card,
  storageKey,
  onSaved,
}: {
  card: EditableCard
  storageKey: string
  onSaved: (card: Card) => void
}) {
  const [draft, setDraft] = useState(() => readDraft(storageKey, card))
  const [latest, setLatest] = useState<EditableCard | null>(null)
  const [view, setView] = useState(card)
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  const [external, setExternal] = useState(false)
  const [, updateFlight] = useState(0)
  const lock = useRef(false)
  const alive = useRef(true)
  const observed = useRef(sessionStorage.getItem(storageKey))
  const announce = () =>
    window.dispatchEvent(new CustomEvent('trading-public-text-draft-changed', { detail: storageKey }))
  useEffect(() => {
    alive.current = true
    const listener = (event: Event) => {
      if ((event as CustomEvent).detail !== storageKey) return
      if (sessionStorage.getItem(storageKey) !== observed.current) setExternal(true)
      updateFlight((value) => value + 1)
    }
    window.addEventListener('trading-public-text-draft-changed', listener)
    return () => {
      alive.current = false
      window.removeEventListener('trading-public-text-draft-changed', listener)
    }
  }, [storageKey])
  const persist = (value: Draft) => {
    if (
      external ||
      sessionStorage.getItem(storageKey) !== observed.current ||
      (textInflight.has(storageKey) && !lock.current)
    ) {
      setExternal(true)
      setMessage('Черновик изменился в другой карточке. Сверьте текущий черновик перед продолжением.')
      return false
    }
    const raw = JSON.stringify(value)
    sessionStorage.setItem(storageKey, raw)
    observed.current = raw
    setDraft(value)
    announce()
    return true
  }
  const reloadDraft = () => {
    if (textInflight.has(storageKey) || lock.current) return
    observed.current = sessionStorage.getItem(storageKey)
    setDraft(readDraft(storageKey, view))
    setLatest(null)
    setExternal(false)
    setMessage('Показан текущий черновик. Проверьте ввод и при необходимости сверьте текст с сервером.')
  }
  const refresh = async () => {
    if (lock.current || external || textInflight.has(storageKey)) return
    lock.current = true
    setBusy(true)
    setLatest(null)
    setMessage('')
    try {
      const response = await apiClient.get('/api/client/v1/trading/search', { params: { date: card.date } })
      const items = decodeApiResponse(
        response,
        (data) => z.object({ results: z.array(cardSchema) }).parse(data).results,
      )
      const fresh = editableSchema.safeParse(items.find((item) => item.term_id === card.term_id))
      if (!fresh.success || fresh.data.date !== card.date || fresh.data.offer_type !== card.offer_type) {
        setMessage('Предложение недоступно. Черновик сохранён; повторное сохранение заблокировано.')
        return
      }
      setLatest(fresh.data)
      setMessage('Сверьте свой текст с текущими данными и текстом на сервере.')
    } catch {
      setMessage('Не удалось обновить карточку. Черновик сохранён.')
    } finally {
      lock.current = false
      if (alive.current) setBusy(false)
    }
  }
  const submit = async (event: FormEvent) => {
    event.preventDefault()
    if (external || textInflight.has(storageKey) || lock.current || draft.blocked) return
    if (!draft.text.trim() || Array.from(draft.text).length > 20000) {
      setMessage('Укажите непустой текст до 20000 символов.')
      return
    }
    lock.current = true
    if (!persist({ ...draft, blocked: true })) {
      lock.current = false
      return
    }
    textInflight.add(storageKey)
    announce()
    setBusy(true)
    setMessage('')
    try {
      const response = await apiClient.post(
        `/api/client/v1/trading/terms/${card.term_id}/public-text`,
        { date: card.date, version: draft.version, revision: draft.revision, text: draft.text },
        { skipAuthRefresh: true },
      )
      const result = decodeApiResponse(response, (data) => resultSchema.parse(data))
      if (
        result.term_id !== card.term_id ||
        result.version !== draft.version ||
        result.text !== draft.text ||
        (draft.revision !== null && result.revision <= draft.revision)
      )
        throw new Error('Неподтверждённый ответ')
      if (alive.current) {
        sessionStorage.removeItem(storageKey)
        observed.current = null
        announce()
        onSaved({ ...view, public_text: result })
      }
    } catch (error) {
      if (alive.current)
        setMessage(
          (error as ApiError).status === 409
            ? 'Сохранение отклонено или данные изменились. Ввод сохранён; обновите карточку и сверьте текст.'
            : 'Сохранение не подтверждено. Ввод сохранён; обновите карточку и проверьте результат перед повтором.',
        )
    } finally {
      textInflight.delete(storageKey)
      lock.current = false
      announce()
      if (alive.current) setBusy(false)
    }
  }
  const discard = () => {
    if (external || textInflight.has(storageKey) || lock.current || busy || draft.blocked) return
    const raw = sessionStorage.getItem(storageKey)
    try {
      if (
        !raw ||
        !draftSchema.safeParse(JSON.parse(raw)).success ||
        JSON.stringify(draftSchema.parse(JSON.parse(raw))) !== JSON.stringify(draftSchema.parse(draft)) ||
        draftSchema.parse(JSON.parse(raw)).blocked
      ) {
        setMessage('Черновик изменился в другой карточке или повреждён; откройте карточку заново и сверьте ввод.')
        return
      }
    } catch {
      setMessage('Черновик повреждён; проверьте текущий текст перед продолжением.')
      return
    }
    sessionStorage.removeItem(storageKey)
    observed.current = null
    announce()
    setDraft({
      text: view.public_text.text,
      version: view.version,
      revision: view.public_text.revision,
      blocked: false,
    })
    setLatest(null)
    setMessage('Несохранённые изменения текста отменены.')
  }
  const comment =
    view.client_comment &&
    typeof view.client_comment === 'object' &&
    'text' in view.client_comment &&
    typeof view.client_comment.text === 'string'
      ? view.client_comment.text
      : ''
  return (
    <details>
      <summary>Редактировать текст для клиента</summary>
      <section>
        <p>
          Текст сохраняется для варианта. Проверьте назначение, сроки и существенные условия; сохранение не подтверждает
          отправку.
        </p>
        {view.public_text.stale && <p>Сохранённый текст устарел; сверьте его с условиями.</p>}
        {view.public_text.revision === null && (
          <p>Показана автоматическая заготовка; проверьте её перед сохранением.</p>
        )}
        {view.public_text.warnings.length > 0 && <p>Предупреждения: {view.public_text.warnings.join('; ')}</p>}
        {external && (
          <div role="status">
            <p>
              Черновик изменился в другой карточке; ваш текущий ввод не заменял его. Сверьте его перед продолжением.
            </p>
            <button type="button" disabled={busy || textInflight.has(storageKey)} onClick={reloadDraft}>
              Открыть текущий черновик текста
            </button>
          </div>
        )}
        {draft.blocked && <p role="status">Повторное сохранение заблокировано до загрузки и сверки карточки.</p>}
        {draft.damaged && (
          <p role="alert">Сохранённый черновик повреждён; проверьте текущие данные перед продолжением.</p>
        )}
        <form
          onSubmit={(event) => {
            void submit(event)
          }}
        >
          <label>
            Текст для клиента
            <textarea
              value={draft.text}
              disabled={busy || draft.blocked || external || textInflight.has(storageKey)}
              onChange={(e) => persist({ ...draft, text: e.target.value })}
            />
          </label>
          <button type="submit" disabled={busy || draft.blocked || external || textInflight.has(storageKey)}>
            Сохранить текст
          </button>
        </form>
        <button
          type="button"
          className="secondary"
          disabled={
            busy || draft.blocked || external || textInflight.has(storageKey) || !sessionStorage.getItem(storageKey)
          }
          onClick={discard}
        >
          Отменить несохранённые изменения текста
        </button>
        {comment && (
          <p className="trading-text">
            Отдельный комментарий: {comment}. Он добавляется при сборке и редактируется отдельно.
          </p>
        )}
        {message && <p role="status">{message}</p>}
        {draft.blocked && (
          <button
            type="button"
            className="secondary"
            disabled={busy || external || textInflight.has(storageKey)}
            onClick={() => {
              void refresh()
            }}
          >
            Обновить карточку для сверки текста
          </button>
        )}
        {latest && (
          <section>
            <h4>Актуальная карточка для сверки</h4>
            {latest.unknown.length > 0 && (
              <p>
                Требует проверки:{' '}
                {latest.unknown
                  .map((reason) => unknownLabels[reason] ?? 'требуется дополнительная проверка')
                  .join(', ')}
              </p>
            )}
            <CardDetails card={latest} open />
            <p>Текст на сервере:</p>
            <p className="trading-text">{latest.public_text.text}</p>
            <p>Предпросмотр сохранённого текста:</p>
            <p className="trading-text">{latest.public_text.preview}</p>
            <p>
              Статус:{' '}
              {latest.public_text.stale
                ? 'текст устарел'
                : latest.public_text.revision === null
                  ? 'заготовка'
                  : 'сохранён'}
            </p>
            {latest.public_text.warnings.length > 0 && <p>Предупреждения: {latest.public_text.warnings.join('; ')}</p>}
            <button
              type="button"
              disabled={busy}
              onClick={() => {
                if (
                  !persist({
                    ...draft,
                    version: latest.version,
                    revision: latest.public_text.revision,
                    blocked: false,
                    damaged: false,
                  })
                )
                  return
                setView(latest)
                setLatest(null)
                setMessage('Сверка подтверждена. Проверьте текст перед сохранением.')
              }}
            >
              Сверил данные и продолжить редактирование текста
            </button>
          </section>
        )}
      </section>
    </details>
  )
}
