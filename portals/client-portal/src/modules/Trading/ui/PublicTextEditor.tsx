import { useEffect, useRef, useState, type FormEvent } from 'react'
import { z } from 'zod'
import { useAuth } from '@/core/auth/useAuth'
import type { ApiError } from '@/core/api/errors'
import { announcePersisted, subscribePersisted, usePersistedChanges } from '../model/persistedState'
import { publicTextKey, storageOwner } from '../model/storageKeys'
import { cardSchema } from '../model/tradingSchema'
import { postPublicText, publicTextCardSchema, searchCards } from '../api/tradingApi'
import { CardDetails } from './CardDetails'
import { unknownLabels } from '../model/unknownLabels'

type Card = z.infer<typeof cardSchema>
type EditableCard = z.infer<typeof publicTextCardSchema>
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
  const parsed = publicTextCardSchema.safeParse(card)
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
  const lock = useRef(false)
  const alive = useRef(true)
  const observed = useRef(sessionStorage.getItem(storageKey))
  // The draft and the in-flight set change together: render again on every announcement of the key.
  usePersistedChanges(storageKey)
  const announce = () => announcePersisted(storageKey)
  useEffect(() => {
    alive.current = true
    const unsubscribe = subscribePersisted((key) => {
      if (key === storageKey && sessionStorage.getItem(storageKey) !== observed.current) setExternal(true)
    })
    return () => {
      alive.current = false
      unsubscribe()
    }
  }, [storageKey])
  // Fields saved in the card editor change the server text; follow it unless the user has typed their own text.
  const syncedWith = useRef(`${card.version}|${card.public_text.revision}|${card.public_text.text}`)
  useEffect(() => {
    const next = `${card.version}|${card.public_text.revision}|${card.public_text.text}`
    if (syncedWith.current === next) return
    syncedWith.current = next
    if (textInflight.has(storageKey) || lock.current) return
    setView(card)
    setLatest(null)
    if (sessionStorage.getItem(storageKey) !== null) {
      setMessage('Поля карточки изменились. Ваш несохранённый текст оставлен; отмените его, чтобы взять обновлённый.')
      return
    }
    observed.current = null
    setDraft({
      text: card.public_text.text,
      version: card.version,
      revision: card.public_text.revision,
      blocked: false,
    })
    setMessage('Текст обновлён по изменённым полям карточки.')
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [card.version, card.public_text.revision, card.public_text.text, storageKey])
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
      const items = await searchCards(card.date)
      const fresh = publicTextCardSchema.safeParse(items.find((item) => item.term_id === card.term_id))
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
      const result = await postPublicText(card.term_id, {
        date: card.date,
        version: draft.version,
        revision: draft.revision,
        text: draft.text,
      })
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
  return (
    <details>
      <summary>Редактировать текст для клиента</summary>
      <section>
        {view.public_text.stale && <p>Сохранённый текст устарел; сверьте его с условиями.</p>}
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
