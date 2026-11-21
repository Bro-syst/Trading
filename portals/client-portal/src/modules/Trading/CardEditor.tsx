import { useEffect, useRef, useState, type FormEvent } from 'react'
import { z } from 'zod'
import { useQuery } from '@tanstack/react-query'
import { useAuth } from '@/core/auth/useAuth'
import { apiClient } from '@/core/api/apiClient'
import { decodeApiResponse, type ApiError } from '@/core/api/errors'
import { cardSchema } from './tradingSchema'
import { CardDetails } from './CardDetails'
import { unknownLabels } from './unknownLabels'
import { bankKeyLabels, bankKeyStatus } from './bankKey'
import { cardDraftKey, storageOwner } from './storageKeys'

type Card = z.infer<typeof cardSchema>
type Fields = Partial<Record<'subject' | 'final_rate' | 'delivery' | 'bik' | 'account', string>>
type InvoiceField = 'number' | 'date' | 'amount' | 'currency' | 'due_date' | 'subject' | 'vat' | 'description'
type Revision = {
  version: string
  public_revision: number | null
  comment_revision: number | null
  review_revision: number | null
}
type Saved = {
  offerType?: 'company' | 'invoice'
  fields: Fields
  invoice?: Partial<Record<InvoiceField, string>>
  base: Revision
  blocked: boolean
  damaged?: boolean
  comment?: string
  review?: boolean
  groups?: string[]
  color?: string | null
  companyName?: string
  companyInn?: string
  companyVat?: string
  sourceRate?: string
  markup?: string
  vat?: string
}
const schema = cardSchema.extend({
  version: z.string().min(1),
  public_text: z.object({ revision: z.number().int().nullable() }).passthrough(),
  client_comment: z.object({ revision: z.number().int().nullable() }).passthrough(),
  operator_review: z.object({ revision: z.number().int().nullable() }).passthrough(),
})
type EditableCard = z.infer<typeof schema>
function revision(item: EditableCard): Revision {
  return {
    version: item.version,
    public_revision: item.public_text.revision,
    comment_revision: item.client_comment.revision,
    review_revision: item.operator_review.revision,
  }
}
function fieldValue(card: EditableCard, name: keyof Fields): string {
  if (Object.prototype.hasOwnProperty.call(card.client_fields, name)) return String(card.client_fields[name] ?? '')
  const term = card.terms
  const value =
    name === 'subject'
      ? (term.purpose ??
        term.purposes ??
        term.assignment ??
        term.category ??
        (card.invoice && typeof card.invoice === 'object' ? (card.invoice as Record<string, unknown>).subject : null))
      : name === 'final_rate'
        ? (card.final_rate ?? term.recipient_rate ?? term.final_rate ?? term.price)
        : name === 'delivery'
          ? (term.delivery ?? term.delivery_time ?? term.duration_text ?? term.duration ?? term.term)
          : ''
  return typeof value === 'string' || typeof value === 'number' ? String(value) : ''
}
const savedSchema = z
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
    invoice: z
      .object({
        number: z.string().optional(),
        date: z.string().optional(),
        amount: z.string().optional(),
        currency: z.string().optional(),
        due_date: z.string().optional(),
        subject: z.string().optional(),
        vat: z.string().optional(),
        description: z.string().optional(),
      })
      .strict()
      .optional(),
    base: z
      .object({
        version: z.string().min(1),
        public_revision: z.number().int().nullable(),
        comment_revision: z.number().int().nullable(),
        review_revision: z.number().int().nullable(),
      })
      .strict(),
    blocked: z.boolean(),
    damaged: z.boolean().optional(),
    offerType: z.enum(['company', 'invoice']).optional(),
    comment: z.string().optional(),
    review: z.boolean().optional(),
    groups: z.array(z.string()).optional(),
    color: z.string().nullable().optional(),
    companyName: z.string().optional(),
    companyInn: z.string().optional(),
    companyVat: z.string().optional(),
    sourceRate: z.string().optional(),
    markup: z.string().optional(),
    vat: z.string().optional(),
  })
  .strict()
function canDiscard(key: string, saved: Saved) {
  try {
    const raw = sessionStorage.getItem(key)
    if (!raw) return false
    const parsed = savedSchema.safeParse(JSON.parse(raw))
    const local = savedSchema.safeParse(saved)
    return (
      parsed.success &&
      local.success &&
      JSON.stringify(parsed.data) === JSON.stringify(local.data) &&
      !parsed.data.blocked &&
      !parsed.data.damaged
    )
  } catch {
    return false
  }
}
function readDraft(key: string, card: EditableCard): Saved {
  const raw = sessionStorage.getItem(key)
  if (raw === null) return { fields: {}, base: revision(card), blocked: false }
  try {
    const parsed = savedSchema.safeParse(JSON.parse(raw))
    if (parsed.success) return parsed.data as Saved
  } catch {
    /* fail closed */
  }
  return { fields: {}, base: revision(card), blocked: true, damaged: true }
}
const cardInflight = new Set<string>()
export function CardEditor({ card, onSaved }: { card: Card; onSaved: (card: Card) => void }) {
  const { user } = useAuth()
  const parsed = schema.safeParse(card)
  if (
    !user ||
    !parsed.success ||
    !['company', 'invoice'].includes(card.offer_type) ||
    (card.offer_type === 'invoice' && !z.object({ id: z.number().int().positive() }).safeParse(card.invoice).success)
  )
    return null
  const key = cardDraftKey(storageOwner(user.clientAccountId, user.userId), card.date, card.term_id)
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
  const [saved, setSaved] = useState(() => readDraft(storageKey, card))
  const vatOptions = useQuery({
    queryKey: ['trading-vat'],
    queryFn: async ({ signal }) => {
      const response = await apiClient.get('/api/client/v1/trading/vat-options', { signal })
      return decodeApiResponse(response, (data) => z.object({ values: z.array(z.string()) }).parse(data).values)
    },
  })
  const groupOptions = useQuery({
    queryKey: ['trading-groups'],
    queryFn: async ({ signal }) => {
      const response = await apiClient.get('/api/client/v1/trading/product-groups', { signal })
      return decodeApiResponse(response, (data) => z.object({ groups: z.array(z.string()) }).parse(data).groups)
    },
  })
  const [latest, setLatest] = useState<EditableCard | null>(null)
  const [view, setView] = useState(card)
  const alive = useRef(true)
  useEffect(() => {
    alive.current = true
    return () => {
      alive.current = false
    }
  }, [])
  const [busy, setBusy] = useState(false)
  const lock = useRef(false)
  const [message, setMessage] = useState('')
  const [external, setExternal] = useState(false)
  const [, updateFlight] = useState(0)
  const observed = useRef(sessionStorage.getItem(storageKey))
  const announce = () => window.dispatchEvent(new CustomEvent('trading-card-draft-changed', { detail: storageKey }))
  useEffect(() => {
    const listener = (event: Event) => {
      if ((event as CustomEvent).detail !== storageKey) return
      if (sessionStorage.getItem(storageKey) !== observed.current) setExternal(true)
      updateFlight((value) => value + 1)
    }
    window.addEventListener('trading-card-draft-changed', listener)
    return () => window.removeEventListener('trading-card-draft-changed', listener)
  }, [storageKey])
  const persist = (next: Saved) => {
    if (
      external ||
      sessionStorage.getItem(storageKey) !== observed.current ||
      (cardInflight.has(storageKey) && !lock.current)
    ) {
      setExternal(true)
      setMessage('Черновик изменился в другой карточке. Сверьте текущий черновик перед продолжением.')
      return false
    }
    const raw = JSON.stringify(next)
    sessionStorage.setItem(storageKey, raw)
    observed.current = raw
    setSaved(next)
    announce()
    return true
  }
  const reloadDraft = () => {
    if (cardInflight.has(storageKey) || lock.current) return
    const raw = sessionStorage.getItem(storageKey)
    observed.current = raw
    setSaved(readDraft(storageKey, view))
    setLatest(null)
    setExternal(false)
    setMessage('Показан текущий черновик. Проверьте ввод и при необходимости сверьте карточку с сервером.')
  }
  const change = (name: keyof Fields, value: string) =>
    persist({ ...saved, fields: { ...saved.fields, [name]: value } })
  const refresh = async () => {
    if (lock.current || external || cardInflight.has(storageKey)) return
    lock.current = true
    setLatest(null)
    setBusy(true)
    setMessage('')
    try {
      const response = await apiClient.get('/api/client/v1/trading/search', { params: { date: card.date } })
      const list = decodeApiResponse(response, (data) => z.object({ results: z.array(cardSchema) }).parse(data).results)
      const found = list.find((item) => item.term_id === card.term_id)
      const checked = schema.safeParse(found)
      if (
        !checked.success ||
        !['company', 'invoice'].includes(checked.data.offer_type) ||
        (checked.data.offer_type === 'invoice' &&
          (!z.object({ id: z.number().int().positive() }).safeParse(checked.data.invoice).success ||
            (view.offer_type === 'invoice' &&
              (checked.data.invoice as { id: number }).id !== (view.invoice as { id: number }).id)))
      ) {
        setLatest(null)
        setMessage('Предложение недоступно. Черновик сохранён; повторное сохранение заблокировано.')
        return
      }
      setLatest(checked.data)
      setMessage('Сверьте актуальные данные с вашим вводом перед продолжением.')
    } catch {
      setMessage('Не удалось обновить карточку. Черновик сохранён.')
    } finally {
      lock.current = false
      setBusy(false)
    }
  }
  const submit = async (event: FormEvent) => {
    event.preventDefault()
    if (
      external ||
      cardInflight.has(storageKey) ||
      lock.current ||
      saved.blocked ||
      (!Object.keys(saved.fields).length &&
        !Object.keys(saved.invoice ?? {}).length &&
        saved.offerType === undefined &&
        saved.comment === undefined &&
        saved.review === undefined &&
        saved.groups === undefined &&
        saved.color === undefined &&
        saved.companyName === undefined &&
        saved.companyInn === undefined &&
        saved.companyVat === undefined &&
        saved.sourceRate === undefined &&
        saved.markup === undefined &&
        saved.vat === undefined)
    )
      return
    const changes: {
      offer_type?: 'company' | 'invoice'
      invoice?: Record<string, string | null>
      client_fields?: Record<string, string | null>
      client_comment?: string
      review?: boolean
      source_rate?: string | null
      markup?: string
      vat_condition?: string
      company?: { name: string; inn: string | null }
      company_vat?: string
      classification?: { groups: string[]; color: string | null; groups_changed: boolean; color_changed: boolean }
    } = {}
    if (saved.offerType !== undefined) changes.offer_type = saved.offerType
    if (Object.keys(saved.invoice ?? {}).length && view.offer_type === 'company' && saved.offerType !== 'invoice') {
      setMessage('Данные счёта сохранены в черновике. Выберите тип «Оплата счёта» или явно удалите изменения счёта.')
      return
    }
    const values = Object.fromEntries(Object.entries(saved.fields).map(([key, value]) => [key, value.trim() || null]))
    if (
      (values.bik && !/^\d{9}$/.test(values.bik)) ||
      (values.account && !/^\d{20}$/.test(values.account)) ||
      (values.final_rate && !/^\d{1,6}([.,]\d{1,6})?$/.test(values.final_rate))
    ) {
      setMessage('Проверьте цену, БИК и расчётный счёт.')
      return
    }
    const sourceRate = saved.sourceRate === undefined ? String(view.terms.rate ?? '') : saved.sourceRate.trim()
    if (saved.sourceRate !== undefined && sourceRate && !/^\d{1,6}(?:[.,]\d{1,6})?$/.test(sourceRate)) {
      setMessage('Исходная ставка должна быть неотрицательным числом.')
      return
    }
    if (saved.markup !== undefined && (!saved.markup.trim() || !sourceRate)) {
      setMessage('Для наценки укажите число и исходную ставку.')
      return
    }
    if (saved.vat !== undefined && (!vatOptions.data || !vatOptions.data.includes(saved.vat))) {
      setMessage('Не удалось подтвердить выбранное условие НДС.')
      return
    }
    const companyName = (saved.companyName ?? view.company).trim()
    const companyInn = (saved.companyInn ?? view.inn ?? '').trim()
    if (
      (saved.companyName !== undefined || saved.companyInn !== undefined) &&
      (!companyName || Array.from(companyName).length > 500 || (companyInn && !/^(?:\d{10}|\d{12})$/.test(companyInn)))
    ) {
      setMessage('Укажите название компании до 500 символов и ИНН из 10 или 12 цифр либо оставьте ИНН пустым.')
      return
    }
    if (saved.companyVat !== undefined && (!vatOptions.data || !vatOptions.data.includes(saved.companyVat))) {
      setMessage('Не удалось подтвердить выбранный НДС компании.')
      return
    }
    if (saved.companyName !== undefined || saved.companyInn !== undefined)
      changes.company = { name: companyName, inn: companyInn || null }
    if (saved.companyVat !== undefined) changes.company_vat = saved.companyVat
    if (
      saved.groups !== undefined &&
      (!groupOptions.data || saved.groups.some((group) => !groupOptions.data!.includes(group)))
    ) {
      setMessage('Проверьте справочник и снимите отсутствующие в нём группы перед сохранением.')
      return
    }
    if (saved.groups !== undefined || saved.color !== undefined)
      changes.classification = {
        groups: saved.groups ?? originalGroups,
        color: saved.color !== undefined ? saved.color : originalColor,
        groups_changed: saved.groups !== undefined,
        color_changed: saved.color !== undefined,
      }
    if (saved.sourceRate !== undefined) changes.source_rate = sourceRate || null
    if (saved.markup !== undefined) changes.markup = saved.markup.trim()
    if (saved.vat !== undefined) changes.vat_condition = saved.vat
    if (Object.keys(saved.invoice ?? {}).length)
      changes.invoice = Object.fromEntries(
        Object.entries(saved.invoice ?? {}).map(([key, value]) => [key, value.trim() || null]),
      )
    if (Object.keys(values).length) changes.client_fields = values
    if (saved.comment !== undefined) changes.client_comment = saved.comment
    if (saved.review !== undefined) changes.review = saved.review
    lock.current = true
    if (!persist({ ...saved, blocked: true })) {
      lock.current = false
      return
    }
    cardInflight.add(storageKey)
    announce()
    setBusy(true)
    setMessage('')
    try {
      const response = await apiClient.post(
        `/api/client/v1/trading/terms/${card.term_id}/card`,
        { date: card.date, ...saved.base, changes },
        { skipAuthRefresh: true },
      )
      const result = decodeApiResponse(response, (data) => z.object({ item: schema }).parse(data).item)
      if (
        result.term_id !== card.term_id ||
        result.date !== card.date ||
        result.offer_type !== (saved.offerType ?? view.offer_type) ||
        (result.offer_type === 'company' && result.invoice != null) ||
        (result.offer_type === 'invoice' &&
          (!z.object({ id: z.number().int().positive() }).safeParse(result.invoice).success ||
            (view.offer_type === 'invoice' &&
              (result.invoice as { id: number }).id !== (view.invoice as { id: number }).id)))
      )
        throw new Error('Некорректная карточка')
      if (alive.current) {
        sessionStorage.removeItem(storageKey)
        observed.current = null
        announce()
        onSaved(result)
      }
    } catch (caught) {
      const status = (caught as ApiError).status
      if (status === 409)
        setMessage(
          'Сохранение отклонено или данные изменились. Ваш ввод сохранён; обновите карточку и сверьте изменения.',
        )
      else
        setMessage(
          'Сохранение не подтверждено. Ваш ввод сохранён; обновите карточку и проверьте результат перед повтором.',
        )
    } finally {
      cardInflight.delete(storageKey)
      lock.current = false
      announce()
      if (alive.current) setBusy(false)
    }
  }
  const originalGroups = Array.isArray(view.terms.groups)
    ? Array.from(new Set(view.terms.groups.filter((value): value is string => typeof value === 'string')))
    : []
  const rawColor = view.terms.color ?? view.color
  const originalColor =
    typeof rawColor === 'string'
      ? ((
          {
            green: 'green',
            yellow: 'yellow',
            red: 'red',
            зелёный: 'green',
            зеленый: 'green',
            зелёная: 'green',
            зеленая: 'green',
            жёлтый: 'yellow',
            желтый: 'yellow',
            жёлтая: 'yellow',
            желтая: 'yellow',
            красный: 'red',
            красная: 'red',
          } as Record<string, string>
        )[rawColor.toLowerCase()] ?? null)
      : null
  const colorNeedsConfirmation =
    !!originalColor &&
    (view.unknown.includes('color') || !view.terms.color_source || view.terms.color_date !== view.date)
  const selectedGroups = saved.groups ?? originalGroups
  const obsoleteGroups = groupOptions.data ? selectedGroups.filter((group) => !groupOptions.data!.includes(group)) : []
  const review = view.operator_review
  const currentAccepted = review.accepted === true && review.stale !== true
  const currentComment = typeof view.client_comment.text === 'string' ? view.client_comment.text : ''
  const sourceRate = saved.sourceRate ?? String(view.terms.rate ?? '')
  const vatCondition =
    view.vat_condition && typeof view.vat_condition === 'object' ? (view.vat_condition as Record<string, unknown>) : {}
  const companyVat =
    view.company_vat && typeof view.company_vat === 'object' ? (view.company_vat as Record<string, unknown>) : {}
  const currentCompanyVat =
    companyVat.conflict === true
      ? 'есть расхождение'
      : typeof companyVat.value === 'string'
        ? companyVat.value
        : 'не указан'
  const currentVat =
    vatCondition.status === 'conflict'
      ? 'есть расхождение'
      : typeof vatCondition.value === 'string'
        ? vatCondition.value
        : 'не установлен'
  const vatStatus =
    (
      {
        explicit: 'указано',
        inferred: 'определено из исходных условий',
        unknown: 'неизвестно',
        conflict: 'расхождение',
      } as Record<string, string>
    )[String(vatCondition.status)] ?? 'статус не указан'
  const selectedType = saved.offerType ?? view.offer_type
  const invoice =
    view.invoice && typeof view.invoice === 'object' && !Array.isArray(view.invoice)
      ? (view.invoice as Record<string, unknown>)
      : {}
  const invoiceFields: Array<[InvoiceField, string, string]> = [
    ['number', 'Номер счёта', 'text'],
    ['date', 'Дата счёта', 'date'],
    ['amount', 'Сумма счёта', 'text'],
    ['currency', 'Валюта счёта', 'text'],
    ['due_date', 'Оплатить до', 'date'],
    ['subject', 'Предмет счёта', 'text'],
    ['vat', 'НДС счёта', 'text'],
    ['description', 'Описание счёта', 'text'],
  ]
  const fields: Array<[keyof Fields, string]> = [
    ['subject', 'Назначение'],
    ['final_rate', 'Цена для передачи, %'],
    ['delivery', 'Выдача'],
    ['bik', 'БИК'],
    ['account', 'Расчётный счёт'],
  ]
  const changeInvoice = (name: InvoiceField, value: string) => {
    const nextInvoice = { ...saved.invoice }
    const current = typeof invoice[name] === 'string' || typeof invoice[name] === 'number' ? String(invoice[name]) : ''
    if (value.trim() === current.trim()) delete nextInvoice[name]
    else nextInvoice[name] = value
    persist({ ...saved, invoice: nextInvoice })
  }
  const discard = () => {
    if (external || cardInflight.has(storageKey) || lock.current || busy || saved.blocked) return
    if (!canDiscard(storageKey, saved)) {
      setMessage('Черновик изменился в другой карточке или повреждён; откройте карточку заново и сверьте ввод.')
      return
    }
    sessionStorage.removeItem(storageKey)
    observed.current = null
    setSaved({ fields: {}, base: revision(view), blocked: false })
    setLatest(null)
    setMessage('Несохранённые изменения отменены.')
    window.dispatchEvent(new CustomEvent('trading-card-draft-changed', { detail: storageKey }))
  }

  return (
    <section>
      <h4>{view.offer_type === 'invoice' ? 'Редактирование данных счёта' : 'Редактирование клиентских полей'}</h4>
      <p>
        {view.offer_type === 'invoice'
          ? 'Изменение полей не подтверждает счёт и его документы. При изменении поля его привязка к документу снимается; история и исходные сведения сохраняются.'
          : 'Доступны клиентские поля, исходная ставка, наценка, НДС предложения, комментарий и отметка проверки. Отметка не подтверждает документы и отправку.'}
      </p>
      {external && (
        <div role="status">
          <p>Черновик изменился в другой карточке; ваш текущий ввод не заменял его. Сверьте его перед продолжением.</p>
          <button type="button" disabled={busy || cardInflight.has(storageKey)} onClick={reloadDraft}>
            Открыть текущий черновик карточки
          </button>
        </div>
      )}
      {saved.damaged && (
        <p role="alert">Сохранённый черновик повреждён; проверьте текущую карточку перед продолжением.</p>
      )}
      {saved.blocked && (
        <p role="status">Требуется сверка. Повторное сохранение заблокировано до обновления карточки.</p>
      )}
      <form
        onSubmit={(e) => {
          void submit(e)
        }}
      >
        <fieldset disabled={busy || saved.blocked || external || cardInflight.has(storageKey)}>
          <label>
            Тип предложения
            <select
              value={selectedType}
              onChange={(e) => {
                const next = { ...saved }
                if (e.target.value === view.offer_type) delete next.offerType
                else next.offerType = e.target.value as 'company' | 'invoice'
                persist(next)
              }}
            >
              <option value="company">Компания</option>
              <option value="invoice">Оплата счёта</option>
            </select>
          </label>
          {saved.offerType && (
            <p>
              Смена типа доступна только для предложения без зафиксированной отправки и с одним вариантом; проверку
              выполняет сервер. При переходе к счёту может восстановиться ранее связанный счёт: проверьте его данные.
              При переходе к компании связь счёта снимается, история сохраняется, документы могут требовать проверки.
            </p>
          )}
          {(selectedType === 'invoice' || Object.keys(saved.invoice ?? {}).length > 0) && (
            <fieldset>
              <legend>Данные счёта</legend>
              {invoiceFields.map(([name, label, type]) => (
                <label key={name}>
                  {label}
                  {name === 'description' ? (
                    <textarea
                      maxLength={20000}
                      value={saved.invoice?.[name] ?? (typeof invoice[name] === 'string' ? invoice[name] : '')}
                      onChange={(e) => changeInvoice(name, e.target.value)}
                    />
                  ) : (
                    <input
                      type={type}
                      maxLength={20000}
                      value={
                        saved.invoice?.[name] ??
                        (typeof invoice[name] === 'string' || typeof invoice[name] === 'number'
                          ? String(invoice[name])
                          : '')
                      }
                      onChange={(e) => changeInvoice(name, e.target.value)}
                    />
                  )}
                </label>
              ))}
            </fieldset>
          )}
          {view.offer_type === 'company' &&
            selectedType === 'company' &&
            Object.keys(saved.invoice ?? {}).length > 0 && (
              <button
                type="button"
                onClick={() => {
                  const next = { ...saved }
                  delete next.invoice
                  persist(next)
                }}
              >
                Удалить изменения счёта из черновика
              </button>
            )}
          {fields.map(([name, label]) => (
            <label key={name}>
              {label}
              {name === 'delivery' ? (
                <select value={saved.fields[name] ?? '__unchanged'} onChange={(e) => change(name, e.target.value)}>
                  <option value="__unchanged" disabled>
                    Текущее значение: {fieldValue(view, name) || 'не указано'}
                  </option>
                  <option value="">Очистить</option>
                  {['День в день', 'Следующий день', 'Через день', '3 - 4 дня'].map((x) => (
                    <option key={x}>{x}</option>
                  ))}
                </select>
              ) : (
                <input
                  value={saved.fields[name] ?? fieldValue(view, name)}
                  maxLength={1000}
                  onChange={(e) => change(name, e.target.value)}
                />
              )}
            </label>
          ))}
          <p role="status">
            Ключ счёта кредитной организации:{' '}
            {
              bankKeyLabels[
                bankKeyStatus(
                  saved.fields.bik ?? fieldValue(view, 'bik'),
                  saved.fields.account ?? fieldValue(view, 'account'),
                )
              ]
            }
            . Для счёта в Банке России применяется другой порядок. Проверка не подтверждает существование счёта или его
            принадлежность.
          </p>
          <fieldset>
            <legend>Компания</legend>
            <p>
              Изменения компании применятся ко всем её предложениям. При изменении названия или ИНН потребуется
              повторная проверка документов; проверенные документы станут неподтверждёнными. Введённый ИНН не является
              внешне подтверждённым.
            </p>
            <label>
              Название компании
              <input
                maxLength={500}
                value={saved.companyName ?? view.company}
                onChange={(e) => {
                  const next = { ...saved }
                  if (e.target.value.trim() === view.company.trim()) delete next.companyName
                  else next.companyName = e.target.value
                  persist(next)
                }}
              />
            </label>
            <label>
              ИНН компании
              <input
                inputMode="numeric"
                value={saved.companyInn ?? view.inn ?? ''}
                onChange={(e) => {
                  const next = { ...saved }
                  if (e.target.value.trim() === (view.inn ?? '').trim()) delete next.companyInn
                  else next.companyInn = e.target.value
                  persist(next)
                }}
              />
            </label>
            <label>
              НДС компании
              <select
                value={saved.companyVat ?? '__unchanged'}
                disabled={vatOptions.isPending || vatOptions.isError}
                onChange={(e) => {
                  const next = { ...saved }
                  if (
                    e.target.value === '__unchanged' ||
                    (companyVat.conflict !== true && e.target.value === companyVat.value)
                  )
                    delete next.companyVat
                  else next.companyVat = e.target.value
                  persist(next)
                }}
              >
                <option value="__unchanged">Текущее значение: {currentCompanyVat}</option>
                {vatOptions.data?.map((option) => (
                  <option key={option} value={option}>
                    {option}
                  </option>
                ))}
              </select>
            </label>
            <p>НДС компании относится ко всем её предложениям и хранится отдельно от НДС предложения.</p>
          </fieldset>
          <label>
            Исходная ставка, %
            <input
              inputMode="decimal"
              value={sourceRate}
              onChange={(e) => {
                const value = e.target.value
                const next = { ...saved }
                if (value.trim() === String(view.terms.rate ?? '').trim()) delete next.sourceRate
                else next.sourceRate = value
                persist(next)
              }}
            />
          </label>
          <p>После фактической отправки исходную ставку изменить нельзя; ограничение проверяет сервер.</p>
          <label>
            Наценка, п.п.
            <input
              inputMode="decimal"
              disabled={!sourceRate.trim()}
              value={saved.markup ?? String(view.markup ?? '')}
              onChange={(e) => {
                const value = e.target.value
                const next = { ...saved }
                if (value.trim() === String(view.markup ?? '').trim()) delete next.markup
                else next.markup = value
                persist(next)
              }}
            />
          </label>
          {view.markup == null && saved.markup === undefined && <p>Наценка не согласована.</p>}
          {view.terms.rate == null && view.markup != null && saved.sourceRate !== undefined && !!sourceRate.trim() && (
            <p>
              При сохранении исходной ставки ранее сохранённая наценка может примениться к ней; проверьте её значение.
            </p>
          )}
          <p>
            {!sourceRate.trim()
              ? 'Для наценки нужна исходная ставка.'
              : Object.prototype.hasOwnProperty.call(view.client_fields, 'final_rate')
                ? 'Цена для передачи задана вручную и имеет приоритет над расчётом с наценкой.'
                : 'Наценка прибавляется к исходной ставке.'}
          </p>
          <label>
            НДС предложения
            <select
              value={saved.vat ?? '__unchanged'}
              disabled={vatOptions.isPending || vatOptions.isError}
              onChange={(e) => {
                const next = { ...saved }
                if (
                  e.target.value === '__unchanged' ||
                  (e.target.value === vatCondition.value && vatCondition.status === 'explicit')
                )
                  delete next.vat
                else next.vat = e.target.value
                persist(next)
              }}
            >
              <option value="__unchanged">
                Текущее значение: {currentVat} · {vatStatus}
              </option>
              {vatOptions.data?.map((option) => (
                <option key={option} value={option}>
                  {option}
                </option>
              ))}
            </select>
          </label>
          <p>Исходные сведения об НДС и оплате сохраняются; выбранное условие относится к предложению.</p>
          <p>
            Сохранённый светофор: {typeof rawColor === 'string' && rawColor ? rawColor : 'не указан'} · дата:{' '}
            {typeof view.terms.color_date === 'string' ? view.terms.color_date : 'не указана'} · источник:{' '}
            {typeof view.terms.color_source === 'string' ? view.terms.color_source : 'не указан'}.
          </p>
          <label>
            Светофор
            <select
              value={saved.color === undefined ? '__unchanged' : (saved.color ?? '')}
              onChange={(e) => {
                const next = { ...saved }
                const color = e.target.value === '__unchanged' ? undefined : e.target.value || null
                if (color === undefined || color === originalColor) delete next.color
                else next.color = color
                persist(next)
              }}
            >
              <option value="__unchanged">Текущий</option>
              <option value="">⚪ Не указан</option>
              <option value="green">🟢 Зелёный</option>
              <option value="yellow">🟡 Жёлтый</option>
              <option value="red">🔴 Красный</option>
            </select>
          </label>
          {colorNeedsConfirmation && originalColor && (
            <button
              type="button"
              className="secondary"
              onClick={() => persist({ ...saved, color: saved.color === undefined ? originalColor : saved.color })}
            >
              Подтвердить цвет
            </button>
          )}
          <fieldset disabled={groupOptions.isPending || groupOptions.isError}>
            <legend>Товарные группы</legend>
            <p>
              Метки относятся к варианту на {view.date}; они не подтверждают пригодность каждого товара или внешнюю
              проверку.
            </p>
            {[...(groupOptions.data ?? []), ...obsoleteGroups].map((group) => (
              <label key={group}>
                <input
                  type="checkbox"
                  checked={selectedGroups.includes(group)}
                  onChange={(e) => {
                    const groups = e.target.checked
                      ? [...selectedGroups, group]
                      : selectedGroups.filter((value) => value !== group)
                    const next = { ...saved }
                    if (
                      groups.length === originalGroups.length &&
                      groups.every((value) => originalGroups.includes(value))
                    )
                      delete next.groups
                    else next.groups = groups
                    persist(next)
                  }}
                />{' '}
                {group}
                {obsoleteGroups.includes(group) ? ' (нет в текущем справочнике)' : ''}
              </label>
            ))}
          </fieldset>
          {obsoleteGroups.length > 0 && (
            <p>
              При изменении или подтверждении групп снимите отсутствующие в справочнике метки. При изменении только
              цвета они сохраняются.
            </p>
          )}
          {(view.groups_stale === true || saved.fields.subject !== undefined) && (
            <>
              <p>Назначение изменилось или меняется. Проверьте товарные группы и подтвердите выбранные.</p>
              <button
                type="button"
                className="secondary"
                disabled={groupOptions.isPending || groupOptions.isError}
                onClick={() => persist({ ...saved, groups: selectedGroups })}
              >
                Подтвердить выбранные группы
              </button>
            </>
          )}
          <label>
            Комментарий для клиента
            <textarea
              maxLength={20000}
              value={saved.comment ?? currentComment}
              onChange={(e) => {
                const value = e.target.value
                const next = { ...saved }
                if (value === currentComment) delete next.comment
                else next.comment = value
                persist(next)
              }}
            />
          </label>
          <label>
            <input
              type="checkbox"
              checked={saved.review ?? currentAccepted}
              onChange={(e) => {
                const next = { ...saved }
                if (e.target.checked === currentAccepted) delete next.review
                else next.review = e.target.checked
                persist(next)
              }}
            />{' '}
            Проверено
          </label>
          <p>
            {review.stale === true
              ? 'Проверка устарела после изменения данных; проверьте и отметьте заново.'
              : currentAccepted
                ? 'Проверено пользователем.'
                : 'Не проверено.'}
          </p>
          {review.stale === true && (
            <button type="button" className="secondary" onClick={() => persist({ ...saved, review: false })}>
              Отменить прежнюю отметку
            </button>
          )}
          <p>Отметка не заменяет проверку пересечений, отправок и цены.</p>
        </fieldset>
        <button
          type="submit"
          disabled={
            busy ||
            saved.blocked ||
            external ||
            cardInflight.has(storageKey) ||
            (!Object.keys(saved.fields).length &&
              !Object.keys(saved.invoice ?? {}).length &&
              saved.offerType === undefined &&
              saved.comment === undefined &&
              saved.review === undefined &&
              saved.groups === undefined &&
              saved.color === undefined &&
              saved.companyName === undefined &&
              saved.companyInn === undefined &&
              saved.companyVat === undefined &&
              saved.sourceRate === undefined &&
              saved.markup === undefined &&
              saved.vat === undefined)
          }
        >
          Сохранить поля
        </button>
      </form>
      <button
        type="button"
        className="secondary"
        disabled={busy || saved.blocked || external || cardInflight.has(storageKey) || !canDiscard(storageKey, saved)}
        onClick={discard}
      >
        Отменить несохранённые изменения карточки
      </button>
      {groupOptions.isError && (
        <p role="alert">
          Не удалось загрузить товарные группы.{' '}
          <button
            type="button"
            onClick={() => {
              void groupOptions.refetch()
            }}
          >
            Повторить группы
          </button>
        </p>
      )}
      {vatOptions.isError && (
        <p role="alert">
          Не удалось загрузить условия НДС.{' '}
          <button
            type="button"
            onClick={() => {
              void vatOptions.refetch()
            }}
          >
            Повторить НДС
          </button>
        </p>
      )}
      {message && <p role="status">{message}</p>}
      {saved.blocked && (
        <button
          type="button"
          className="secondary"
          disabled={busy || external || cardInflight.has(storageKey)}
          onClick={() => {
            void refresh()
          }}
        >
          Обновить карточку для сверки
        </button>
      )}
      {latest && (
        <div>
          <p>Актуальные данные сервера:</p>
          <p>
            {latest.operator_review.stale === true
              ? 'Проверка устарела.'
              : latest.operator_review.accepted === true
                ? 'Проверено пользователем.'
                : 'Не проверено.'}
          </p>
          {latest.unknown.length > 0 && (
            <p>
              Требует проверки:{' '}
              {latest.unknown.map((reason) => unknownLabels[reason] ?? 'требуется дополнительная проверка').join(', ')}
            </p>
          )}
          <CardDetails card={latest} open />
          <dl>
            {fields.map(([name, label]) => (
              <div key={name}>
                <dt>{label}</dt>
                <dd>{fieldValue(latest, name) || 'не указано'}</dd>
              </div>
            ))}
          </dl>
          <button
            type="button"
            disabled={busy}
            onClick={() => {
              const next = { ...saved, base: revision(latest), blocked: false, damaged: false }
              if (next.offerType === latest.offer_type) delete next.offerType
              if (!persist(next)) return
              setView(latest)
              setLatest(null)
              setMessage('Сверка подтверждена. Проверьте ввод перед сохранением.')
            }}
          >
            Сверил данные и продолжить
          </button>
        </div>
      )}
    </section>
  )
}
