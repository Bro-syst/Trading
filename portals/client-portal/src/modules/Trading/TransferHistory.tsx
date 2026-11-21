import { useEffect, useRef, useState, type FormEvent } from 'react'
import { z } from 'zod'
import { apiClient } from '@/core/api/apiClient'
import { decodeApiResponse } from '@/core/api/errors'
import { confirmKey, correctionDraftKey, correctionKey, repeatBlockKey } from './storageKeys'
import { TransferConfirmation } from './TransferConfirmation'
const correctionSchema = z.object({
  id: z.number().int().positive(),
  send_id: z.number().int().positive(),
  reason: z.string(),
  cancels: z.union([z.boolean(), z.number()]),
  recorded_at: z.string(),
})
const sendSchema = z.object({
  id: z.number().int().positive(),
  block_id: z.number().int().positive(),
  term_id: z.number().int().positive().nullable(),
  document_id: z.number().int().positive().nullable(),
  actual_text: z.string().nullable(),
  actual_time: z.string().nullable(),
  recorded_at: z.string(),
  corrections: z.array(correctionSchema),
})
const historySchema = z.object({ sends: z.array(sendSchema) })
type Send = z.infer<typeof sendSchema>
const pendingSchema = z.object({
  sendId: z.number().int().positive(),
  reason: z.string().min(1),
  cancels: z.boolean(),
  before: z.array(z.number().int().positive()),
  correctionId: z.number().int().positive().nullable(),
})
const running = new Set<string>()
const eventName = 'trading-correction-state'
export function TransferHistory({
  owner,
  autoOpen = false,
  active = true,
}: {
  owner: string
  autoOpen?: boolean
  active?: boolean
}) {
  return <History key={owner} owner={owner} autoOpen={autoOpen} active={active} />
}
function History({ owner, autoOpen, active }: { owner: string; autoOpen: boolean; active: boolean }) {
  const key = correctionKey(owner)
  const [repeatBlock, setRepeatBlock] = useState<unknown>(null)
  const [repeatId, setRepeatId] = useState(() => sessionStorage.getItem(repeatBlockKey(owner)) ?? '')
  const [, repeatUpdate] = useState(0)
  const [raw, setRaw] = useState(() => sessionStorage.getItem(key))
  const [open, setOpen] = useState(false)
  const [sends, setSends] = useState<Send[] | null>(null)
  const [choice, setChoice] = useState<Send | null>(null)
  const [reason, setReason] = useState('')
  const [cancels, setCancels] = useState(false)
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  const [compared, setCompared] = useState(false)
  const lock = useRef(false)
  const alive = useRef(true)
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
  const draftKey = choice ? correctionDraftKey(key, choice.id) : ''
  useEffect(() => {
    if (choice && !raw && draftKey) sessionStorage.setItem(draftKey, JSON.stringify({ reason, cancels }))
  }, [choice, raw, draftKey, reason, cancels])
  useEffect(() => {
    const listener = () => repeatUpdate((value) => value + 1)
    window.addEventListener('trading-confirm-state', listener)
    return () => window.removeEventListener('trading-confirm-state', listener)
  }, [])
  let pending: z.infer<typeof pendingSchema> | null = null
  try {
    if (raw) pending = pendingSchema.parse(JSON.parse(raw))
  } catch {
    /* fail closed */
  }
  const historyContext = useRef({ active, epoch: 0 })
  if (historyContext.current.active !== active)
    historyContext.current = { active, epoch: historyContext.current.epoch + 1 }
  const reloadRequested = useRef(false)
  const initialLoad = useRef<() => Promise<void>>(async () => {})
  const drainReload = () => {
    if (reloadRequested.current && alive.current && historyContext.current.active) {
      reloadRequested.current = false
      void initialLoad.current()
    }
  }
  const announce = () => window.dispatchEvent(new CustomEvent(eventName, { detail: key }))
  const load = async () => {
    if (lock.current || running.has(key)) {
      if (autoOpen && active) reloadRequested.current = true
      return
    }
    const epoch = historyContext.current.epoch
    lock.current = true
    setBusy(true)
    setCompared(false)
    setMessage('')
    setOpen(true)
    try {
      const response = await apiClient.get('/api/client/v1/trading/history')
      const result = decodeApiResponse(response, (data) => historySchema.parse(data))
      if (!alive.current || (autoOpen && (epoch !== historyContext.current.epoch || !historyContext.current.active)))
        return
      setSends(result.sends)
      if (pending) {
        if (!result.sends.some((send) => send.id === pending!.sendId)) {
          setMessage('Исходная запись не найдена; сверка невозможна.')
          return
        }
        setCompared(true)
        setMessage('Сверьте исправления исходной записи. Совпадающие данные не доказывают исход попытки.')
      }
    } catch {
      if (alive.current && (!autoOpen || (epoch === historyContext.current.epoch && historyContext.current.active)))
        setMessage('Не удалось загрузить историю. Повтор изменения заблокирован до сверки.')
    } finally {
      lock.current = false
      if (alive.current) setBusy(false)
      drainReload()
    }
  }
  initialLoad.current = load
  useEffect(() => {
    if (autoOpen && active) void initialLoad.current()
  }, [autoOpen, active])
  const openRepeat = async (id: number) => {
    if (lock.current || raw) return
    if (repeatId && Number(repeatId) !== id && sessionStorage.getItem(confirmKey(owner, repeatId))) {
      setMessage('Сначала завершите или сверьте незавершённую запись повторной передачи.')
      return
    }
    lock.current = true
    setBusy(true)
    setMessage('')
    setRepeatBlock(null)
    try {
      const response = await apiClient.get(`/api/client/v1/trading/blocks/${id}`)
      const result = decodeApiResponse(response, (data) =>
        z.object({ id: z.number().int().positive() }).passthrough().parse(data),
      )
      if (result.id !== id) throw new Error('different block')
      sessionStorage.setItem(repeatBlockKey(owner), String(id))
      if (alive.current) {
        setRepeatId(String(id))
        setRepeatBlock(result)
      }
    } catch {
      if (alive.current) setMessage('Не удалось загрузить блок для повтора.')
    } finally {
      lock.current = false
      if (alive.current) setBusy(false)
      drainReload()
    }
  }
  const submit = async (event: FormEvent) => {
    event.preventDefault()
    if (!choice || raw || lock.current || running.has(key)) return
    if (!reason.trim()) {
      setMessage('Укажите причину исправления.')
      return
    }
    const snapshot = {
      sendId: choice.id,
      reason: reason.trim(),
      cancels,
      before: choice.corrections.map((item) => item.id),
      correctionId: null,
    }
    sessionStorage.setItem(key, JSON.stringify(snapshot))
    setRaw(JSON.stringify(snapshot))
    running.add(key)
    announce()
    lock.current = true
    setBusy(true)
    setMessage('')
    try {
      const response = await apiClient.post(
        '/api/client/v1/trading/correction',
        { send_id: snapshot.sendId, reason: snapshot.reason, cancels: snapshot.cancels },
        { skipAuthRefresh: true },
      )
      const result = decodeApiResponse(response, (data) =>
        z.object({ correction_id: z.number().int().positive() }).parse(data),
      )
      sessionStorage.setItem(key, JSON.stringify({ ...snapshot, correctionId: result.correction_id }))
      announce()
      if (alive.current) setMessage('Исправление записано; обновите и сверьте историю.')
    } catch {
      if (alive.current) setMessage('Результат исправления не подтверждён или отклонён; обновите и сверьте историю.')
    } finally {
      running.delete(key)
      announce()
      lock.current = false
      if (alive.current) setBusy(false)
      drainReload()
    }
  }
  return (
    <section className="history-panel">
      <div className="eyebrow">Журнал событий</div>
      <h3>История передач</h3>
      <button
        type="button"
        disabled={busy || running.has(key)}
        onClick={() => {
          void load()
        }}
      >
        {open ? 'Обновить историю' : 'Открыть историю'}
      </button>
      {raw && (
        <p role="status">
          {pending
            ? `Попытка исправления записи № ${pending.sendId}: ${pending.reason}; ${pending.cancels ? 'отмена факта' : 'факт сохранён'}. ${pending.correctionId ? `Ответ: исправление № ${pending.correctionId}.` : 'Исход неизвестен или отклонён.'}`
            : 'Снимок исправления повреждён; повтор заблокирован.'}
        </p>
      )}
      {open &&
        sends &&
        (sends.length ? (
          <ul>
            {sends.map((send) => (
              <li key={send.id}>
                <p>
                  Запись № {send.id} · блок № {send.block_id} ·{' '}
                  {send.term_id ? `вариант № ${send.term_id}` : `документ № ${send.document_id ?? 'не указан'}`} ·
                  зарегистрировано {send.recorded_at}
                </p>
                <p>
                  Фактическое время: {send.actual_time ?? 'неизвестно'} · фактический текст:{' '}
                  {send.actual_text ?? 'неизвестен'}
                </p>
                {send.corrections.map((item) => (
                  <p key={item.id}>
                    Исправление № {item.id}: {item.cancels ? 'отметка отменена' : 'факт сохранён'} · {item.reason} ·{' '}
                    {item.recorded_at}
                  </p>
                ))}
                <button
                  type="button"
                  disabled={
                    busy ||
                    !!raw ||
                    (!!repeatId &&
                      Number(repeatId) !== send.block_id &&
                      !!sessionStorage.getItem(confirmKey(owner, repeatId)))
                  }
                  onClick={() => {
                    void openRepeat(send.block_id)
                  }}
                >
                  Записать повторную передачу блока № {send.block_id}
                </button>
                <button
                  type="button"
                  disabled={busy || !!raw}
                  onClick={() => {
                    let saved: { reason?: unknown; cancels?: unknown } = {}
                    try {
                      saved = JSON.parse(sessionStorage.getItem(correctionDraftKey(key, send.id)) ?? '{}')
                    } catch {
                      /* keep empty */
                    }
                    setChoice(send)
                    setReason(typeof saved.reason === 'string' ? saved.reason : '')
                    setCancels(saved.cancels === true)
                    setMessage('')
                  }}
                >
                  Исправить запись № {send.id}
                </button>
              </li>
            ))}
          </ul>
        ) : (
          <p>Фактических передач пока нет.</p>
        ))}
      {repeatId && !repeatBlock && (
        <button
          type="button"
          disabled={busy || !!raw}
          onClick={() => {
            void openRepeat(Number(repeatId))
          }}
        >
          Продолжить повтор блока № {repeatId}
        </button>
      )}
      {Boolean(repeatBlock) && (
        <section>
          <p>Это отдельная физическая передача; повтор запроса не является повторной отправкой.</p>
          <TransferConfirmation
            owner={owner}
            block={repeatBlock}
            repeatMode
            onDone={() => setMessage('Сверьте историю и состояние блока.')}
          />
          <button
            type="button"
            disabled={!!sessionStorage.getItem(confirmKey(owner, repeatId))}
            onClick={() => {
              if (sessionStorage.getItem(confirmKey(owner, repeatId))) return
              sessionStorage.removeItem(repeatBlockKey(owner))
              setRepeatId('')
              setRepeatBlock(null)
            }}
          >
            Закрыть повтор
          </button>
        </section>
      )}
      {choice && !raw && (
        <form
          className="history-correction"
          onSubmit={(event) => {
            void submit(event)
          }}
        >
          <p>Исправить запись № {choice.id}. Первоначальная запись сохранится.</p>
          <label>
            Причина исправления
            <textarea value={reason} onChange={(event) => setReason(event.target.value)} />
          </label>
          <label>
            <input type="checkbox" checked={cancels} onChange={(event) => setCancels(event.target.checked)} /> Отметка
            была ошибочной: фактической отправки не было
          </label>
          <button type="submit" disabled={busy}>
            Сохранить исправление
          </button>
          <button type="button" onClick={() => setChoice(null)}>
            Отмена
          </button>
        </form>
      )}
      {pending && compared && (
        <>
          <p>Сверьте историю вручную; по совпадению причины нельзя установить, была ли выполнена именно эта попытка.</p>
          <button
            type="button"
            disabled={busy}
            onClick={() => {
              sessionStorage.removeItem(key)
              sessionStorage.removeItem(correctionDraftKey(key, pending.sendId))
              setRaw(null)
              announce()
              setChoice(null)
              setReason('')
              setCompared(false)
              setMessage('Сверка завершена; новая правка требует отдельного решения.')
            }}
          >
            Сверил историю и завершить попытку
          </button>
        </>
      )}
      {message && <p role="status">{message}</p>}
    </section>
  )
}
