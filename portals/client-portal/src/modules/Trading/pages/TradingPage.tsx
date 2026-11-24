import { TelegramDeliveryHistory } from '../ui/TelegramDeliveryHistory'
import { TelegramComposer, type ComposeSeed } from '../ui/TelegramComposer'
import { TelegramArchive } from '../ui/TelegramArchive'
import { TelegramConnections } from '../ui/TelegramConnections'
import { TelegramSettings } from '../ui/TelegramSettings'
import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { z } from 'zod'
import { useAuth } from '@/core/auth/useAuth'
import {
  cardDraftPrefix,
  lifecycleStorageKey,
  publicTextPrefix,
  storageOwner,
  uploadKey,
  uploadPrefix,
  uploadShareKey,
} from '../model/storageKeys'
import { OfferCard } from '../ui/OfferCard'
import { cardSchema } from '../model/tradingSchema'
import { removePersisted, subscribePersisted, usePersistedSnapshot, usePersistedValue } from '../model/persistedState'
import { CreateOffer } from '../ui/CreateOffer'
import { Lifecycle } from '../ui/Lifecycle'
import { RecipientQueue } from '../ui/RecipientQueue'
import { RegistryReview } from '../ui/RegistryReview'
import { SourcePreview } from '../ui/TransferPreparation'
import { TransferHistory } from '../ui/TransferHistory'
import { useModalFocus } from '../ui/useModalFocus'
import { DocumentUpload, hasAnyDocumentWork } from '../ui/DocumentUpload'
import { createStorageKeys } from '../model/storageKeys'
import '@/shared/workspace.css'
import './trading.css'
import { fetchSources, productGroupsQuery, searchOffers, vatOptionsQuery } from '../api/tradingApi'
import { IconButton } from '../ui/IconButton'
import { unknownLabels } from '../model/unknownLabels'

type Card = z.infer<typeof cardSchema>
type Filters = {
  date: string
  q: string
  source_chat_id: string
  offer_type: string
  category: string
  color: string
  group: string
  vat_condition: string
  max_duration: string
  min_rate: string
  max_rate: string
  rate_type: string
  rate_basis: string
}
function localDate() {
  const d = new Date()
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}
const cleanCardDraft = z
  .object({
    fields: z
      .object({
        subject: z.string().optional(),
        final_rate: z.string().optional(),
        delivery: z.string().optional(),
        bik: z.string().optional(),
        account: z.string().optional(),
      })
      .strict(),
    invoice: z.object({}).strict().optional(),
    base: z
      .object({
        version: z.string().min(1),
        public_revision: z.number().int().nullable(),
        comment_revision: z.number().int().nullable(),
        review_revision: z.number().int().nullable(),
      })
      .strict(),
    blocked: z.literal(false),
    damaged: z.literal(false).optional(),
  })
  .strict()
const publicDraft = z
  .object({
    text: z.string(),
    version: z.string().min(1),
    revision: z.number().int().positive().nullable(),
    blocked: z.literal(false),
  })
  .strict()
const filterUnknown = new Set(['group', 'category', 'color', 'duration', 'rate', 'rate_comparability', 'vat_condition'])
const formatDate = (iso: string) => iso.split('-').reverse().join('.')
export function TradingPage() {
  const { user } = useAuth()
  const [deliveryOperation, setDeliveryOperation] = useState<{ owner: string; id: string } | null>(null)
  const [composeSeed, setComposeSeed] = useState<ComposeSeed | null>(null)
  const client = useQueryClient()
  const pendingOperation = user && sessionStorage.getItem(createStorageKeys(user.clientAccountId, user.userId).pending)
  const [lifecycleCard, setLifecycleCard] = useState<{ owner: string; card: Card } | null>(null)
  const [sourceSelection, setSourceSelection] = useState<{
    owner: string
    date: string
    cards: Card[]
    sequence: number
  } | null>(null)
  const [queueOpen, setQueueOpen] = useState(false)
  const [view, setView] = useState<'source' | 'queue' | 'review' | 'history'>('source')
  const [queueMessage, setQueueMessage] = useState('')
  const [lifecycleRevision, setLifecycleRevision] = useState(0)
  const [reviewOpen, setReviewOpen] = useState(false)
  const [historyOpen, setHistoryOpen] = useState(false)
  const [creating, setCreating] = useState(false)
  const createDialogRef = useRef<HTMLDivElement>(null)
  const createTriggerRef = useRef<HTMLButtonElement>(null)
  const [savedEdit, setSavedEdit] = useState<{ owner: string; card: Card } | null>(null)
  const currentOwner = user ? createStorageKeys(user.clientAccountId, user.userId).draft : ''
  const lifecycleKey = user ? lifecycleStorageKey(storageOwner(user.clientAccountId, user.userId)) : ''
  const lifecyclePending = !!usePersistedValue(lifecycleKey || null)
  const resultKey = user ? createStorageKeys(user.clientAccountId, user.userId).result : null
  const resultRaw = usePersistedValue(resultKey)
  let created: Card | null = null
  if (resultRaw) {
    try {
      const parsed = cardSchema.safeParse(JSON.parse(resultRaw))
      created = parsed?.success ? parsed.data : null
    } catch {
      created = null
    }
  }
  const attachmentKey = user ? createStorageKeys(user.clientAccountId, user.userId).attachmentResultPrefix : null
  const attachmentRaw = usePersistedValue(created && attachmentKey ? attachmentKey + created.term_id : null)
  let hasAttachments = false
  let attachmentFiles: { name: string; size: number }[] | null = null
  if (created && attachmentRaw) {
    hasAttachments = true
    try {
      const parsed = z
        .object({
          termId: z.literal(created.term_id),
          files: z.array(z.object({ name: z.string(), size: z.number().int().positive() })).min(1),
        })
        .safeParse(JSON.parse(attachmentRaw))
      if (parsed.success) attachmentFiles = parsed.data.files
    } catch {
      /* damaged evidence stays visible and requires manual review */
    }
  }
  const { onBackdropMouseDown: onCreateBackdropMouseDown } = useModalFocus({
    open: creating,
    containerRef: createDialogRef,
    returnFocusRef: createTriggerRef,
    // Closing is allowed while the create request is in flight (the result arrives later), but not once the window
    // shows the created offer with its files: its only exit is «Вернуться к предложениям».
    onRequestClose: () => {
      if (!hasAttachments) setCreating(false)
    },
  })
  const attachmentOwner = user ? storageOwner(user.clientAccountId, user.userId) : ''
  const createdUploadKey = created && user ? uploadKey(attachmentOwner, created.date, created.term_id) : ''
  // Uploads and file selections of this owner (the sets live in DocumentUpload and announce every change).
  const fileWork = usePersistedSnapshot(() => hasAnyDocumentWork(attachmentOwner))
  const createdUpload = usePersistedValue(createdUploadKey || null)
  const createdShare = usePersistedValue(createdUploadKey ? uploadShareKey(createdUploadKey) : null)
  const attachmentBusy = !!createdUploadKey && (!!createdUpload || !!createdShare || fileWork)
  useEffect(
    () =>
      subscribePersisted((key) => {
        // A creation that ends after its form was closed (or replaced by the form of a remounted page) cannot call
        // onCreated: the announced result closes the form and resets the list. onCreated does the same for a live form.
        if (resultKey && key === resultKey && sessionStorage.getItem(resultKey)) {
          setCreating(false)
          void client.resetQueries({ queryKey: ['trading-search'] })
        }
      }),
    [resultKey, client],
  )
  const [draft, setDraft] = useState<Filters>(() => ({
    date: localDate(),
    q: '',
    source_chat_id: '',
    offer_type: '',
    category: '',
    color: '',
    group: '',
    vat_condition: '',
    max_duration: '',
    min_rate: '',
    max_rate: '',
    rate_type: '',
    rate_basis: '',
  }))
  useEffect(() => {
    setLifecycleCard(null)
  }, [draft.date, currentOwner])
  const [filters, setFilters] = useState(draft)
  const [validation, setValidation] = useState('')
  // Requests the list again after a write, also for unchanged filters. The entries are reset, not just invalidated:
  // the old list and a previous error are dropped, so the page shows loading until the new answer arrives (as it did
  // when every request had its own revision) and an equal answer still counts as "received later" (see deferredResults).
  const refreshSearch = useCallback(() => void client.resetQueries({ queryKey: ['trading-search'] }), [client])
  // Applying filters: only the entry of the applied filters is reset, so the previous filters are not requested once
  // more and a list cached for these filters is not shown before the answer.
  const applySearch = (applied: Filters) => void client.resetQueries({ queryKey: ['trading-search', applied] })
  const groups = useQuery(productGroupsQuery)
  const vatOptions = useQuery(vatOptionsQuery)
  const sourceQuery = useQuery({
    queryKey: ['trading-sources', draft.date],
    queryFn: ({ signal }) => fetchSources(draft.date, signal),
    enabled: !!draft.date,
  })
  const results = useQuery({
    queryKey: ['trading-search', filters],
    refetchOnMount: 'always',
    queryFn: ({ signal }) => searchOffers(filters, signal),
    enabled: !!filters.date,
  })
  // The confirmation of a created offer is a notice that goes by itself; only an offer with files to check keeps
  // its block until the files are checked.
  const createdTerm = created?.term_id
  useEffect(() => {
    if (createdTerm === undefined || hasAttachments || !resultKey) return
    const timer = setTimeout(() => removePersisted(resultKey), 8000)
    return () => clearTimeout(timer)
  }, [createdTerm, hasAttachments, resultKey])
  // The offer cards get this and the handlers below through memoized props: they must not change on a keystroke.
  const handoffOwner = user ? storageOwner(user.clientAccountId, user.userId) : ''
  const invalidateHandoff = useCallback(() => {
    if (hasAnyDocumentWork(handoffOwner)) {
      setQueueMessage('Завершите работу с выбранными файлами перед изменением выбора.')
      return false
    }
    if (!sourceSelection) return true
    setSourceSelection(null)
    setQueueMessage('Выбор для получателя сброшен; проверьте предложения заново.')
    return true
  }, [handoffOwner, sourceSelection])
  const withdrawCard = useCallback(
    (item: Card) => setLifecycleCard({ owner: currentOwner, card: item }),
    [currentOwner],
  )
  const cardSaved = useCallback(
    (item: Card) => {
      setSavedEdit({ owner: currentOwner, card: item })
      refreshSearch()
    },
    [currentOwner, refreshSearch],
  )
  const [searchHeld, setSearchHeld] = useState(false)
  const searchScope = JSON.stringify([currentOwner, filters])
  const previousResults = useRef<{ scope: string; data: typeof results.data }>({ scope: '', data: undefined })
  if (previousResults.current.scope !== searchScope)
    previousResults.current = { scope: searchScope, data: results.data }
  else if (!fileWork && !searchHeld && results.data) previousResults.current.data = results.data
  const shownResults =
    fileWork || searchHeld || results.isFetching || results.isError ? previousResults.current.data : results.data
  const deferredResults =
    fileWork && (results.isError || (!!results.data && results.data !== previousResults.current.data))
  useEffect(() => {
    if (deferredResults) setSearchHeld(true)
  }, [deferredResults])
  const refreshResults = () => {
    if (hasAnyDocumentWork(attachmentOwner)) {
      setQueueMessage('Завершите работу с выбранными файлами перед обновлением предложений.')
      return
    }
    const prefixes = [
      cardDraftPrefix(attachmentOwner, filters.date),
      publicTextPrefix(attachmentOwner, filters.date),
      uploadPrefix(attachmentOwner, filters.date),
    ]
    if (
      Object.keys(sessionStorage).some((key) => {
        const index = prefixes.findIndex((prefix) => key.startsWith(prefix))
        if (index < 0) return false
        if (index === 2) return true
        try {
          const value = JSON.parse(sessionStorage.getItem(key) ?? 'null')
          if (index === 0) {
            const parsed = cleanCardDraft.safeParse(value)
            if (!parsed.success) return true
            const fields = Object.entries(parsed.data.fields)
            if (!fields.length) return false
            const term = Number(key.slice(prefixes[0].length))
            const card = shownResults?.results.find((item) => item.term_id === term)
            if (!card || card.version !== parsed.data.base.version) return true
            const terms = card.terms
            const invoice =
              card.invoice && typeof card.invoice === 'object' ? (card.invoice as Record<string, unknown>) : {}
            return fields.some(([name, value]) => {
              if (Object.prototype.hasOwnProperty.call(card.client_fields, name))
                return String(card.client_fields[name] ?? '') !== value
              const fallback =
                name === 'subject'
                  ? (terms.purpose ?? terms.purposes ?? terms.assignment ?? terms.category ?? invoice.subject)
                  : name === 'final_rate'
                    ? (card.final_rate ?? terms.recipient_rate ?? terms.final_rate ?? terms.price)
                    : name === 'delivery'
                      ? (terms.delivery ?? terms.delivery_time ?? terms.duration_text ?? terms.duration ?? terms.term)
                      : ''
              return (typeof fallback === 'string' || typeof fallback === 'number' ? String(fallback) : '') !== value
            })
          }
          const parsed = publicDraft.safeParse(value)
          const term = Number(key.slice(prefixes[1].length))
          const card = shownResults?.results.find((item) => item.term_id === term)
          const text = card?.public_text
          return (
            !parsed.success ||
            !card ||
            !text ||
            typeof text !== 'object' ||
            !('text' in text) ||
            !('revision' in text) ||
            parsed.data.text !== text.text ||
            parsed.data.version !== card.version ||
            parsed.data.revision !== text.revision
          )
        } catch {
          return true
        }
      })
    ) {
      setQueueMessage('Сохраните или завершите работу с черновиками карточек перед обновлением предложений.')
      return
    }
    if (!draft.date) {
      setValidation('Укажите дату.')
      return
    }
    if ((draft.min_rate.trim() || draft.max_rate.trim()) && (!draft.rate_type.trim() || !draft.rate_basis.trim())) {
      setValidation('Для числового фильтра ставки укажите тип и основание ставки.')
      return
    }
    setValidation('')
    setSearchHeld(false)
    setQueueMessage('')
    setSourceSelection(null)
    const applied = Object.fromEntries(Object.entries(draft).map(([key, value]) => [key, value.trim()])) as Filters
    setFilters(applied)
    applySearch(applied)
    void sourceQuery.refetch()
  }
  const change = (key: keyof Filters, value: string) => {
    if (!invalidateHandoff()) return
    setDraft((old) => ({ ...old, [key]: value, ...(key === 'date' ? { source_chat_id: '' } : {}) }))
  }
  const apply = (source: Filters) => {
    if ((source.min_rate.trim() || source.max_rate.trim()) && (!source.rate_type.trim() || !source.rate_basis.trim())) {
      setValidation('Для числового фильтра ставки укажите тип и основание ставки.')
      return
    }
    setValidation('')
    const applied = Object.fromEntries(Object.entries(source).map(([key, value]) => [key, value.trim()])) as Filters
    setFilters(applied)
    applySearch(applied)
  }
  const submit = (event: FormEvent) => {
    event.preventDefault()
    if (!invalidateHandoff()) return
    apply(draft)
  }
  // A new date is applied at once: the list below belongs to the date above it, not to the last press of «Найти».
  const changeDate = (value: string) => {
    if (!invalidateHandoff()) return
    const next = { ...draft, date: value, source_chat_id: '' }
    setDraft(next)
    if (value) apply(next)
  }
  const reset = () => {
    if (!invalidateHandoff()) return
    const clean = {
      ...draft,
      q: '',
      source_chat_id: '',
      offer_type: '',
      category: '',
      color: '',
      group: '',
      vat_condition: '',
      max_duration: '',
      min_rate: '',
      max_rate: '',
      rate_type: '',
      rate_basis: '',
    }
    setDraft(clean)
    setFilters(clean)
    applySearch(clean)
    setValidation('')
  }
  return (
    <section className="trading-page workspace-page">
      <div className="page-heading">
        <div>
          <div className="eyebrow">Рабочее пространство</div>
          <h1>Предложения и передачи</h1>
          <p className="subheading">
            Просмотрите предложения по источникам, затем выберите чат-получатель для подготовки передачи.
          </p>
        </div>
        <label className="date-control">
          Дата
          <input type="date" required value={draft.date} onChange={(e) => changeDate(e.target.value)} />
        </label>
      </div>
      <TelegramSettings />
      <TelegramArchive />
      <TelegramComposer
        key={user ? `compose:${storageOwner(user.clientAccountId, user.userId)}` : 'compose'}
        owner={user ? storageOwner(user.clientAccountId, user.userId) : null}
        seed={composeSeed}
        onOpenOperation={(id) => {
          if (user) setDeliveryOperation({ owner: storageOwner(user.clientAccountId, user.userId), id })
        }}
      />
      {user && (
        <TelegramDeliveryHistory
          key={`history:${storageOwner(user.clientAccountId, user.userId)}`}
          owner={storageOwner(user.clientAccountId, user.userId)}
          selectedId={
            deliveryOperation?.owner === storageOwner(user.clientAccountId, user.userId) ? deliveryOperation.id : null
          }
          onSelect={(id) =>
            setDeliveryOperation(id ? { owner: storageOwner(user.clientAccountId, user.userId), id } : null)
          }
        />
      )}
      <TelegramConnections
        key={user ? `connections:${storageOwner(user.clientAccountId, user.userId)}` : 'connections'}
        owner={user ? storageOwner(user.clientAccountId, user.userId) : null}
        onCompose={(sourceId, recipientIds) => {
          if (user)
            setComposeSeed({
              owner: storageOwner(user.clientAccountId, user.userId),
              nonce: crypto.randomUUID(),
              sourceId,
              recipientIds,
            })
        }}
      />
      <div className="context-note">
        <strong>История загружена не полностью.</strong> Наличие записей не подтверждает актуальность предложений.
        Готовность к передаче проверяется отдельно; текст и файлы отправляются вручную.
      </div>
      <nav className="workspace-nav" aria-label="Разделы торговли">
        {(
          [
            ['source', 'Предложения по источникам'],
            ['queue', 'Чаты-получатели'],
            ['review', 'Проверка файлов'],
            ['history', 'История'],
          ] as const
        ).map(([target, label]) => (
          <button
            key={target}
            type="button"
            aria-current={view === target ? 'page' : undefined}
            onClick={() => {
              const owner = user ? storageOwner(user.clientAccountId, user.userId) : ''
              if (target !== view && hasAnyDocumentWork(owner)) {
                setQueueMessage('Завершите работу с выбранными файлами перед сменой раздела.')
                return
              }
              setQueueMessage('')
              if (target === 'queue') setQueueOpen(true)
              if (target === 'review') setReviewOpen(true)
              if (target === 'history') setHistoryOpen(true)
              setView(target)
            }}
          >
            {label}
          </button>
        ))}
      </nav>
      {queueMessage && <p role="status">{queueMessage}</p>}
      <div hidden={view !== 'queue'}>
        {queueOpen && (
          <RecipientQueue
            key={sourceSelection?.owner === currentOwner ? sourceSelection.sequence : 0}
            sourceSelection={sourceSelection?.owner === currentOwner ? sourceSelection : null}
            lifecycleRevision={lifecycleRevision}
            initialDate={sourceSelection?.owner === currentOwner ? sourceSelection.date : draft.date}
            onWithdraw={(card) => {
              setLifecycleCard({ owner: currentOwner, card })
              setView('source')
            }}
            lifecyclePending={lifecyclePending}
          />
        )}
      </div>
      <div hidden={view !== 'review'}>
        {reviewOpen && currentOwner && <RegistryReview key={currentOwner} owner={currentOwner} />}
      </div>
      <div hidden={view !== 'history'}>
        {historyOpen && currentOwner && <TransferHistory owner={currentOwner} autoOpen active={view === 'history'} />}
      </div>
      <div hidden={view !== 'source'}>
        <div className="trading-source-actions">
          <Lifecycle
            date={draft.date}
            selected={lifecycleCard?.owner === currentOwner ? lifecycleCard.card : null}
            onClear={() => setLifecycleCard(null)}
            onUpdated={() => {
              refreshSearch()
              setLifecycleRevision((revision) => revision + 1)
            }}
          />
          {!creating && pendingOperation && (
            <p role="status">
              Есть незавершённая попытка создания предложения. Откройте форму, чтобы повторить её с прежними данными.
            </p>
          )}
          {!creating && (
            <button
              ref={createTriggerRef}
              type="button"
              className="icon-btn icon-btn-plus icon-add"
              aria-label="Новое предложение"
              title="Создать предложение"
              disabled={hasAttachments}
              onClick={() => setCreating(true)}
            >
              <svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true" focusable="false">
                <path d="M12 5v14M5 12h14" />
              </svg>
            </button>
          )}
          <IconButton icon="refresh" label="Обновить предложения" onClick={refreshResults} />
        </div>
        {creating && (
          <div className="dialog-backdrop create-offer-backdrop" onMouseDown={onCreateBackdropMouseDown}>
            <div
              className="create-offer-dialog"
              tabIndex={-1}
              role="dialog"
              aria-modal="true"
              aria-labelledby="trading-create-offer-title"
              ref={createDialogRef}
            >
              <CreateOffer
                date={draft.date}
                onClose={() => setCreating(false)}
                onCreated={(date, item) => {
                  void item
                  const clean = {
                    ...draft,
                    date,
                    q: '',
                    source_chat_id: '',
                    offer_type: '',
                    category: '',
                    color: '',
                    group: '',
                    vat_condition: '',
                    max_duration: '',
                    min_rate: '',
                    max_rate: '',
                    rate_type: '',
                    rate_basis: '',
                  }
                  setDraft(clean)
                  setFilters(clean)
                  applySearch(clean)
                  setCreating(false)
                }}
              />
            </div>
          </div>
        )}
        {savedEdit?.owner === currentOwner && (
          <div role="status">
            Поля сохранены: {savedEdit.card.company}. Проверьте текст для клиента после изменения полей.{' '}
            <IconButton icon="close" label="Закрыть уведомление" onClick={() => setSavedEdit(null)} />
          </div>
        )}
        {created && hasAttachments && (
          <section className="card created-offer">
            <header className="created-offer-head">
              <h2>Предложение создано: {created.company}</h2>
              <IconButton icon="close" label="Закрыть результат" disabled />
            </header>
            <>
              <p>При создании были выбраны файлы. Сверьте документы; после перезагрузки файлы нужно выбрать заново.</p>
              {attachmentFiles ? (
                <ul>
                  {attachmentFiles.map((file, index) => (
                    <li key={index}>
                      {file.name} · {file.size} байт
                    </li>
                  ))}
                </ul>
              ) : (
                <p role="alert">Сведения о выбранных файлах повреждены. Проверьте документы вручную.</p>
              )}
              <DocumentUpload card={created} onUpdated={() => {}} />
              <button
                type="button"
                disabled={attachmentBusy}
                onClick={() => {
                  if (attachmentKey) removePersisted(attachmentKey + created.term_id)
                }}
              >
                Сверил выбранные файлы и продолжить
              </button>
            </>
          </section>
        )}
        {created && !hasAttachments && (
          <div className="created-toast" role="status">
            <div className="created-toast-text">
              <strong>Предложение создано: {created.company}</strong>
              {created.unknown.length > 0 && (
                <span>
                  Требует проверки:{' '}
                  {created.unknown.map((x) => unknownLabels[x] ?? 'требуется дополнительная проверка').join(', ')}
                </span>
              )}
            </div>
            <button
              type="button"
              className="secondary"
              onClick={() => {
                if (filters.date !== created.date) changeDate(created.date)
                else document.getElementById(`offer-${created.term_id}`)?.scrollIntoView?.({ block: 'center' })
              }}
            >
              {filters.date === created.date ? 'Показать' : `Показать за ${formatDate(created.date)}`}
            </button>
            <IconButton
              icon="close"
              label="Закрыть результат"
              onClick={() => {
                if (resultKey) removePersisted(resultKey)
              }}
            />
          </div>
        )}
        <form className="card trading-filters" onSubmit={submit}>
          <label className="filter-search">
            Поиск
            <span className="filter-search-row">
              <input
                type="search"
                value={draft.q}
                onChange={(e) => change('q', e.target.value)}
                placeholder="Название компании или ИНН"
              />
              <button type="submit">Найти</button>
            </span>
          </label>
          <label className="filter-source">
            Источник
            <select
              value={draft.source_chat_id}
              onChange={(e) => change('source_chat_id', e.target.value)}
              disabled={sourceQuery.isPending || sourceQuery.isError}
            >
              <option value="">Все источники</option>
              {sourceQuery.data?.map((source) => (
                <option key={source.id} value={source.id}>
                  {source.name} · {source.count}
                </option>
              ))}
            </select>
            {sourceQuery.data?.length === 0 && (
              <small className="helper">
                Источник появляется, когда в чате есть предложение за выбранную дату. За {formatDate(draft.date)}{' '}
                предложений нет: создайте предложение («+») или выберите другую дату.
              </small>
            )}
          </label>
          {sourceQuery.isError && (
            <p role="alert">
              Не удалось загрузить источники.{' '}
              <button
                type="button"
                className="secondary"
                onClick={() => {
                  void sourceQuery.refetch()
                }}
              >
                Повторить
              </button>
            </p>
          )}
          <label className="filter-type">
            Тип предложения
            <select value={draft.offer_type} onChange={(e) => change('offer_type', e.target.value)}>
              <option value="">Все</option>
              <option value="company">Компании</option>
              <option value="invoice">Оплата счёта</option>
            </select>
          </label>
          <details className="trading-extra-filters">
            <summary>Дополнительные фильтры</summary>
            <div className="trading-extra-grid">
              <label>
                Назначение
                <input value={draft.category} onChange={(e) => change('category', e.target.value)} />
              </label>
              <label>
                Светофор
                <select value={draft.color} onChange={(e) => change('color', e.target.value)}>
                  <option value="">Любой</option>
                  <option value="green">🟢 Зелёный</option>
                  <option value="yellow">🟡 Жёлтый</option>
                </select>
              </label>
              <label>
                Товарная группа
                <select
                  value={draft.group}
                  onChange={(e) => change('group', e.target.value)}
                  disabled={groups.isPending || groups.isError}
                >
                  <option value="">Все группы</option>
                  {groups.data?.map((value) => <option key={value}>{value}</option>)}
                </select>
              </label>
              {groups.isError && (
                <p role="alert">
                  Не удалось загрузить товарные группы.{' '}
                  <button
                    type="button"
                    className="secondary"
                    onClick={() => {
                      void groups.refetch()
                    }}
                  >
                    Повторить группы
                  </button>
                </p>
              )}
              <label>
                Условия НДС предложения
                <select
                  value={draft.vat_condition}
                  onChange={(e) => change('vat_condition', e.target.value)}
                  disabled={vatOptions.isPending || vatOptions.isError}
                >
                  <option value="">Все условия</option>
                  {vatOptions.data?.map((value) => <option key={value}>{value}</option>)}
                </select>
              </label>
              {vatOptions.isError && (
                <p role="alert">
                  Не удалось загрузить условия НДС.{' '}
                  <button
                    type="button"
                    className="secondary"
                    onClick={() => {
                      void vatOptions.refetch()
                    }}
                  >
                    Повторить НДС
                  </button>
                </p>
              )}
              <label>
                Срок не более, календарных дней
                <input
                  type="number"
                  min="0"
                  step="any"
                  value={draft.max_duration}
                  onChange={(e) => change('max_duration', e.target.value)}
                />
              </label>
              <label>
                Исходная ставка не менее, %
                <input
                  type="number"
                  min="0"
                  step="any"
                  value={draft.min_rate}
                  onChange={(e) => change('min_rate', e.target.value)}
                />
              </label>
              <label>
                Исходная ставка не более, %
                <input
                  type="number"
                  min="0"
                  step="any"
                  value={draft.max_rate}
                  onChange={(e) => change('max_rate', e.target.value)}
                />
              </label>
              <label>
                Тип ставки
                <input value={draft.rate_type} onChange={(e) => change('rate_type', e.target.value)} />
              </label>
              <label>
                Основание ставки
                <input value={draft.rate_basis} onChange={(e) => change('rate_basis', e.target.value)} />
              </label>
              <p>
                Совпадение группы не подтверждает конкретное назначение. Неполные и несопоставимые условия показываются
                как возможные совпадения.
              </p>
            </div>
          </details>
          <div className="filter-actions">
            <button type="button" className="secondary" onClick={reset}>
              Сбросить фильтры
            </button>
          </div>
        </form>
        {validation && <p role="alert">{validation}</p>}
        {!validation && results.isFetching && <p role="status">Загружаем предложения…</p>}
        {!validation && (results.isError || searchHeld || deferredResults) && (
          <p role="alert">
            Не удалось загрузить предложения или они могли измениться. Завершите работу с выбранными файлами и обновите
            список.{' '}
            <button type="button" className="secondary" onClick={refreshResults}>
              Повторить
            </button>
          </p>
        )}
        {!validation && shownResults && (
          <SourcePreview
            key={currentOwner}
            active={view === 'source'}
            onSelectionChange={invalidateHandoff}
            owner={currentOwner}
            date={filters.date}
            cards={shownResults.results}
            onChooseRecipient={(cards) => {
              const owner = user ? storageOwner(user.clientAccountId, user.userId) : ''
              if (hasAnyDocumentWork(owner)) {
                setQueueMessage('Завершите работу с выбранными файлами перед сменой очереди.')
                return
              }
              setSourceSelection((old) => ({
                owner: currentOwner,
                date: filters.date,
                cards,
                sequence: (old?.sequence ?? 0) + 1,
              }))
              setQueueMessage('Выберите получателя и проверьте доступность предложений в очереди.')
              setQueueOpen(true)
              setView('queue')
            }}
            renderCards={(selection) => (
              <>
                <details className="trading-applied-filters">
                  <summary>Параметры поиска</summary>
                  <p>
                    Параметры поиска: дата {filters.date}; запрос {filters.q || 'все'}; источник{' '}
                    {filters.source_chat_id
                      ? draft.date === filters.date
                        ? (sourceQuery.data?.find((source) => String(source.id) === filters.source_chat_id)?.name ??
                          filters.source_chat_id)
                        : filters.source_chat_id
                      : 'все'}
                    ; тип{' '}
                    {filters.offer_type === 'company'
                      ? 'компании'
                      : filters.offer_type === 'invoice'
                        ? 'оплата счёта'
                        : 'все'}
                    ; назначение {filters.category || 'любое'}; группа {filters.group || 'все'}; НДС{' '}
                    {filters.vat_condition || 'все'}; срок до {filters.max_duration || 'не задан'}; ставка от{' '}
                    {filters.min_rate || 'не задана'} до {filters.max_rate || 'не задана'}; тип ставки{' '}
                    {filters.rate_type || 'не задан'}; основание {filters.rate_basis || 'не задано'}; светофор{' '}
                    {filters.color === 'green' ? 'зелёный' : filters.color === 'yellow' ? 'жёлтый' : 'любой'}.
                  </p>
                </details>
                {shownResults.results.length === 0 ? (
                  <p>Ничего не найдено за выбранную дату.</p>
                ) : (
                  <>
                    {[
                      ['Предложения', (card: Card) => card.unknown.length === 0 && card.match === 'full'],
                      [
                        'Предложения с вопросами на проверке',
                        (card: Card) => card.unknown.length > 0 && !card.unknown.some((x) => filterUnknown.has(x)),
                      ],
                      [
                        'Соответствие фильтрам не установлено',
                        (card: Card) =>
                          card.unknown.some((x) => filterUnknown.has(x)) ||
                          (card.match === 'possible' && card.unknown.length === 0),
                      ],
                    ].map(([title, predicate]) => {
                      const cards = shownResults.results.filter(predicate as (card: Card) => boolean)
                      return (
                        cards.length > 0 && (
                          <section key={title as string}>
                            <h2>
                              {title as string} · {cards.length}
                            </h2>
                            <ul className="trading-list">
                              {cards.map((card) => (
                                <OfferCard
                                  key={card.term_id}
                                  card={card}
                                  cardStale={results.isError || searchHeld || deferredResults}
                                  highlight={created?.term_id === card.term_id}
                                  selected={selection.checked(card.term_id)}
                                  selectionDisabled={selection.disabled(card.term_id)}
                                  onSelect={selection.toggle}
                                  lifecyclePending={lifecyclePending}
                                  onWithdraw={withdrawCard}
                                  onUpdated={refreshSearch}
                                  onSaved={cardSaved}
                                />
                              ))}
                            </ul>
                          </section>
                        )
                      )
                    })}
                  </>
                )}
              </>
            )}
          />
        )}
      </div>
    </section>
  )
}
