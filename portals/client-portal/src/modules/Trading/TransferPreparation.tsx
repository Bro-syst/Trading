import { useEffect, useRef, useState, type ReactNode } from 'react'
import { z } from 'zod'
import { apiClient } from '@/core/api/apiClient'
import { decodeApiResponse } from '@/core/api/errors'
import {
  commonTextKey,
  confirmKey,
  prepareKey,
  prepareRefreshKey,
  prepareTextKey,
  prepareUnresolvedKey,
  textContextKey,
  textOtherKey,
} from './storageKeys'
import { cardSchema } from './tradingSchema'
import { TransferConfirmation } from './TransferConfirmation'
import { TransferHistory } from './TransferHistory'

const taskSchema = z
  .object({
    id: z.number().int().positive(),
    term_id: z.number().int().positive(),
    company: z.string(),
    status: z.string(),
    version: z.string().min(1),
  })
  .passthrough()
type Task = z.infer<typeof taskSchema>
const intentSchema = z.object({
  payload: z.object({
    chat_id: z.number().int().positive(),
    date: z.string(),
    task_ids: z.array(z.number().int().positive()).min(1),
    versions: z.record(z.string()),
  }),
  blockId: z.number().int().positive().nullable(),
  manualId: z.boolean().optional(),
})
type Intent = z.infer<typeof intentSchema>
const blockSchema = z
  .object({
    id: z.number().int().positive(),
    chat_id: z.number().int().positive(),
    date: z.string(),
    version: z.string().min(1),
    stale: z.boolean(),
    text: z.string(),
    task_ids: z.array(z.number().int().positive()),
    items: z.array(z.object({ id: z.number().int().positive(), version: z.string() }).passthrough()),
    documents: z.array(z.object({ id: z.number().int().positive(), name: z.string() }).passthrough()),
    warnings: z.array(z.object({ term_id: z.number(), reason: z.string() })),
  })
  .passthrough()
type Block = z.infer<typeof blockSchema>
const previewSchema = z.object({
  text: z.string(),
  term_ids: z.array(z.number().int().positive()),
  warnings: z.array(z.object({ term_id: z.number(), reason: z.string() })),
})
function readOtherDrafts(key: string): Record<string, string> {
  try {
    const value = JSON.parse(sessionStorage.getItem(key) ?? '{}')
    return value && typeof value === 'object' && !Array.isArray(value) ? (value as Record<string, string>) : {}
  } catch {
    return {}
  }
}
const inflight = new Set<string>()
const eventName = 'trading-preparation-state'
export function TransferPreparation({
  owner,
  date,
  chatId,
  tasks,
  refreshQueue,
  handoff,
  renderTasks,
  showHistory = true,
}: {
  owner: string
  date: string
  chatId: number | null
  tasks: unknown[]
  refreshQueue: () => Promise<boolean>
  handoff?: Array<{ id: number; version: string }> | null
  renderTasks?: (selection: {
    checked: (id: number) => boolean
    disabled: (id: number) => boolean
    toggle: (id: number, checked: boolean) => void
  }) => ReactNode
  showHistory?: boolean
}) {
  return (
    <Preparation
      key={owner}
      owner={owner}
      date={date}
      chatId={chatId}
      tasks={tasks}
      refreshQueue={refreshQueue}
      handoff={handoff}
      renderTasks={renderTasks}
      showHistory={showHistory}
    />
  )
}
function Preparation({
  owner,
  date,
  chatId,
  tasks,
  refreshQueue,
  handoff,
  renderTasks,
  showHistory = true,
}: {
  owner: string
  date: string
  chatId: number | null
  tasks: unknown[]
  refreshQueue: () => Promise<boolean>
  handoff?: Array<{ id: number; version: string }> | null
  renderTasks?: (selection: {
    checked: (id: number) => boolean
    disabled: (id: number) => boolean
    toggle: (id: number, checked: boolean) => void
  }) => ReactNode
  showHistory?: boolean
}) {
  const key = prepareKey(owner)
  const refreshKey = prepareRefreshKey(key)
  const [needsRefresh, setNeedsRefresh] = useState(() => !!sessionStorage.getItem(refreshKey))
  const [raw, setRaw] = useState(() => sessionStorage.getItem(key))
  const [chosen, setChosen] = useState<Array<{ id: number; version: string }>>([])
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  const [block, setBlock] = useState<Block | null>(null)
  const [, refreshConfirmation] = useState(0)
  useEffect(() => {
    const listener = () => refreshConfirmation((x) => x + 1)
    window.addEventListener('trading-confirm-state', listener)
    return () => window.removeEventListener('trading-confirm-state', listener)
  }, [])
  const [blockInput, setBlockInput] = useState(() => {
    try {
      return String(JSON.parse(sessionStorage.getItem(key) ?? '{}').blockId ?? '')
    } catch {
      return ''
    }
  })
  const [preview, setPreview] = useState<z.infer<typeof previewSchema> | null>(null)
  const [text, setText] = useState('')
  const [previewPayload, setPreviewPayload] = useState<object | null>(null)
  const lock = useRef(false)
  const alive = useRef(true)
  const context = useRef('')
  context.current = JSON.stringify([date, chatId, chosen])
  const textKey = prepareTextKey(key)
  const [savedText, setSavedText] = useState(() => sessionStorage.getItem(textKey) ?? '')
  const [otherText, setOtherText] = useState(() => readOtherDrafts(textOtherKey(textKey)))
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
    setChosen([])
    setPreview(null)
    setBlock(null)
    setMessage('')
  }, [date, chatId])
  useEffect(() => {
    if (handoff) {
      setChosen(handoff)
      setPreview(null)
    }
  }, [handoff])
  let intent: Intent | null = null
  try {
    if (raw) intent = intentSchema.parse(JSON.parse(raw))
  } catch {
    /* повреждённый снимок блокирует повтор */
  }
  const eligible = tasks
    .map((item) => taskSchema.safeParse(item))
    .filter((result): result is z.SafeParseSuccess<Task> => result.success)
    .map((result) => result.data)
    .filter((item) => item.status === 'pending')
  const selected = chosen
    .map((saved) => eligible.find((item) => item.id === saved.id && item.version === saved.version))
    .filter((item): item is Task => !!item)
  const toggle = (id: number, checked: boolean) => {
    const item = eligible.find((entry) => entry.id === id)
    if (busy || raw || needsRefresh || (checked && !item)) return
    setChosen((previous) =>
      checked && item
        ? [...previous.filter((entry) => entry.id !== id), { id, version: item.version }]
        : previous.filter((entry) => entry.id !== id),
    )
    setPreview(null)
  }
  const announce = () => window.dispatchEvent(new CustomEvent(eventName, { detail: key }))
  const start = async () => {
    if (
      lock.current ||
      raw ||
      needsRefresh ||
      inflight.has(key) ||
      !chatId ||
      selected.length === 0 ||
      selected.length !== chosen.length
    )
      return
    const payload = {
      chat_id: chatId,
      date,
      task_ids: selected.map((item) => item.id),
      versions: Object.fromEntries(selected.map((item) => [String(item.id), item.version])),
    }
    const snapshot: Intent = { payload, blockId: null }
    sessionStorage.setItem(key, JSON.stringify(snapshot))
    setRaw(JSON.stringify(snapshot))
    inflight.add(key)
    announce()
    lock.current = true
    setBusy(true)
    setMessage('')
    setBlock(null)
    try {
      const response = await apiClient.post('/api/client/v1/trading/blocks', payload, { skipAuthRefresh: true })
      const result = decodeApiResponse(response, (data) =>
        z
          .object({
            id: z.number().int().positive(),
            version: z.string().min(1),
            text: z.string(),
            task_ids: z.array(z.number().int().positive()),
            stale: z.boolean(),
            warnings: z.array(z.unknown()),
          })
          .parse(data),
      )
      if (
        result.task_ids.length !== payload.task_ids.length ||
        result.task_ids.some((id, index) => id !== payload.task_ids[index])
      )
        throw new Error('invalid response')
      sessionStorage.setItem(key, JSON.stringify({ payload, blockId: result.id }))
      announce()
      if (alive.current) setMessage('Блок создан. Проверьте его актуальное состояние.')
    } catch {
      if (alive.current)
        setMessage('Результат подготовки не подтверждён. Блок мог быть создан; автоматический повтор запрещён.')
    } finally {
      inflight.delete(key)
      announce()
      lock.current = false
      if (alive.current) setBusy(false)
    }
  }
  const verify = async () => {
    if (!intent || lock.current || inflight.has(key)) return
    const before = context.current
    const id = intent.manualId || !intent.blockId ? Number(blockInput || intent.blockId) : intent.blockId
    if (!Number.isSafeInteger(id) || id <= 0) {
      setMessage('Укажите известный идентификатор блока.')
      return
    }
    if (!intent.blockId || intent.manualId) {
      const known = { ...intent, blockId: id, manualId: true }
      sessionStorage.setItem(key, JSON.stringify(known))
      setRaw(JSON.stringify(known))
      announce()
    }
    lock.current = true
    setBusy(true)
    setBlock(null)
    setMessage('')
    try {
      const response = await apiClient.get(`/api/client/v1/trading/blocks/${id}`)
      const found = decodeApiResponse(response, (data) => blockSchema.parse(data))
      if (!alive.current || before !== context.current || !sessionStorage.getItem(key)) return
      const p = intent.payload
      if (
        found.id !== id ||
        found.chat_id !== p.chat_id ||
        found.date !== p.date ||
        found.task_ids.length !== p.task_ids.length ||
        found.task_ids.some((value, index) => value !== p.task_ids[index]) ||
        found.items.length !== p.task_ids.length ||
        new Set(found.items.map((item) => item.id)).size !== p.task_ids.length ||
        found.items.some((item) => p.versions[String(item.id)] !== item.version)
      )
        throw new Error('different block')
      setBlock(found)
      setMessage(
        found.stale
          ? 'Блок устарел. Подготовьте новый после сверки.'
          : 'Состав совпадает; это не доказывает, что блок создан именно этой попыткой. Проверьте текст и предупреждения.',
      )
    } catch {
      if (alive.current && before === context.current)
        setMessage('Не удалось подтвердить блок и его состав. Снимок сохранён.')
    } finally {
      lock.current = false
      if (alive.current) setBusy(false)
    }
  }
  const copyBlock = async () => {
    if (!block || block.stale || lock.current) return
    const before = context.current
    lock.current = true
    setBusy(true)
    setMessage('')
    try {
      const response = await apiClient.get(`/api/client/v1/trading/blocks/${block.id}`)
      const latest = decodeApiResponse(response, (data) => blockSchema.parse(data))
      if (!alive.current || before !== context.current || !sessionStorage.getItem(key)) return
      if (
        latest.id !== block.id ||
        latest.chat_id !== block.chat_id ||
        latest.date !== block.date ||
        latest.version !== block.version ||
        latest.stale ||
        latest.text !== block.text ||
        JSON.stringify(latest.task_ids) !== JSON.stringify(block.task_ids) ||
        JSON.stringify(latest.warnings) !== JSON.stringify(block.warnings)
      ) {
        setBlock(null)
        setMessage('Блок изменился или устарел; подготовьте и сверьте заново.')
        return
      }
      try {
        await navigator.clipboard.writeText(latest.text)
        setMessage('Текст скопирован. Это не отправка.')
      } catch {
        setMessage('Не удалось скопировать автоматически; выделите текст вручную.')
      }
    } catch {
      setBlock(null)
      setMessage('Не удалось перепроверить блок; копирование недоступно.')
    } finally {
      lock.current = false
      setBusy(false)
    }
  }
  const common = async (recheck = false) => {
    const before = context.current
    if (lock.current || !selected.length || selected.length !== chosen.length) return
    lock.current = true
    setBusy(true)
    setMessage('')
    if (!recheck) setPreview(null)
    try {
      if (!chatId) throw new Error('missing recipient')
      const queueResponse = await apiClient.get('/api/client/v1/trading/tasks', { params: { date, chat_id: chatId } })
      const freshTasks = decodeApiResponse(
        queueResponse,
        (data) => z.object({ tasks: z.array(taskSchema) }).parse(data).tasks,
      )
      if (before !== context.current || !alive.current) return
      if (
        selected.some(
          (item) =>
            !freshTasks.some(
              (fresh) => fresh.id === item.id && fresh.status === 'pending' && fresh.version === item.version,
            ),
        )
      )
        throw new Error('queue changed')
      let payload = previewPayload
      if (!recheck) {
        const response = await apiClient.get('/api/client/v1/trading/search', { params: { date } })
        const cards = decodeApiResponse(
          response,
          (data) => z.object({ results: z.array(cardSchema) }).parse(data).results,
        )
        const chosenCards = selected.map((item) => cards.find((card) => card.term_id === item.term_id))
        const schema = cardSchema.extend({
          version: z.string(),
          public_text: z.object({ revision: z.number().int().nullable(), stale: z.boolean() }),
          client_comment: z.object({ revision: z.number().int().nullable() }),
        })
        const checked = chosenCards.map((card) => schema.parse(card))
        if (checked.some((card) => card.public_text.stale)) throw new Error('stale')
        payload = {
          date,
          term_ids: checked.map((card) => card.term_id),
          versions: Object.fromEntries(checked.map((card) => [String(card.term_id), card.version])),
          revisions: Object.fromEntries(checked.map((card) => [String(card.term_id), card.public_text.revision])),
          comment_revisions: Object.fromEntries(
            checked.map((card) => [String(card.term_id), card.client_comment.revision]),
          ),
        }
      }
      if (!payload || before !== context.current || !alive.current) return
      const response = await apiClient.post('/api/client/v1/trading/common-preview', payload)
      const result = decodeApiResponse(response, (data) => previewSchema.parse(data))
      if (before !== context.current || !alive.current) return
      const expected = (payload as { term_ids: number[] }).term_ids
      if (result.term_ids.length !== expected.length || result.term_ids.some((id, i) => id !== expected[i]))
        throw new Error('different preview')
      if (recheck) {
        if (
          !preview ||
          result.text !== preview.text ||
          JSON.stringify(result.warnings) !== JSON.stringify(preview.warnings)
        ) {
          setMessage('Данные предпросмотра изменились. Подготовьте текст заново.')
          return
        }
        try {
          await navigator.clipboard.writeText(text)
          setMessage('Текст скопирован. Это не отправка.')
        } catch {
          setMessage('Не удалось скопировать автоматически; выделите текст вручную.')
        }
      } else {
        setPreviewPayload(payload)
        setPreview(result)
        const selection = JSON.stringify([date, selected.map((item) => [item.term_id, item.version])])
        const same = sessionStorage.getItem(textContextKey(textKey)) === selection
        if (!same && savedText) {
          const older = {
            ...otherText,
            [sessionStorage.getItem(textContextKey(textKey)) ?? 'неизвестный выбор']: savedText,
          }
          setOtherText(older)
          sessionStorage.setItem(textOtherKey(textKey), JSON.stringify(older))
        }
        const nextText = same && savedText ? savedText : result.text
        setText(nextText)
        sessionStorage.setItem(textKey, nextText)
        sessionStorage.setItem(textContextKey(textKey), selection)
        setSavedText(nextText)
        setMessage('Проверьте текст. Получатель и история передач здесь не проверяются.')
      }
    } catch {
      if (recheck) setPreview(null)
      setMessage('Не удалось подготовить или перепроверить текст. Обновите данные и сверьте выбор.')
    } finally {
      lock.current = false
      setBusy(false)
    }
  }
  return (
    <section className="prep-panel">
      <h3>Подготовка текста</h3>
      <p>Цена, комментарий и файлы берутся из сохранённых карточек. Подготовка и копирование не означают отправку.</p>
      {needsRefresh && (
        <section>
          <p>Обновите очередь и выберите задачи заново перед новой подготовкой.</p>
          <button
            type="button"
            disabled={busy || !chatId}
            onClick={() => {
              void (async () => {
                setBusy(true)
                const ok = await refreshQueue()
                setBusy(false)
                if (ok) {
                  sessionStorage.removeItem(refreshKey)
                  setNeedsRefresh(false)
                  setChosen([])
                } else setMessage('Не удалось обновить очередь.')
              })()
            }}
          >
            Обновить очередь для подготовки
          </button>
        </section>
      )}
      {chatId && !raw && !needsRefresh && (
        <>
          <p>Выберите доступные задачи получателя:</p>
          <button
            type="button"
            disabled={busy || !eligible.length}
            onClick={() => {
              setChosen(eligible.map((item) => ({ id: item.id, version: item.version })))
              setPreview(null)
            }}
          >
            Выбрать все доступные задачи
          </button>
          <button
            type="button"
            disabled={busy || !chosen.length}
            onClick={() => {
              setChosen([])
              setPreview(null)
            }}
          >
            Снять выбор задач
          </button>
          {selected.length !== chosen.length && (
            <p role="alert">Выбранные задачи изменились или недоступны. Снимите отметку и выберите заново.</p>
          )}
          {!renderTasks &&
            eligible.map((item) => (
              <label key={item.id}>
                <input
                  type="checkbox"
                  checked={chosen.some((choice) => choice.id === item.id)}
                  disabled={busy}
                  onChange={(event) => toggle(item.id, event.target.checked)}
                />{' '}
                {item.company}
              </label>
            ))}
          <button
            type="button"
            disabled={busy || !selected.length || selected.length !== chosen.length}
            onClick={() => {
              void common()
            }}
          >
            Общий предпросмотр
          </button>
          <button
            type="button"
            disabled={busy || !selected.length || selected.length !== chosen.length}
            onClick={() => {
              void start()
            }}
          >
            Подготовить блок
          </button>
        </>
      )}
      {renderTasks?.({
        checked: (id) => chosen.some((item) => item.id === id),
        disabled: (id) =>
          busy ||
          !!raw ||
          needsRefresh ||
          (!eligible.some((item) => item.id === id) && !chosen.some((item) => item.id === id)),
        toggle,
      })}
      {preview && !raw && (
        <section>
          <h4>Общий предпросмотр</h4>
          <p>Получатель и история передач не проверены; копирование не означает отправку.</p>
          {preview.warnings.map((warning, i) => (
            <p key={i}>
              Вариант {warning.term_id}: {warning.reason}
            </p>
          ))}
          <label>
            Текст предпросмотра
            <textarea
              disabled={busy}
              value={text}
              onChange={(event) => {
                setText(event.target.value)
                setSavedText(event.target.value)
                sessionStorage.setItem(textKey, event.target.value)
              }}
            />
          </label>
          <button
            type="button"
            disabled={busy}
            onClick={() => {
              void common(true)
            }}
          >
            Перепроверить и скопировать
          </button>
        </section>
      )}
      {Object.keys(otherText).length > 0 && (
        <section>
          <p>Сохранённый текст другого выбора; он не подставлен в этот предпросмотр.</p>
          {Object.entries(otherText).map(([selection, value]) => (
            <label key={selection}>
              Другой черновик
              <textarea readOnly value={value} />
            </label>
          ))}
        </section>
      )}
      {!preview && savedText && (
        <section>
          <p>Сохранённый черновик текста; его актуальность не проверена.</p>
          <label>
            Сохранённый черновик
            <textarea
              value={savedText}
              onChange={(event) => {
                setSavedText(event.target.value)
                sessionStorage.setItem(textKey, event.target.value)
              }}
            />
          </label>
          <button
            type="button"
            onClick={() => {
              sessionStorage.removeItem(textKey)
              setSavedText('')
            }}
          >
            Удалить черновик текста
          </button>
        </section>
      )}
      {raw && (
        <section className="block-attempt">
          <div className="eyebrow">Блок передачи</div>
          <p>
            {intent
              ? `Попытка для получателя ${intent.payload.chat_id} за ${intent.payload.date}; задачи ${intent.payload.task_ids.join(', ')}. ${intent.blockId ? `Блок № ${intent.blockId}.` : 'Идентификатор неизвестен; блок мог быть создан.'}`
              : 'Снимок попытки повреждён. Повтор заблокирован.'}
          </p>
          {intent && !intent.blockId && (
            <p>
              Сервер не предоставляет поиск блока по этой попытке; если номер неизвестен, исход невозможно установить
              здесь.
            </p>
          )}
          {intent && (!intent.blockId || intent.manualId) && !block && (
            <>
              <p>
                Если продолжить, прежний черновой блок мог быть создан; это не означает отправку. Новая подготовка может
                создать ещё один блок.
              </p>
              <button
                type="button"
                disabled={busy || inflight.has(key)}
                onClick={() => {
                  const archiveKey = prepareUnresolvedKey(key)
                  let archive: unknown[] = []
                  try {
                    const saved = JSON.parse(sessionStorage.getItem(archiveKey) ?? '[]')
                    if (Array.isArray(saved)) archive = saved
                  } catch {
                    /* keep current snapshot */
                  }
                  sessionStorage.setItem(archiveKey, JSON.stringify([...archive, intent]))
                  sessionStorage.setItem(refreshKey, '1')
                  setNeedsRefresh(true)
                  sessionStorage.removeItem(key)
                  setRaw(null)
                  announce()
                  setChosen([])
                  setMessage('Исход остался неизвестным; отправка не подтверждена.')
                }}
              >
                Признать неизвестный исход и завершить попытку
              </button>
            </>
          )}
          {intent && (!intent.blockId || intent.manualId) && (
            <label>
              Известный идентификатор блока
              <input value={blockInput} onChange={(event) => setBlockInput(event.target.value)} inputMode="numeric" />
            </label>
          )}
          <button
            type="button"
            disabled={busy || !intent || inflight.has(key)}
            onClick={() => {
              void verify()
            }}
          >
            Проверить блок
          </button>
          {block && (
            <>
              <p>
                {block.stale ? 'Данные блока устарели; текст не готов к передаче.' : 'Блок проверен на момент чтения.'}
              </p>
              {block.warnings.map((warning, i) => (
                <p key={i}>
                  Вариант {warning.term_id}: {warning.reason}
                </p>
              ))}
              <label>
                Текст блока
                <textarea readOnly value={block.text} />
              </label>
              <button
                type="button"
                disabled={busy || block.stale}
                onClick={() => {
                  void copyBlock()
                }}
              >
                Перепроверить и скопировать блок
              </button>
              <p>Документы: {block.documents.map((doc) => doc.name).join(', ') || 'нет подтверждённых файлов'}</p>
              <TransferConfirmation
                owner={owner}
                block={block}
                onDone={() => setMessage('Состояние факта изменилось; перепроверьте блок и очередь.')}
              />
              <button
                type="button"
                disabled={!!sessionStorage.getItem(confirmKey(owner, block.id))}
                onClick={() => {
                  if (sessionStorage.getItem(confirmKey(owner, block.id))) return
                  sessionStorage.removeItem(key)
                  setRaw(null)
                  announce()
                  setBlock(null)
                  setChosen([])
                  setMessage('Блок закрыт. Подготовка не означает отправку.')
                }}
              >
                Закрыть проверенный блок
              </button>
            </>
          )}
        </section>
      )}
      {showHistory && <TransferHistory owner={owner} />}
      {message && <p role="status">{message}</p>}
    </section>
  )
}

export function SourcePreview({
  owner,
  date,
  cards,
  onChooseRecipient,
  onSelectionChange,
  renderCards,
  active = true,
}: {
  active?: boolean
  owner: string
  date: string
  cards: z.infer<typeof cardSchema>[]
  onChooseRecipient?: (cards: z.infer<typeof cardSchema>[]) => void
  onSelectionChange?: () => boolean
  renderCards?: (selection: {
    checked: (id: number) => boolean
    disabled: (id: number) => boolean
    toggle: (id: number, checked: boolean) => void
  }) => ReactNode
}) {
  const textKey = commonTextKey(owner)
  const [chosen, setChosen] = useState<
    Array<{ id: number; version: string; publicRevision: number | null; commentRevision: number | null }>
  >([])
  const [draft, setDraft] = useState(() => sessionStorage.getItem(textKey) ?? '')
  const [otherDraft, setOtherDraft] = useState(() => readOtherDrafts(textOtherKey(textKey)))
  const [preview, setPreview] = useState<z.infer<typeof previewSchema> | null>(null)
  const [payload, setPayload] = useState<object | null>(null)
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  const [dialogOpen, setDialogOpen] = useState(false)
  const dialogRef = useRef<HTMLDivElement>(null)
  const triggerRef = useRef<HTMLButtonElement>(null)
  const lock = useRef(false)
  const alive = useRef(true)
  const context = useRef('')
  context.current = JSON.stringify([date, chosen, active])
  useEffect(() => {
    alive.current = true
    return () => {
      alive.current = false
    }
  }, [])
  useEffect(() => {
    setChosen([])
    setPreview(null)
  }, [date, owner])
  useEffect(() => {
    if (!active) setDialogOpen(false)
  }, [active])
  useEffect(() => {
    if (!dialogOpen) return
    const previous = document.activeElement instanceof HTMLElement ? document.activeElement : null
    const trigger = triggerRef.current
    const overflow = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    const frame = requestAnimationFrame(() => {
      if (!dialogRef.current?.contains(document.activeElement))
        (
          dialogRef.current?.querySelector<HTMLElement>('textarea:not(:disabled)') ??
          dialogRef.current?.querySelector<HTMLElement>('button:not(:disabled)')
        )?.focus()
    })
    const keys = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && !lock.current) {
        setDialogOpen(false)
        return
      }
      if (event.key !== 'Tab') return
      const items = Array.from(
        dialogRef.current?.querySelectorAll<HTMLElement>('button:not(:disabled), textarea:not(:disabled)') ?? [],
      )
      if (!items.length) {
        event.preventDefault()
        return
      }
      const first = items[0]
      const last = items[items.length - 1]
      if (
        event.shiftKey &&
        (document.activeElement === first || !dialogRef.current?.contains(document.activeElement))
      ) {
        event.preventDefault()
        last.focus()
      } else if (
        !event.shiftKey &&
        (document.activeElement === last || !dialogRef.current?.contains(document.activeElement))
      ) {
        event.preventDefault()
        first.focus()
      }
    }
    window.addEventListener('keydown', keys)
    return () => {
      cancelAnimationFrame(frame)
      document.body.style.overflow = overflow
      window.removeEventListener('keydown', keys)
      if (previous?.isConnected && previous !== document.body) previous.focus()
      else trigger?.focus()
    }
  }, [dialogOpen])
  const valid = cards
    .map((card) =>
      cardSchema
        .extend({
          version: z.string().min(1),
          public_text: z.object({ revision: z.number().int().nullable(), stale: z.boolean() }),
          client_comment: z.object({ revision: z.number().int().nullable() }),
        })
        .safeParse(card),
    )
    .filter((x) => x.success)
    .map((x) => x.data)
  const selected = chosen
    .map((x) =>
      valid.find(
        (card) =>
          card.term_id === x.id &&
          card.version === x.version &&
          card.public_text.revision === x.publicRevision &&
          card.client_comment.revision === x.commentRevision,
      ),
    )
    .filter((x): x is NonNullable<typeof x> => !!x)
  const toggle = (id: number, checked: boolean) => {
    const card = valid.find((item) => item.term_id === id)
    if (busy || (checked && !card) || (onSelectionChange && !onSelectionChange())) return
    setChosen((previous) =>
      checked && card
        ? [
            ...previous.filter((item) => item.id !== id),
            {
              id,
              version: card.version,
              publicRevision: card.public_text.revision,
              commentRevision: card.client_comment.revision,
            },
          ]
        : previous.filter((item) => item.id !== id),
    )
    setPreview(null)
  }
  const run = async (copy: boolean) => {
    if (lock.current || !selected.length || selected.length !== chosen.length) return
    const before = context.current
    lock.current = true
    setBusy(true)
    setMessage('')
    if (!copy) setPreview(null)
    try {
      let nextPayload = payload
      if (!copy) {
        const response = await apiClient.get('/api/client/v1/trading/search', { params: { date } })
        const current = decodeApiResponse(
          response,
          (data) => z.object({ results: z.array(cardSchema) }).parse(data).results,
        )
        if (before !== context.current || !alive.current) return
        const records = selected.map((item) => current.find((card) => card.term_id === item.term_id))
        const schema = cardSchema.extend({
          version: z.string(),
          public_text: z.object({ revision: z.number().int().nullable(), stale: z.boolean() }),
          client_comment: z.object({ revision: z.number().int().nullable() }),
        })
        const checked = records.map((item) => schema.parse(item))
        if (
          checked.some(
            (card, index) =>
              card.version !== selected[index].version ||
              card.public_text.revision !== selected[index].public_text.revision ||
              card.client_comment.revision !== selected[index].client_comment.revision ||
              card.public_text.stale,
          )
        )
          throw new Error('stale')
        nextPayload = {
          date,
          term_ids: checked.map((card) => card.term_id),
          versions: Object.fromEntries(checked.map((card) => [String(card.term_id), card.version])),
          revisions: Object.fromEntries(checked.map((card) => [String(card.term_id), card.public_text.revision])),
          comment_revisions: Object.fromEntries(
            checked.map((card) => [String(card.term_id), card.client_comment.revision]),
          ),
        }
      }
      if (!nextPayload) return
      const response = await apiClient.post('/api/client/v1/trading/common-preview', nextPayload)
      const result = decodeApiResponse(response, (data) => previewSchema.parse(data))
      if (before !== context.current || !alive.current) return
      const ids = (nextPayload as { term_ids: number[] }).term_ids
      if (ids.length !== result.term_ids.length || ids.some((id, index) => id !== result.term_ids[index]))
        throw new Error('invalid')
      if (copy) {
        if (
          !preview ||
          preview.text !== result.text ||
          JSON.stringify(preview.warnings) !== JSON.stringify(result.warnings)
        ) {
          setPreview(null)
          setMessage('Данные изменились. Подготовьте предпросмотр заново; ваш текст сохранён.')
          return
        }
        try {
          await navigator.clipboard.writeText(draft)
          setMessage('Скопировано. Это не отправка.')
        } catch {
          setMessage('Не удалось скопировать автоматически; выделите текст вручную.')
        }
      } else {
        setPayload(nextPayload)
        setPreview(result)
        const selection = JSON.stringify([
          date,
          selected.map((item) => [item.term_id, item.version, item.public_text.revision, item.client_comment.revision]),
        ])
        const same = sessionStorage.getItem(textContextKey(textKey)) === selection
        if (!same && draft) {
          const older = {
            ...otherDraft,
            [sessionStorage.getItem(textContextKey(textKey)) ?? 'неизвестный выбор']: draft,
          }
          setOtherDraft(older)
          sessionStorage.setItem(textOtherKey(textKey), JSON.stringify(older))
        }
        const nextText = same && draft ? draft : result.text
        setDraft(nextText)
        sessionStorage.setItem(textKey, nextText)
        sessionStorage.setItem(textContextKey(textKey), selection)
        setMessage('Получатель и история отправки не проверены.')
        setDialogOpen(true)
      }
    } catch {
      if (alive.current) {
        if (copy) setPreview(null)
        setMessage('Не удалось подготовить или перепроверить текст; ваш ввод сохранён.')
      }
    } finally {
      lock.current = false
      if (alive.current) setBusy(false)
    }
  }
  return (
    <>
      <section className="trading-selection-toolbar">
        <p>Предпросмотр не проверяет историю передач и не означает отправку.</p>
        <button
          type="button"
          aria-label="Выбрать все предложения"
          disabled={busy || !valid.length}
          onClick={() => {
            if (onSelectionChange && !onSelectionChange()) return
            setChosen(
              valid.map((card) => ({
                id: card.term_id,
                version: card.version,
                publicRevision: card.public_text.revision,
                commentRevision: card.client_comment.revision,
              })),
            )
            setPreview(null)
          }}
        >
          Выбрать все
        </button>
        <button
          type="button"
          aria-label="Снять выбор предложений"
          disabled={busy || !chosen.length}
          onClick={() => {
            if (onSelectionChange && !onSelectionChange()) return
            setChosen([])
            setPreview(null)
          }}
        >
          Снять выбор
        </button>
        {!renderCards &&
          valid.map((card) => (
            <label key={card.term_id}>
              <input
                type="checkbox"
                disabled={busy}
                checked={chosen.some((x) => x.id === card.term_id)}
                onChange={(event) => toggle(card.term_id, event.target.checked)}
              />{' '}
              {card.company}
            </label>
          ))}
        {selected.length !== chosen.length && (
          <p>Выбранные предложения изменились. Снимите отметку и выберите заново.</p>
        )}
        <button
          ref={triggerRef}
          type="button"
          aria-label="Общий предпросмотр без получателя"
          disabled={busy || !selected.length || selected.length !== chosen.length}
          onClick={() => {
            void run(false)
          }}
        >
          Общий текст · {chosen.length}
        </button>
        {onChooseRecipient && (
          <button
            type="button"
            className="primary"
            aria-label="Выбрать получателя для предложений"
            disabled={busy || !selected.length || selected.length !== chosen.length}
            onClick={() => onChooseRecipient(selected)}
          >
            Выбрать получателя · {chosen.length}
          </button>
        )}
        {!dialogOpen && message && <p role="status">{message}</p>}
        {!dialogOpen && draft && !preview && (
          <button type="button" onClick={() => setDialogOpen(true)}>
            Открыть сохранённый черновик
          </button>
        )}
      </section>
      {dialogOpen && (
        <div
          className="dialog-backdrop"
          onMouseDown={(event) => {
            if (event.target === event.currentTarget && !lock.current) setDialogOpen(false)
          }}
        >
          <div
            className="dialog trading-common-dialog"
            role="dialog"
            aria-modal="true"
            aria-labelledby="trading-common-title"
            ref={dialogRef}
          >
            <button
              type="button"
              className="secondary trading-dialog-close"
              aria-label="Закрыть окно"
              disabled={busy}
              onClick={() => setDialogOpen(false)}
            >
              ×
            </button>
            <h2 id="trading-common-title">Текст для отправки</h2>
            <p>Получатель и история передач не проверены; копирование не означает отправку.</p>
            {preview?.warnings.map((warning, i) => (
              <p key={i}>
                Вариант {warning.term_id}: {warning.reason}
              </p>
            ))}
            {Object.keys(otherDraft).length > 0 && (
              <section>
                <p>Сохранённый текст другого выбора; он не подставлен в этот предпросмотр.</p>
                {Object.entries(otherDraft).map(([selection, value]) => (
                  <label key={selection}>
                    Другой сохранённый текст
                    <textarea readOnly value={value} />
                  </label>
                ))}
              </section>
            )}
            <p>
              {preview ? 'Проверьте текст перед копированием.' : 'Сохранённый черновик; актуальность не проверена.'}
            </p>
            <label>
              Общий текст
              <textarea
                disabled={busy}
                value={draft}
                onChange={(event) => {
                  setDraft(event.target.value)
                  sessionStorage.setItem(textKey, event.target.value)
                }}
              />
            </label>
            {message && <p role="status">{message}</p>}
            <div className="actions">
              <button type="button" className="secondary" disabled={busy} onClick={() => setDialogOpen(false)}>
                Закрыть
              </button>
              <button
                type="button"
                disabled={busy || !preview || selected.length !== chosen.length}
                onClick={() => {
                  void run(true)
                }}
              >
                Перепроверить и скопировать общий текст
              </button>
            </div>
          </div>
        </div>
      )}
      {renderCards?.({
        checked: (id) => chosen.some((item) => item.id === id),
        disabled: (id) =>
          busy || (!valid.some((item) => item.term_id === id) && !chosen.some((item) => item.id === id)),
        toggle,
      })}
    </>
  )
}
