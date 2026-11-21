import { useEffect, useRef, useState, type FormEvent } from 'react'
import { z } from 'zod'
import { apiClient } from '@/core/api/apiClient'
import { decodeApiResponse, type ApiError } from '@/core/api/errors'
import { confirmDraftKey, confirmKey } from './storageKeys'

const blockSchema = z.object({
  id: z.number().int().positive(),
  version: z.string().min(1),
  stale: z.boolean(),
  chat_id: z.number().int().positive(),
  date: z.string(),
  task_ids: z.array(z.number().int().positive()),
  items: z.array(z.object({ id: z.number().int().positive(), company: z.string() }).passthrough()),
  documents: z.array(z.object({ id: z.number().int().positive() }).passthrough()),
  document_candidates: z.array(
    z.object({ id: z.number().int().positive(), name: z.string(), ready: z.boolean() }).passthrough(),
  ),
})
type Block = z.infer<typeof blockSchema>
const payloadSchema = z.object({
  task_ids: z.array(z.number().int().positive()),
  document_ids: z.array(z.number().int().positive()),
  operation_id: z.string(),
  actual_text: z.string().nullable(),
  actual_time: z.string().nullable(),
  actual_document_confirmed: z.boolean(),
  actual_document_reason: z.string().nullable(),
  repeat: z.boolean(),
  stale_send_confirmed: z.boolean(),
  version: z.string(),
})
const draftSchema = z.object({
  tasks: z.array(z.number().int().positive()),
  documents: z.array(z.number().int().positive()),
  actualText: z.string(),
  actualTime: z.string(),
  exception: z.boolean(),
  exceptionReason: z.string(),
  repeat: z.boolean(),
  staleConfirmed: z.boolean(),
})
const pendingSchema = z.object({
  payload: payloadSchema,
  confirmed: z.boolean(),
  sendIds: z.array(z.number().int().positive()),
  warning: z.string().nullable(),
  ambiguous: z.boolean().optional(),
  rejected: z.boolean().optional(),
})
const eventName = 'trading-confirm-state'
const running = new Set<string>()
export function TransferConfirmation({
  owner,
  block,
  onDone,
  repeatMode = false,
}: {
  owner: string
  block: unknown
  onDone: () => void
  repeatMode?: boolean
}) {
  const parsed = blockSchema.safeParse(block)
  if (!parsed.success) return <p>Для фиксации не хватает данных блока. Обновите его.</p>
  return (
    <Confirmation
      key={`${owner}:${parsed.data.id}`}
      owner={owner}
      block={parsed.data}
      onDone={onDone}
      repeatMode={repeatMode}
    />
  )
}
function Confirmation({
  owner,
  block,
  onDone,
  repeatMode,
}: {
  owner: string
  block: Block
  onDone: () => void
  repeatMode: boolean
}) {
  const key = confirmKey(owner, block.id)
  const draftKey = confirmDraftKey(key)
  const saved = (() => {
    try {
      return draftSchema.safeParse(JSON.parse(sessionStorage.getItem(draftKey) ?? 'null'))
    } catch {
      return draftSchema.safeParse(null)
    }
  })()
  const [current, setCurrent] = useState(block)
  const [reviewed, setReviewed] = useState(false)
  const [history, setHistory] = useState<
    Array<{
      id: number
      block_id: number
      term_id: number | null
      document_id: number | null
      actual_text: string | null
      actual_time: string | null
      corrections: Array<{ id: number; reason: string; cancels: boolean | number }>
    }>
  >([])
  const [raw, setRaw] = useState(() => sessionStorage.getItem(key))
  const [tasks, setTasks] = useState<number[]>(saved.success ? saved.data.tasks : repeatMode ? [] : block.task_ids)
  const [documents, setDocuments] = useState<number[]>(saved.success ? saved.data.documents : [])
  const [actualText, setActualText] = useState(saved.success ? saved.data.actualText : '')
  const [actualTime, setActualTime] = useState(saved.success ? saved.data.actualTime : '')
  const [exception, setException] = useState(saved.success ? saved.data.exception : false)
  const [exceptionReason, setExceptionReason] = useState(saved.success ? saved.data.exceptionReason : '')
  const [repeat, setRepeat] = useState(saved.success ? saved.data.repeat : false)
  const [staleConfirmed, setStaleConfirmed] = useState(saved.success ? saved.data.staleConfirmed : false)
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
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
  const initial = useRef(true)
  useEffect(() => {
    if (initial.current) {
      initial.current = false
      return
    }
    if (!raw)
      sessionStorage.setItem(
        draftKey,
        JSON.stringify({
          tasks,
          documents,
          actualText,
          actualTime,
          exception,
          exceptionReason,
          repeat,
          staleConfirmed,
        }),
      )
  }, [tasks, documents, actualText, actualTime, exception, exceptionReason, repeat, staleConfirmed, draftKey, raw])
  let pending: z.infer<typeof pendingSchema> | null = null
  try {
    if (raw) pending = pendingSchema.parse(JSON.parse(raw))
  } catch {
    /* damaged snapshot blocks new writes */
  }
  const announce = () => window.dispatchEvent(new CustomEvent(eventName, { detail: key }))
  const candidate = new Map(current.document_candidates.map((doc) => [doc.id, doc]))
  const included = new Set(current.documents.map((doc) => doc.id))
  const exceptional = documents.some((id) => !candidate.get(id)?.ready || !included.has(id))
  const submit = async (event: FormEvent) => {
    event.preventDefault()
    if (lock.current || running.has(key) || pending?.confirmed || (raw && !pending)) return
    let payload = pending?.payload
    if (!payload) {
      if (tasks.some((id) => !current.task_ids.includes(id)) || documents.some((id) => !candidate.has(id))) {
        setMessage('Состав блока изменился. Сверьте выбранные позиции и файлы.')
        return
      }
      if (!tasks.length && !documents.length) {
        setMessage('Выберите фактически переданные позиции или файлы.')
        return
      }
      if (exceptional && (!exception || !exceptionReason.trim())) {
        setMessage('Подтвердите передачу нового или непроверенного файла и укажите причину.')
        return
      }
      if (repeatMode && !repeat) {
        setMessage('Подтвердите отдельную повторную фактическую передачу.')
        return
      }
      if (current.stale && !staleConfirmed) {
        setMessage('Подтвердите фактическую передачу устаревшего блока.')
        return
      }
      payload = {
        task_ids: tasks,
        document_ids: documents,
        operation_id: crypto.randomUUID(),
        actual_text: actualText || null,
        actual_time: actualTime.trim() || null,
        actual_document_confirmed: exceptional && exception,
        actual_document_reason: exceptional ? exceptionReason.trim() : null,
        repeat,
        stale_send_confirmed: staleConfirmed,
        version: current.version,
      }
      const snapshot = { payload, confirmed: false, sendIds: [], warning: null, ambiguous: false, rejected: false }
      sessionStorage.setItem(key, JSON.stringify(snapshot))
      setRaw(JSON.stringify(snapshot))
      announce()
    }
    lock.current = true
    running.add(key)
    setBusy(true)
    setMessage('')
    try {
      const response = await apiClient.post(`/api/client/v1/trading/blocks/${block.id}/send`, payload, {
        skipAuthRefresh: true,
      })
      const result = decodeApiResponse(response, (data) =>
        z
          .object({
            id: z.number().int().positive(),
            send_ids: z.array(z.number().int().positive()).min(1),
            warning: z.string().nullable(),
          })
          .parse(data),
      )
      if (
        result.send_ids.length !== payload.task_ids.length + payload.document_ids.length ||
        result.id !== result.send_ids[0] ||
        new Set(result.send_ids).size !== result.send_ids.length
      )
        throw new Error('invalid result')
      sessionStorage.setItem(
        key,
        JSON.stringify({
          payload,
          confirmed: true,
          sendIds: result.send_ids,
          warning: result.warning,
          ambiguous: pending?.ambiguous ?? false,
          rejected: false,
        }),
      )
      announce()
      if (alive.current) {
        setMessage('Фактическая передача записана. Непереданные позиции остаются в очереди.')
        onDone()
      }
    } catch (caught) {
      const rejected = (caught as ApiError).status === 409
      sessionStorage.setItem(
        key,
        JSON.stringify({
          payload,
          confirmed: false,
          sendIds: [],
          warning: null,
          ambiguous: (pending?.ambiguous ?? false) || !rejected,
          rejected,
        }),
      )
      announce()
      if (alive.current)
        setMessage(
          rejected
            ? 'Запись отклонена. Сверьте блок и историю перед исправлением.'
            : 'Результат записи неизвестен. Повтор использует те же данные и идентификатор операции.',
        )
    } finally {
      running.delete(key)
      announce()
      lock.current = false
      if (alive.current) setBusy(false)
    }
  }
  const compare = async () => {
    if (!pending || lock.current || running.has(key)) return
    lock.current = true
    setBusy(true)
    setReviewed(false)
    setMessage('')
    try {
      const [blockResponse, historyResponse] = await Promise.all([
        apiClient.get(`/api/client/v1/trading/blocks/${block.id}`),
        apiClient.get('/api/client/v1/trading/history'),
      ])
      const next = decodeApiResponse(blockResponse, (data) => blockSchema.parse(data))
      const facts = decodeApiResponse(
        historyResponse,
        (data) =>
          z
            .object({
              sends: z.array(
                z.object({
                  id: z.number().int().positive(),
                  block_id: z.number().int().positive(),
                  actual_text: z.string().nullable(),
                  actual_time: z.string().nullable(),
                  term_id: z.number().int().positive().nullable(),
                  document_id: z.number().int().positive().nullable(),
                  corrections: z.array(
                    z.object({
                      id: z.number().int().positive(),
                      reason: z.string(),
                      cancels: z.union([z.boolean(), z.number()]),
                    }),
                  ),
                }),
              ),
            })
            .parse(data).sends,
      )
      if (next.id !== block.id || next.chat_id !== block.chat_id || next.date !== block.date)
        throw new Error('invalid block')
      if (alive.current) {
        setCurrent(next)
        setHistory(facts.filter((fact) => fact.block_id === block.id))
        setReviewed(true)
        setMessage('Сверьте блок и историю. Совпадение не доказывает исход операции.')
      }
    } catch {
      if (alive.current) setMessage('Не удалось сверить блок и историю; снимок сохранён.')
    } finally {
      lock.current = false
      if (alive.current) setBusy(false)
    }
  }
  return (
    <section>
      <h4>Зафиксировать фактическую передачу</h4>
      <p>
        Отмечайте только то, что человек действительно передал. Подготовка или копирование не подтверждают отправку.
      </p>
      {pending && (
        <p>
          Выбрано позиций: {pending.payload.task_ids.join(', ') || 'нет'}; файлов:{' '}
          {pending.payload.document_ids.join(', ') || 'нет'}. Фактический текст:{' '}
          {pending.payload.actual_text ?? 'неизвестен'}; время: {pending.payload.actual_time ?? 'неизвестно'}.
        </p>
      )}
      {raw && (
        <p role="status">
          {pending
            ? pending.confirmed
              ? `Записаны факты № ${pending.sendIds.join(', ')}.${pending.warning ? ` ${pending.warning}` : ''}`
              : 'Исход неизвестен или запрос отклонён. Данные заблокированы для безопасного повтора.'
            : 'Снимок повреждён; повтор заблокирован.'}
        </p>
      )}
      <form
        onSubmit={(event) => {
          void submit(event)
        }}
      >
        <fieldset disabled={busy || !!raw}>
          <legend>Что фактически передано</legend>
          {current.items.map((item) => (
            <label key={item.id}>
              <input
                type="checkbox"
                checked={tasks.includes(item.id)}
                onChange={(event) =>
                  setTasks(event.target.checked ? [...tasks, item.id] : tasks.filter((id) => id !== item.id))
                }
              />{' '}
              {item.company}
            </label>
          ))}
          {current.document_candidates.map((doc) => (
            <label key={doc.id}>
              <input
                type="checkbox"
                checked={documents.includes(doc.id)}
                onChange={(event) =>
                  setDocuments(event.target.checked ? [...documents, doc.id] : documents.filter((id) => id !== doc.id))
                }
              />{' '}
              {doc.name}
              {!doc.ready || !included.has(doc.id) ? ' · новый или непроверенный файл' : ''}
            </label>
          ))}
          {exceptional && (
            <>
              <label>
                <input type="checkbox" checked={exception} onChange={(event) => setException(event.target.checked)} />{' '}
                Подтверждаю фактическую передачу нового или непроверенного файла
              </label>
              <label>
                Основание передачи файла
                <textarea value={exceptionReason} onChange={(event) => setExceptionReason(event.target.value)} />
              </label>
            </>
          )}
          {current.stale && (
            <label>
              <input
                type="checkbox"
                checked={staleConfirmed}
                onChange={(event) => setStaleConfirmed(event.target.checked)}
              />{' '}
              Подтверждаю передачу устаревшего блока
            </label>
          )}
          <label>
            <input type="checkbox" checked={repeat} onChange={(event) => setRepeat(event.target.checked)} /> Подтверждаю
            отдельную повторную фактическую передачу
          </label>
          <label>
            Фактический текст, если известен
            <textarea value={actualText} onChange={(event) => setActualText(event.target.value)} />
          </label>
          <label>
            Фактическое время, если известно
            <input value={actualTime} onChange={(event) => setActualTime(event.target.value)} />
          </label>
        </fieldset>
        {!pending?.confirmed && (
          <button type="submit" disabled={busy || (!!raw && !pending)}>
            {pending ? 'Повторить запись с прежними данными' : 'Записать факт передачи'}
          </button>
        )}
      </form>
      {pending && !pending.confirmed && (
        <>
          <button
            type="button"
            disabled={busy}
            onClick={() => {
              void compare()
            }}
          >
            Сверить блок и историю передачи
          </button>
          {reviewed && (
            <>
              <p>
                Факты блока:{' '}
                {history.length
                  ? history
                      .map(
                        (fact) =>
                          `№ ${fact.id}, ${fact.term_id ? `вариант ${fact.term_id}` : `документ ${fact.document_id ?? 'неизвестен'}`}, время ${fact.actual_time ?? 'неизвестно'}, текст ${fact.actual_text ?? 'неизвестен'}, исправления: ${fact.corrections.length ? fact.corrections.map((entry) => `№ ${entry.id}: ${entry.cancels ? 'отменено' : 'факт сохранён'}, ${entry.reason}`).join(', ') : 'нет'}`,
                      )
                      .join('; ')
                  : 'не найдены'}
                .
              </p>
              <p>
                {pending.ambiguous
                  ? 'Ранее был неизвестный исход: запись могла состояться; новый ключ может создать повторный факт.'
                  : 'Сервер отклонил запрос; проверьте изменения перед новой попыткой.'}
              </p>
              <button
                type="button"
                disabled={busy}
                onClick={() => {
                  const p = pending.payload
                  setTasks(p.task_ids)
                  setDocuments(p.document_ids)
                  setActualText(p.actual_text ?? '')
                  setActualTime(p.actual_time ?? '')
                  setException(p.actual_document_confirmed)
                  setExceptionReason(p.actual_document_reason ?? '')
                  setRepeat(p.repeat)
                  setStaleConfirmed(p.stale_send_confirmed)
                  sessionStorage.setItem(
                    draftKey,
                    JSON.stringify({
                      tasks: p.task_ids,
                      documents: p.document_ids,
                      actualText: p.actual_text ?? '',
                      actualTime: p.actual_time ?? '',
                      exception: p.actual_document_confirmed,
                      exceptionReason: p.actual_document_reason ?? '',
                      repeat: p.repeat,
                      staleConfirmed: p.stale_send_confirmed,
                    }),
                  )
                  sessionStorage.removeItem(key)
                  setRaw(null)
                  announce()
                  setReviewed(false)
                  setMessage('Снимок завершён. Проверьте ввод перед отдельной новой записью.')
                }}
              >
                Сверил историю и изменить ввод
              </button>
            </>
          )}
        </>
      )}
      {pending?.confirmed && (
        <button
          type="button"
          disabled={busy}
          onClick={() => {
            sessionStorage.removeItem(key)
            sessionStorage.removeItem(draftKey)
            initial.current = true
            setRaw(null)
            announce()
            setMessage('Запись подтверждена.')
            onDone()
          }}
        >
          Закрыть результат записи
        </button>
      )}
      {message && <p role="status">{message}</p>}
    </section>
  )
}
