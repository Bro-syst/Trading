import { useEffect, useRef, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { z } from 'zod'
import { apiClient } from '@/core/api/apiClient'
import { decodeApiResponse } from '@/core/api/errors'
import { useAuth } from '@/core/auth/useAuth'
import { uploadKey } from './storageKeys'
import { unknownLabels } from './unknownLabels'
import { cardSchema } from './tradingSchema'
import { OfferCard } from './OfferCard'
import { hasAnyDocumentWork, hasDocumentWork } from './DocumentUpload'
import { TransferPreparation } from './TransferPreparation'
import { ChatManagement } from './ChatManagement'

type SourceSelection = { date: string; cards: z.infer<typeof cardSchema>[] }
const counts = z.object({
  pending: z.number().int().nonnegative(),
  review: z.number().int().nonnegative(),
  sent: z.number().int().nonnegative(),
  excluded: z.number().int().nonnegative(),
  withdrawn: z.number().int().nonnegative(),
})
const chat = z.object({
  id: z.number().int().positive(),
  name: z.string(),
  recipient: z.boolean(),
  hidden: z.boolean(),
  platform: z.string().nullable(),
  counts,
})
const overview = z.object({
  chats: z.array(chat),
  past_dates: z.array(z.object({ date: z.string(), count: z.number().int().nonnegative() })),
})
const task = z
  .object({
    id: z.number().int().positive(),
    term_id: z.number().int().positive(),
    company: z.string(),
    inn: z.string().nullable(),
    date: z.string(),
    source_chat: z.string(),
    status: z.string(),
    reasons: z.array(z.string()),
    terms: z.record(z.unknown()),
    offer_type: z.string(),
  })
  .passthrough()
const queue = z.object({ tasks: z.array(task), coverage: z.string() })
const statusLabels: Record<string, string> = {
  pending: 'Доступные',
  review: 'На проверке',
  excluded: 'Исключённые',
  withdrawn: 'Снятые',
  sent: 'Отправленные',
}
const reasonLabels: Record<string, string> = {
  ...unknownLabels,
  recipient_source_today: 'получатель сам прислал предложение',
  recipient_inactive: 'роль получателя снята',
  already_sent: 'ранее отправлено',
  inactive: 'предложение снято',
  recipient_company_invoice_review: 'компания получателя: счёт требует проверки',
  company_previously_sent_review: 'ранее отправлялась компания; проверьте историю',
  pricing_source_unknown: 'источник расчёта цены не установлен',
  possible_recipient_company_review: 'возможное совпадение с компанией получателя',
  recipient_mention_review: 'упоминание получателя требует проверки',
  past_recipient_source_review: 'источник ранее совпадал с получателем',
}
const object = (value: unknown): Record<string, unknown> =>
  value && typeof value === 'object' && !Array.isArray(value) ? (value as Record<string, unknown>) : {}
const display = (value: unknown) =>
  (typeof value === 'string' && value.trim()) || (typeof value === 'number' && Number.isFinite(value))
    ? String(value)
    : 'не указано'
const provenanceLabels: Record<string, string> = {
  category: 'Назначение',
  rate: 'Ставка',
  vat: 'НДС',
  conditions: 'Условия',
  restrictions: 'Ограничения',
  payment: 'Оплата',
  duration: 'Срок',
  color: 'Светофор',
}
function QueueCardData({
  owner,
  date,
  termId,
  onWithdraw,
  lifecyclePending,
  onQueueChanged,
}: {
  owner: string
  date: string
  termId: number
  onWithdraw?: (card: z.infer<typeof cardSchema>) => void
  lifecyclePending?: boolean
  onQueueChanged: () => void
}) {
  const client = useQueryClient()
  const [fileMessage, setFileMessage] = useState('')
  const [holdCard, setHoldCard] = useState(false)
  const query = useQuery({
    queryKey: ['recipient-card', owner, date, termId],
    refetchOnMount: 'always',
    queryFn: async ({ signal }) => {
      const response = await apiClient.get('/api/client/v1/trading/search', { params: { date }, signal })
      return decodeApiResponse(
        response,
        (data) =>
          z
            .object({ results: z.array(cardSchema) })
            .parse(data)
            .results.find((card) => card.term_id === termId) ?? null,
      )
    },
  })
  const fileBusy = hasDocumentWork(uploadKey(owner, date, termId))
  const previous = useRef<z.infer<typeof cardSchema> | null>(null)
  if (!fileBusy && !holdCard) previous.current = query.data ?? null
  const shown = fileBusy || holdCard ? previous.current : query.data
  const deferred = fileBusy && query.data !== previous.current
  useEffect(() => {
    if (fileBusy && (deferred || query.isError)) setHoldCard(true)
  }, [fileBusy, deferred, query.isError])
  const reload = () => {
    if (hasDocumentWork(uploadKey(owner, date, termId))) {
      setFileMessage('Завершите работу с выбранными файлами перед обновлением карточки.')
      return
    }
    setFileMessage('')
    setHoldCard(false)
    void query.refetch()
  }
  if (query.isFetching && !shown) return <p role="status">Загружаем актуальную карточку…</p>
  if (query.isError && !shown)
    return (
      <p role="alert">
        Не удалось загрузить карточку.{' '}
        <button type="button" onClick={reload}>
          Повторить карточку
        </button>
      </p>
    )
  return shown ? (
    <>
      {fileMessage && <p role="status">{fileMessage}</p>}
      {(query.isError || deferred || holdCard) && (
        <p role="alert">
          Карточка могла измениться или стать недоступной; сохранён выбранный файл. Завершите работу с ним и обновите
          карточку.{' '}
          <button type="button" onClick={reload}>
            Повторить карточку
          </button>
        </p>
      )}
      <ul>
        <OfferCard
          card={shown}
          onWithdraw={onWithdraw}
          lifecyclePending={lifecyclePending}
          cardStale={query.isError || deferred || holdCard}
          onUpdated={() => {
            reload()
            onQueueChanged()
          }}
          onSaved={(card) => {
            client.setQueryData(['recipient-card', owner, date, termId], card)
            onQueueChanged()
          }}
        />
      </ul>
    </>
  ) : (
    <p>Актуальная активная карточка не найдена; показаны сведения задачи.</p>
  )
}
const platform = (value: string | null) =>
  value === 'telegram' ? 'Telegram' : value === 'whatsapp' ? 'WhatsApp' : 'мессенджер не указан'

function QueueItem({
  owner,
  item,
  children,
  onWithdraw,
  lifecyclePending,
  onQueueChanged,
}: {
  owner: string
  item: z.infer<typeof task>
  children: React.ReactNode
  onWithdraw?: (card: z.infer<typeof cardSchema>) => void
  lifecyclePending?: boolean
  onQueueChanged: () => void
}) {
  const [opened, setOpened] = useState(false)
  return (
    <details
      onToggle={(event) => {
        if (event.currentTarget.open) setOpened(true)
      }}
    >
      {children}
      {opened && item.status !== 'withdrawn' && (
        <QueueCardData
          owner={owner}
          date={item.date}
          termId={item.term_id}
          onWithdraw={onWithdraw}
          lifecyclePending={lifecyclePending}
          onQueueChanged={onQueueChanged}
        />
      )}
    </details>
  )
}
export function RecipientQueue({
  initialDate,
  onWithdraw,
  lifecyclePending,
  lifecycleRevision = 0,
  sourceSelection = null,
}: {
  sourceSelection?: SourceSelection | null
  initialDate: string
  onWithdraw?: (card: z.infer<typeof cardSchema>) => void
  lifecyclePending?: boolean
  lifecycleRevision?: number
}) {
  const { user } = useAuth()
  if (!user) return null
  return (
    <Queue
      key={`${encodeURIComponent(user.clientAccountId)}:${encodeURIComponent(user.userId)}`}
      owner={`${encodeURIComponent(user.clientAccountId)}:${encodeURIComponent(user.userId)}`}
      initialDate={initialDate}
      onWithdraw={onWithdraw}
      lifecyclePending={lifecyclePending}
      lifecycleRevision={lifecycleRevision}
      sourceSelection={sourceSelection}
    />
  )
}
function Queue({
  owner,
  initialDate,
  onWithdraw,
  lifecyclePending,
  lifecycleRevision,
  sourceSelection,
}: {
  sourceSelection: SourceSelection | null
  owner: string
  initialDate: string
  onWithdraw?: (card: z.infer<typeof cardSchema>) => void
  lifecyclePending?: boolean
  lifecycleRevision: number
}) {
  const [handoff, setHandoff] = useState<Array<{ id: number; version: string }> | null>(null)
  const [report, setReport] = useState<string[]>([])
  const [checking, setChecking] = useState(false)
  const handoffContext = useRef('')
  const handoffAlive = useRef(true)
  useEffect(() => {
    handoffAlive.current = true
    return () => {
      handoffAlive.current = false
    }
  }, [])
  const [queueStale, setQueueStale] = useState(false)
  const [navigationMessage, setNavigationMessage] = useState('')
  const [manageOpen, setManageOpen] = useState(false)
  const [date, setDate] = useState(initialDate)
  const [selected, setSelected] = useState<number | null>(null)
  const [tab, setTab] = useState('pending')
  const [type, setType] = useState('all')
  const chats = useQuery({
    queryKey: ['recipient-chats', owner, date],
    enabled: !!date,
    refetchOnMount: 'always',
    queryFn: async ({ signal }) => {
      const response = await apiClient.get('/api/client/v1/trading/chats', { params: { date }, signal })
      return decodeApiResponse(response, (data) => overview.parse(data))
    },
  })
  const tasks = useQuery({
    queryKey: ['recipient-tasks', owner, date, selected],
    enabled: selected !== null && !!date,
    refetchOnMount: 'always',
    queryFn: async ({ signal }) => {
      const response = await apiClient.get('/api/client/v1/trading/tasks', {
        params: { date, chat_id: selected },
        signal,
      })
      return decodeApiResponse(response, (data) => queue.parse(data))
    },
  })
  const refetchTasks = tasks.refetch
  const refresh = () => {
    if (hasAnyDocumentWork(owner)) {
      setQueueStale(true)
      setNavigationMessage('Завершите работу с выбранными файлами, затем обновите очередь.')
      return
    }
    setNavigationMessage('')
    setQueueStale(false)
    void tasks.refetch()
  }
  const seenLifecycle = useRef(lifecycleRevision)
  useEffect(() => {
    if (seenLifecycle.current === lifecycleRevision) return
    seenLifecycle.current = lifecycleRevision
    if (selected !== null) {
      if (hasAnyDocumentWork(owner)) {
        setQueueStale(true)
        setNavigationMessage('Завершите работу с выбранными файлами, затем обновите очередь.')
      } else {
        setQueueStale(false)
        void refetchTasks()
      }
    }
  }, [lifecycleRevision, owner, selected, refetchTasks])
  const canNavigate = () => {
    if (!hasAnyDocumentWork(owner)) {
      setNavigationMessage('')
      return true
    }
    setNavigationMessage('Завершите работу с выбранными файлами перед сменой очереди или вкладки.')
    return false
  }
  const fileBusy = hasAnyDocumentWork(owner)
  const currentChat = chats.data?.chats.find((item) => item.id === selected && !item.hidden)
  const previousChat = useRef<typeof currentChat>(undefined)
  if (!fileBusy) previousChat.current = currentChat
  const activeChat = fileBusy ? previousChat.current : currentChat
  handoffContext.current = JSON.stringify([
    owner,
    date,
    selected,
    sourceSelection?.cards.map((item) => [item.term_id, item.version]),
  ])
  const verifyHandoff = async () => {
    if (checking || !sourceSelection || !selected || !activeChat?.recipient || sourceSelection.date !== date) return
    if (hasAnyDocumentWork(owner)) {
      setReport(['Завершите работу с выбранными файлами перед проверкой получателя.'])
      return
    }
    const before = handoffContext.current
    setChecking(true)
    setHandoff(null)
    setReport([])
    try {
      const chatResult = await apiClient.get('/api/client/v1/trading/chats', { params: { date } })
      const freshChats = decodeApiResponse(chatResult, (data) => overview.parse(data))
      if (!handoffAlive.current || before !== handoffContext.current || hasAnyDocumentWork(owner)) return
      if (!freshChats.chats.some((entry) => entry.id === selected && entry.recipient && !entry.hidden))
        throw new Error('recipient unavailable')
      const cardResult = await apiClient.get('/api/client/v1/trading/search', { params: { date } })
      const freshCards = decodeApiResponse(
        cardResult,
        (data) => z.object({ results: z.array(cardSchema) }).parse(data).results,
      )
      if (!handoffAlive.current || before !== handoffContext.current || hasAnyDocumentWork(owner)) return
      const taskResult = await apiClient.get('/api/client/v1/trading/tasks', { params: { date, chat_id: selected } })
      const freshTasks = decodeApiResponse(taskResult, (data) => queue.parse(data).tasks)
      if (!handoffAlive.current || before !== handoffContext.current || hasAnyDocumentWork(owner)) return
      const accepted: Array<{ id: number; version: string }> = []
      const messages: string[] = []
      for (const old of sourceSelection.cards) {
        const current = freshCards.find((item) => item.term_id === old.term_id)
        const matches = freshTasks.filter((item) => item.term_id === old.term_id)
        const taskItem = matches.length === 1 ? matches[0] : null
        const oldPublic = object(old.public_text)
        const oldComment = object(old.client_comment)
        const currentPublic = object(current?.public_text)
        const currentComment = object(current?.client_comment)
        const conflict = sourceSelection.cards.some(
          (other) =>
            other.term_id !== old.term_id &&
            old.company_id != null &&
            old.company_id === other.company_id &&
            (object(old.invoice).id ?? null) === (object(other.invoice).id ?? null) &&
            (old.source_chat_id !== other.source_chat_id || old.message_id !== other.message_id),
        )
        let result = ''
        if (
          !current ||
          current.version !== old.version ||
          currentPublic.revision !== oldPublic.revision ||
          currentComment.revision !== oldComment.revision ||
          current.company_id !== old.company_id ||
          current.source_chat_id !== old.source_chat_id ||
          current.message_id !== old.message_id
        )
          result = 'изменилось или больше не найдено; выберите заново'
        else if (
          !taskItem ||
          taskItem.date !== date ||
          old.company_id == null ||
          old.source_chat_id == null ||
          old.message_id == null ||
          taskItem.company_id !== old.company_id ||
          taskItem.source_chat_id !== old.source_chat_id ||
          taskItem.message_id !== old.message_id ||
          typeof taskItem.version !== 'string' ||
          !taskItem.version
        )
          result = 'недоступно в очереди получателя'
        else if (taskItem.status !== 'pending')
          result = `${statusLabels[taskItem.status] ?? 'неизвестный статус'}: ${taskItem.reasons.map((reason) => reasonLabels[reason] ?? (/^[a-z0-9_]{1,100}$/.test(reason) ? reason : 'требуется дополнительная проверка')).join('; ') || 'требуется проверка'}`
        else if (conflict) result = 'несколько источников одной компании: выберите вариант вручную'
        else {
          accepted.push({ id: taskItem.id, version: taskItem.version })
          result = 'доступно и выбрано'
        }
        messages.push(`${old.company} · вариант № ${old.term_id}: ${result}`)
      }
      setReport(messages)
      setHandoff(accepted)
      await tasks.refetch()
    } catch {
      if (handoffAlive.current && before === handoffContext.current)
        setReport(['Не удалось проверить получателя и выбранные предложения. Обновите данные.'])
    } finally {
      if (handoffAlive.current) setChecking(false)
    }
  }
  const changeDate = (value: string) => {
    if (!canNavigate()) return
    setDate(value)
    setSelected(null)
    setTab('pending')
    setQueueStale(false)
    setHandoff(null)
    setReport([])
  }
  const previousTasks = useRef<{ scope: string; data: typeof tasks.data }>({ scope: '', data: undefined })
  const scope = `${date}:${selected}`
  if ((!fileBusy && !queueStale) || previousTasks.current.scope !== scope)
    previousTasks.current = { scope, data: tasks.data }
  const queueData = fileBusy || queueStale ? previousTasks.current.data : tasks.data
  const deferredQueue = fileBusy && tasks.data !== previousTasks.current.data
  useEffect(() => {
    if (deferredQueue) setQueueStale(true)
  }, [deferredQueue])
  const rows = queueData?.tasks ?? []
  const tabs = ['pending', 'review', 'excluded', 'withdrawn', 'sent']
  const visible = rows.filter(
    (item) =>
      (tab === 'other' ? !tabs.includes(item.status) : item.status === tab) &&
      (type === 'all' || item.offer_type === type),
  )
  return (
    <section className="queue-panel">
      <div className="eyebrow">Получатели</div>
      <h2>Чаты и очередь получателей</h2>
      <p>При открытии списка сервер может создать отсутствующие задачи. Просмотр не означает отправку.</p>
      <button
        type="button"
        onClick={() => {
          if (canNavigate()) setManageOpen((value) => !value)
        }}
      >
        {manageOpen ? 'Закрыть управление чатами' : 'Управление чатами'}
      </button>
      {manageOpen && (
        <div className="dialog-backdrop chat-manage-backdrop">
          <div className="chat-manage-dialog">
            <ChatManagement
              key={owner}
              owner={owner}
              date={date}
              onUpdated={() => {
                void chats.refetch()
              }}
            />
            <button
              type="button"
              className="chat-manage-close"
              onClick={() => {
                if (canNavigate()) setManageOpen(false)
              }}
            >
              Закрыть
            </button>
          </div>
        </div>
      )}
      <label>
        Дата очереди
        <input type="date" value={date} onChange={(event) => changeDate(event.target.value)} />
      </label>
      {navigationMessage && <p role="status">{navigationMessage}</p>}
      {!date && <p>Укажите дату очереди.</p>}
      {chats.isFetching && <p role="status">Загружаем чаты…</p>}
      {chats.isError && (
        <p role="alert">
          Не удалось загрузить чаты.{' '}
          <button
            type="button"
            onClick={() => {
              void chats.refetch()
            }}
          >
            Повторить чаты
          </button>
        </p>
      )}
      {!chats.isFetching && !chats.isError && chats.data && (
        <>
          <button
            type="button"
            onClick={() => {
              if (!canNavigate()) return
              setSelected(null)
              void chats.refetch()
            }}
          >
            Обновить чаты
          </button>
          {chats.data.chats.filter((item) => !item.hidden).length ? (
            <ul className="chat-grid">
              {chats.data.chats
                .filter((item) => !item.hidden)
                .map((item) => (
                  <li key={item.id} className={`chat-card${item.id === selected ? ' selected' : ''}`}>
                    <span className="chat-icon" aria-hidden="true">
                      {(item.name.trim()[0] ?? '?').toUpperCase()}
                    </span>
                    <div className="chat-card-body">
                      <button
                        type="button"
                        className="chat-open"
                        onClick={() => {
                          if (!canNavigate()) return
                          setSelected(item.id)
                          setTab('pending')
                          setType('all')
                          setQueueStale(false)
                          setHandoff(null)
                          setReport([])
                        }}
                      >
                        {item.name}
                      </button>
                      <span className="chat-meta">{platform(item.platform)}</span>
                      <span className="chat-counts">
                        {item.recipient
                          ? `ожидают ${item.counts.pending}, на проверке ${item.counts.review}, отправлено ${item.counts.sent}`
                          : 'роль получателя не назначена; доступна история'}
                      </span>
                    </div>
                  </li>
                ))}
            </ul>
          ) : (
            <p>Активных чатов нет.</p>
          )}
          {chats.data.past_dates.length > 0 && (
            <section>
              <h3>Незавершённые задачи прошлых дат</h3>
              {chats.data.past_dates.map((past) => (
                <button type="button" key={past.date} onClick={() => changeDate(past.date)}>
                  {past.date} · {past.count}
                </button>
              ))}
            </section>
          )}
        </>
      )}

      <TransferPreparation
        owner={owner}
        date={date}
        chatId={activeChat?.recipient ? selected : null}
        tasks={queueStale || deferredQueue || tasks.isFetching || tasks.isError ? [] : (queueData?.tasks ?? [])}
        refreshQueue={async () => {
          const result = await tasks.refetch()
          return result.isSuccess
        }}
        handoff={handoff}
        showHistory={false}
        renderTasks={(selection) => (
          <>
            {!manageOpen && selected !== null && activeChat && (
              <section>
                <h3>
                  Очередь: {activeChat.name} · {date}
                </h3>
                {sourceSelection && sourceSelection.date === date && activeChat.recipient && (
                  <button
                    type="button"
                    disabled={checking || tasks.isFetching || queueStale}
                    onClick={() => {
                      void verifyHandoff()
                    }}
                  >
                    Проверить выбранные предложения для получателя
                  </button>
                )}
                {report.length > 0 && (
                  <section>
                    <p>Проверка выбранных предложений для {activeChat.name}:</p>
                    <ul>
                      {report.map((line, index) => (
                        <li key={index}>{line}</li>
                      ))}
                    </ul>
                  </section>
                )}
                {!activeChat.recipient && <p>Роль получателя снята; доступен просмотр прежних задач.</p>}
                {tasks.isFetching && <p role="status">Загружаем очередь…</p>}
                {tasks.isError && (
                  <p role="alert">
                    Не удалось загрузить очередь.{' '}
                    <button type="button" onClick={refresh}>
                      Повторить очередь
                    </button>
                  </p>
                )}
                {deferredQueue && (
                  <p role="status">
                    Очередь изменилась; сохранён выбранный файл. Завершите работу с ним и обновите очередь.
                  </p>
                )}
                {queueData && (
                  <>
                    <p>{queueData.coverage}</p>
                    <button type="button" onClick={refresh}>
                      Обновить очередь
                    </button>
                    <label>
                      Тип предложения в очереди
                      <select
                        value={type}
                        onChange={(event) => {
                          if (canNavigate()) setType(event.target.value)
                        }}
                      >
                        <option value="all">Все</option>
                        <option value="company">Компании</option>
                        <option value="invoice">Оплата счёта</option>
                      </select>
                    </label>
                    <div role="tablist" aria-label="Статус задач">
                      {[...tabs, ...(rows.some((item) => !tabs.includes(item.status)) ? ['other'] : [])].map(
                        (status) => (
                          <button
                            role="tab"
                            type="button"
                            key={status}
                            aria-selected={tab === status}
                            onClick={() => {
                              if (canNavigate()) setTab(status)
                            }}
                          >
                            {statusLabels[status] ?? 'Неизвестный статус'} ·{' '}
                            {
                              rows.filter((item) =>
                                status === 'other' ? !tabs.includes(item.status) : item.status === status,
                              ).length
                            }
                          </button>
                        ),
                      )}
                    </div>
                    {visible.length ? (
                      <ul>
                        {visible.map((item) => {
                          const invoice = object(item.invoice)
                          const fields = object(item.client_fields)
                          const subject = Object.prototype.hasOwnProperty.call(fields, 'subject')
                            ? fields.subject
                            : (item.terms.purpose ??
                              item.terms.purposes ??
                              item.terms.assignment ??
                              item.terms.category ??
                              invoice.subject)
                          const delivery = Object.prototype.hasOwnProperty.call(fields, 'delivery')
                            ? fields.delivery
                            : (item.terms.delivery ?? item.terms.duration_text)
                          const price = Object.prototype.hasOwnProperty.call(fields, 'final_rate')
                            ? fields.final_rate
                            : item.final_rate
                          const withdrawal = object(item.withdrawal)
                          const comparison = object(item.comparison)
                          const confirmation = object(item.identity_confirmation)
                          const evidence = object(item.field_provenance)
                          const companyVat = object(item.company_vat)
                          return (
                            <li key={item.id} className="queue-task">
                              {item.status === 'pending' && (
                                <label className="offer-selection">
                                  <input
                                    type="checkbox"
                                    aria-label={`Выбрать задачу ${item.company}, № ${item.id}`}
                                    checked={selection.checked(item.id)}
                                    disabled={selection.disabled(item.id)}
                                    onChange={(event) => selection.toggle(item.id, event.target.checked)}
                                  />{' '}
                                  Выбрать
                                </label>
                              )}
                              <QueueItem
                                owner={owner}
                                item={item}
                                onWithdraw={onWithdraw}
                                lifecyclePending={lifecyclePending}
                                onQueueChanged={refresh}
                              >
                                <summary>
                                  {item.company} · ИНН {display(item.inn)} ·{' '}
                                  {item.offer_type === 'invoice'
                                    ? 'Оплата счёта'
                                    : item.offer_type === 'company'
                                      ? 'Компания'
                                      : 'Неизвестный тип'}
                                </summary>
                                <p>
                                  Источник: {item.source_chat} · {display(item.source_time)} ·{' '}
                                  {item.source_platform === 'telegram'
                                    ? 'Telegram'
                                    : item.source_platform === 'whatsapp'
                                      ? 'WhatsApp'
                                      : 'мессенджер не указан'}
                                </p>
                                <p>
                                  Назначение: {display(subject)} · Цена для передачи: {display(price)} · Выдача:{' '}
                                  {display(delivery)}
                                </p>
                                <p>
                                  Исходная ставка: {display(item.terms.rate_text ?? item.terms.rate)} · Наценка:{' '}
                                  {display(item.markup)} · Условия: {display(item.terms.conditions ?? item.terms.notes)}{' '}
                                  · Ограничения: {display(item.terms.restrictions)}
                                </p>
                                {item.offer_type === 'invoice' && (
                                  <p>
                                    Счёт № {display(invoice.number)} · Предмет: {display(invoice.subject)} · Сумма:{' '}
                                    {display(invoice.amount)} {display(invoice.currency)}
                                  </p>
                                )}
                                {item.reasons.length > 0 && (
                                  <p>
                                    Причины:{' '}
                                    {item.reasons
                                      .map(
                                        (reason) =>
                                          reasonLabels[reason] ??
                                          (/^[a-z0-9_]{1,100}$/.test(reason)
                                            ? reason
                                            : 'требуется дополнительная проверка'),
                                      )
                                      .join('; ')}
                                  </p>
                                )}
                                <p>
                                  НДС компании:{' '}
                                  {companyVat.conflict === true ? 'есть расхождение' : display(companyVat.value)} · НДС
                                  предложения: {display(item.terms.vat)} · Оплата: {display(item.terms.payment)}
                                </p>
                                <p>
                                  Идентификация:{' '}
                                  {(
                                    {
                                      user: 'указано пользователем',
                                      document_or_external: 'документ или внешний источник',
                                      unspecified: 'основание не указано',
                                    } as Record<string, string>
                                  )[String(confirmation.kind)] ?? 'основание не указано'}{' '}
                                  · источник: {display(confirmation.source)} · дата: {display(confirmation.at)}
                                </p>
                                {Object.entries(evidence).map(([field, data]) => {
                                  const info = object(data)
                                  return (
                                    <p key={field}>
                                      Происхождение {provenanceLabels[field] ?? 'условия'}: сообщение{' '}
                                      {display(info.message_id)} · дата {display(info.source_date)} ·{' '}
                                      {info.attribution === 'указано оператором'
                                        ? 'указано оператором'
                                        : 'основание не указано'}{' '}
                                      · цитата: {display(info.quote)}
                                    </p>
                                  )
                                })}
                                {typeof comparison.note === 'string' && <p>Сравнение источников: {comparison.note}</p>}
                                {Array.isArray(item.acknowledged_reasons) && item.acknowledged_reasons.length > 0 && (
                                  <p>
                                    Часть причин отмечена проверенной; условия получателя требуют отдельной проверки.
                                  </p>
                                )}
                                {Boolean(withdrawal.action) && (
                                  <p>
                                    {withdrawal.action === 'replace'
                                      ? 'Заменено'
                                      : withdrawal.action === 'withdraw'
                                        ? 'Снято'
                                        : 'История изменения'}
                                    : {display(withdrawal.reason)} · {display(withdrawal.at)}
                                    {withdrawal.new_term_id
                                      ? ` · новая версия № ${display(withdrawal.new_term_id)}`
                                      : ''}
                                  </p>
                                )}
                              </QueueItem>
                            </li>
                          )
                        })}
                      </ul>
                    ) : (
                      <p>В этой вкладке предложений нет.</p>
                    )}
                    {rows.some((item) => !tabs.includes(item.status)) && (
                      <p>Есть задачи с неизвестным статусом; требуется проверка.</p>
                    )}
                  </>
                )}
              </section>
            )}
          </>
        )}
      />
    </section>
  )
}
