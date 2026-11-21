import { useEffect, useRef, useState, type FormEvent } from 'react'
import { z } from 'zod'
import { apiClient } from '@/core/api/apiClient'
import { useAuth } from '@/core/auth/useAuth'
import { decodeApiResponse } from '@/core/api/errors'
import { cardDraftKey, lifecycleStorageKey, publicTextKey, uploadKey, uploadShareKey } from './storageKeys'
import { cardSchema } from './tradingSchema'
import { hasDocumentWork } from './DocumentUpload'
type Card = z.infer<typeof cardSchema>
const withdrawnSchema = z.object({
  term_id: z.number().int().positive(),
  company: z.string(),
  inn: z.string().nullable(),
  source_chat: z.string(),
  date: z.string(),
  version: z.string().min(1),
  reopenable: z.boolean(),
})
type Withdrawn = z.infer<typeof withdrawnSchema>
const intentSchema = z.object({
  termId: z.number().int().positive(),
  company: z.string(),
  date: z.string(),
  action: z.enum(['withdraw', 'reopen']),
  reason: z.string().min(1),
  version: z.string().min(1),
  confirmed: z.boolean(),
})
function hasCardDraft(key: string) {
  const raw = sessionStorage.getItem(key)
  if (!raw) return false
  try {
    const draft = JSON.parse(raw)
    return (
      draft.blocked === true ||
      Object.entries(draft).some(
        ([name, value]) =>
          !['base', 'blocked'].includes(name) &&
          (name === 'fields' || name === 'invoice'
            ? !!value && typeof value === 'object' && Object.keys(value).length > 0
            : value !== undefined),
      )
    )
  } catch {
    return true
  }
}
const inflight = new Set<string>()
const eventName = 'trading-lifecycle-state'
export function Lifecycle({
  date,
  selected,
  onClear,
  onUpdated,
}: {
  date: string
  selected: Card | null
  onClear: () => void
  onUpdated: () => void
}) {
  const { user } = useAuth()
  if (!user) return null
  const owner = `${encodeURIComponent(user.clientAccountId)}:${encodeURIComponent(user.userId)}`
  return (
    <LifecycleForm key={owner} owner={owner} date={date} selected={selected} onClear={onClear} onUpdated={onUpdated} />
  )
}
function LifecycleForm({
  owner,
  date,
  selected,
  onClear,
  onUpdated,
}: {
  owner: string
  date: string
  selected: Card | null
  onClear: () => void
  onUpdated: () => void
}) {
  const key = lifecycleStorageKey(owner)
  const [raw, setRaw] = useState(() => sessionStorage.getItem(key))
  const [open, setOpen] = useState(false)
  const [items, setItems] = useState<Withdrawn[] | null>(null)
  const [choice, setChoice] = useState<Withdrawn | null>(null)
  const [reason, setReason] = useState('')
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  const [comparison, setComparison] = useState('')
  const lock = useRef(false)
  const alive = useRef(true)
  const request = useRef(0)
  useEffect(() => {
    alive.current = true
    const listener = (event: Event) => {
      if ((event as CustomEvent).detail === key) setRaw(sessionStorage.getItem(key))
    }
    window.addEventListener(eventName, listener)
    return () => {
      alive.current = false
      window.removeEventListener(eventName, listener)
    }
  }, [key])
  useEffect(() => {
    request.current += 1
    setItems(null)
    setChoice(null)
    setOpen(false)
    setMessage('')
  }, [date])
  let intent: z.infer<typeof intentSchema> | null = null
  try {
    if (raw) intent = intentSchema.parse(JSON.parse(raw))
  } catch {
    /* повреждённое намерение остаётся заблокированным */
  }
  const announce = () => window.dispatchEvent(new CustomEvent(eventName, { detail: key }))
  const loadWithdrawn = async (day: string) => {
    const response = await apiClient.get('/api/client/v1/trading/withdrawn', { params: { date: day } })
    return decodeApiResponse(response, (data) => z.object({ items: z.array(withdrawnSchema) }).parse(data).items)
  }
  const showWithdrawn = async () => {
    if (lock.current) return
    lock.current = true
    const generation = ++request.current
    setBusy(true)
    setMessage('')
    setOpen(true)
    setItems(null)
    try {
      const result = await loadWithdrawn(date)
      if (generation === request.current) setItems(result.filter((item) => item.date === date))
    } catch {
      if (generation === request.current) setMessage('Не удалось загрузить снятые предложения.')
    } finally {
      lock.current = false
      setBusy(false)
    }
  }
  const compare = async () => {
    if (!intent || lock.current || inflight.has(key)) return
    lock.current = true
    setBusy(true)
    setComparison('')
    setMessage('')
    try {
      const [response, withdrawn] = await Promise.all([
        apiClient.get('/api/client/v1/trading/search', { params: { date: intent.date } }),
        loadWithdrawn(intent.date),
      ])
      const active = decodeApiResponse(
        response,
        (data) => z.object({ results: z.array(cardSchema) }).parse(data).results,
      )
      const a = active.find((item) => item.term_id === intent!.termId)
      const w = withdrawn.find((item) => item.term_id === intent!.termId)
      if (!!a === !!w) {
        setMessage('Состояние предложения не установлено. Повтор заблокирован.')
        return
      }
      setComparison(
        a
          ? `Сейчас активно: ${a.company}.`
          : `Сейчас снято: ${w!.company}. ${w!.reopenable ? 'Восстановление доступно.' : 'Заменено; восстановление недоступно.'}`,
      )
    } catch {
      setMessage('Не удалось сверить оба списка. Повтор заблокирован.')
    } finally {
      lock.current = false
      setBusy(false)
    }
  }
  const submit = async (event: FormEvent) => {
    event.preventDefault()
    if (lock.current || raw || inflight.has(key)) return
    const target = selected ?? choice
    if (!target || !reason.trim() || reason.length > 1000) {
      setMessage('Укажите причину до 1000 символов.')
      return
    }
    const action = selected ? 'withdraw' : 'reopen'
    if (choice && !selected && !choice.reopenable) return
    const draftKey = cardDraftKey(owner, target.date, target.term_id)
    const textKey = publicTextKey(owner, target.date, target.term_id)
    const upload = uploadKey(owner, target.date, target.term_id)
    if (
      action === 'withdraw' &&
      (hasCardDraft(draftKey) ||
        [textKey, upload, uploadShareKey(upload)].some((name) => sessionStorage.getItem(name)) ||
        hasDocumentWork(upload))
    ) {
      setMessage('Сначала сохраните или отмените изменения карточки и завершите действия с файлами.')
      return
    }
    const revisions = selected
      ? z
          .object({
            public_text: z.object({ revision: z.number().int().nullable() }),
            client_comment: z.object({ revision: z.number().int().nullable() }),
            operator_review: z.object({ revision: z.number().int().nullable() }),
          })
          .safeParse(selected)
      : null
    if ((selected && !revisions?.success) || typeof target.version !== 'string' || !target.version) {
      setMessage('Версия или ревизии карточки недоступны. Обновите список.')
      return
    }
    const snapshot = {
      termId: target.term_id,
      company: target.company,
      date: target.date,
      action,
      reason: reason.trim(),
      version: target.version,
      confirmed: false,
    }
    const payload = {
      date: snapshot.date,
      version: snapshot.version,
      action,
      reason: snapshot.reason,
      public_revision: revisions?.success ? revisions.data.public_text.revision : null,
      comment_revision: revisions?.success ? revisions.data.client_comment.revision : null,
      review_revision: revisions?.success ? revisions.data.operator_review.revision : null,
    }
    sessionStorage.setItem(key, JSON.stringify(snapshot))
    setRaw(JSON.stringify(snapshot))
    inflight.add(key)
    announce()
    lock.current = true
    setBusy(true)
    setMessage('')
    try {
      const response = await apiClient.post(`/api/client/v1/trading/terms/${snapshot.termId}/lifecycle`, payload, {
        skipAuthRefresh: true,
      })
      const result = decodeApiResponse(response, (data) =>
        z.object({ term_id: z.number().int().positive(), active: z.boolean() }).parse(data),
      )
      if (result.term_id !== snapshot.termId || result.active !== (action === 'reopen'))
        throw new Error('invalid result')
      sessionStorage.setItem(key, JSON.stringify({ ...snapshot, confirmed: true }))
      announce()
      if (alive.current) {
        setMessage('Ответ получен. Сверьте актуальное состояние.')
        onUpdated()
      }
    } catch {
      if (alive.current) setMessage('Результат не подтверждён или запрос отклонён. Сверьте оба списка.')
    } finally {
      inflight.delete(key)
      announce()
      lock.current = false
      if (alive.current) setBusy(false)
    }
  }
  return (
    <section>
      <button
        type="button"
        disabled={busy}
        onClick={() => {
          void showWithdrawn()
        }}
      >
        Снятые предложения
      </button>
      {open && (
        <section className="withdrawn-dialog">
          <button
            type="button"
            className="withdrawn-close"
            aria-label="Закрыть список снятых предложений"
            onClick={() => setOpen(false)}
          >
            Закрыть
          </button>
          <div className="eyebrow">Предложения</div>
          <h2>Снятые предложения за {date}</h2>
          {items &&
            (items.length ? (
              <ul>
                {items.map((item) => (
                  <li key={item.term_id}>
                    {item.company} · ИНН {item.inn ?? 'не указан'} · {item.source_chat}{' '}
                    {item.reopenable ? (
                      <button
                        type="button"
                        disabled={busy || !!raw}
                        onClick={() => {
                          setChoice(item)
                          onClear()
                          setReason('')
                          setMessage('')
                        }}
                      >
                        Восстановить
                      </button>
                    ) : (
                      <span>Заменено; восстановление недоступно.</span>
                    )}
                  </li>
                ))}
              </ul>
            ) : (
              <p>За выбранную дату снятых предложений нет.</p>
            ))}
        </section>
      )}
      {(selected || choice) && !raw && (
        <form
          className="lifecycle-form"
          onSubmit={(event) => {
            void submit(event)
          }}
        >
          <p>
            {selected ? 'Снять' : 'Восстановить'}: {(selected ?? choice)?.company}
          </p>
          <label>
            Причина
            <textarea maxLength={1000} value={reason} onChange={(e) => setReason(e.target.value)} />
          </label>
          <button type="submit" disabled={busy}>
            {selected ? 'Подтвердить снятие' : 'Подтвердить восстановление'}
          </button>
          <button
            type="button"
            onClick={() => {
              onClear()
              setChoice(null)
              setReason('')
              setMessage('')
            }}
          >
            Отмена
          </button>
        </form>
      )}
      {raw && (
        <section role="status">
          <p>
            {intent
              ? `${intent.confirmed ? 'Ответ получен' : 'Результат неизвестен или отклонён'}: ${intent.action === 'withdraw' ? 'снятие' : 'восстановление'} ${intent.company}, ${intent.date}. Причина: ${intent.reason}.`
              : 'Сведения о попытке повреждены; повтор заблокирован.'}
          </p>
          <button
            type="button"
            disabled={busy || inflight.has(key) || !intent}
            onClick={() => {
              void compare()
            }}
          >
            Сверить активные и снятые
          </button>
          {comparison && (
            <>
              <p>{comparison}</p>
              <p>Состояние не доказывает, кто выполнил операцию; проверьте историю и черновики.</p>
              <button
                type="button"
                disabled={busy}
                onClick={() => {
                  sessionStorage.removeItem(key)
                  setRaw(null)
                  announce()
                  setComparison('')
                  setChoice(null)
                  setReason('')
                  onClear()
                  onUpdated()
                }}
              >
                Сверил состояние и продолжить
              </button>
            </>
          )}
        </section>
      )}
      {message && <p role="status">{message}</p>}
    </section>
  )
}
