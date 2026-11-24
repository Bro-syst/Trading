import { useEffect, useRef, useState, type FormEvent } from 'react'
import { useQuery } from '@tanstack/react-query'
import { z } from 'zod'
import { useAuth } from '@/core/auth/useAuth'
import { announcePersisted } from '../model/persistedState'
import { cardSchema } from '../model/tradingSchema'
import {
  defaultRequestType,
  requestTypeLabels,
  requestTypeOf,
  requestTypes,
  type RequestType,
} from '../model/requestType'
import { DocumentUpload, validateDocumentFiles } from './DocumentUpload'
import type { ApiError } from '@/core/api/errors'

type Draft = {
  requestType: RequestType
  offerType: '' | 'company' | 'invoice'
  invoiceNumber: string
  invoiceDate: string
  invoiceAmount: string
  invoiceCurrency: string
  invoiceDue: string
  invoiceSubject: string
  invoiceVat: string
  invoiceDescription: string
  date: string
  chat: string
  name: string
  inn: string
  subject: string
  sourceRate: string
  markup: string
  finalRate: string
  delivery: string
  bik: string
  account: string
  companyVat: string
  vat: string
  color: string
  groups: string[]
  sourceText: string
  comment: string
  companyId: number | null
}
import { createStorageKeys } from '../model/storageKeys'
import {
  fetchCompanies,
  fetchCreateChats,
  postCreateOffer,
  productGroupsQuery,
  vatOptionsQuery,
  type Company,
} from '../api/tradingApi'
import { IconButton } from './IconButton'
const nullable = (value: string) => value.trim() || null
const draftFor = (date: string): Draft => ({
  requestType: defaultRequestType,
  offerType: '',
  invoiceNumber: '',
  invoiceDate: '',
  invoiceAmount: '',
  invoiceCurrency: '',
  invoiceDue: '',
  invoiceSubject: '',
  invoiceVat: '',
  invoiceDescription: '',
  date,
  chat: '',
  name: '',
  inn: '',
  subject: '',
  sourceRate: '',
  markup: '',
  finalRate: '',
  delivery: '',
  bik: '',
  account: '',
  companyVat: '',
  vat: 'не указан',
  color: '',
  groups: [],
  sourceText: '',
  comment: '',
  companyId: null,
})
export function CreateOffer(props: {
  date: string
  onCreated: (date: string, item: unknown) => void
  onClose?: () => void
}) {
  const { user } = useAuth()
  if (!user) return null
  const keys = createStorageKeys(user.clientAccountId, user.userId)
  return (
    <CreateOfferForm
      key={keys.pending}
      {...props}
      storageKey={keys.pending}
      draftKey={keys.draft}
      resultKey={keys.result}
      attachmentKey={keys.attachments}
      attachmentResultPrefix={keys.attachmentResultPrefix}
    />
  )
}
function CreateOfferForm({
  date,
  onCreated,
  onClose,
  storageKey,
  draftKey,
  resultKey,
  attachmentKey,
  attachmentResultPrefix,
}: {
  date: string
  onCreated: (date: string, item: unknown) => void
  onClose?: () => void
  storageKey: string
  draftKey: string
  resultKey: string
  attachmentKey: string
  attachmentResultPrefix: string
}) {
  const [draft, setDraft] = useState<Draft>(() => {
    try {
      const raw = sessionStorage.getItem(storageKey)
      if (!raw) {
        const saved = sessionStorage.getItem(draftKey)
        return saved ? { ...draftFor(date), ...JSON.parse(saved) } : draftFor(date)
      }
      const p = JSON.parse(raw)
      return {
        ...draftFor(date),
        requestType: requestTypeOf(p.request_type),
        offerType: p.offer_type === 'invoice' ? 'invoice' : 'company',
        invoiceNumber: p.invoice?.number ?? '',
        invoiceDate: p.invoice?.date ?? '',
        invoiceAmount: p.invoice?.amount ?? '',
        invoiceCurrency: p.invoice?.currency ?? '',
        invoiceDue: p.invoice?.due_date ?? '',
        invoiceSubject: p.invoice?.subject ?? '',
        invoiceVat: p.invoice?.vat ?? '',
        invoiceDescription: p.invoice?.description ?? '',
        date: p.date,
        chat: String(p.chat_id),
        name: p.company.name,
        inn: p.company.inn ?? '',
        companyId: p.company.id,
        subject: p.fields.subject ?? '',
        sourceRate: p.source_rate ?? '',
        markup: p.markup ?? '',
        finalRate: p.fields.final_rate ?? '',
        delivery: p.fields.delivery ?? '',
        bik: p.fields.bik ?? '',
        account: p.fields.account ?? '',
        companyVat: p.company_vat ?? '',
        vat: p.vat_condition,
        color: p.color ?? '',
        groups: p.groups,
        sourceText: p.source_text,
        comment: p.comment,
      }
    } catch {
      return draftFor(date)
    }
  })
  const [pending, setPending] = useState<string | null>(() => sessionStorage.getItem(storageKey))
  const [files, setFiles] = useState<File[]>([])
  const [createdWithFiles, setCreatedWithFiles] = useState<z.infer<typeof cardSchema> | null>(null)
  const [busy, setBusy] = useState(false)
  const busyRef = useRef(false)
  const alive = useRef(true)
  useEffect(() => {
    alive.current = true
    return () => {
      alive.current = false
    }
  }, [])
  useEffect(() => {
    if (!pending && !createdWithFiles) sessionStorage.setItem(draftKey, JSON.stringify(draft))
  }, [draft, pending, draftKey, createdWithFiles])
  const [error, setError] = useState('')
  const [companies, setCompanies] = useState<Company[]>([])
  const [companyStatus, setCompanyStatus] = useState('')
  const chats = useQuery({
    queryKey: ['create-chats'],
    queryFn: ({ signal }) => fetchCreateChats(signal),
  })
  const groups = useQuery(productGroupsQuery)
  const vat = useQuery(vatOptionsQuery)
  const set = (key: keyof Draft, value: string) =>
    setDraft((old) => ({ ...old, [key]: value, ...(['name', 'inn'].includes(key) ? { companyId: null } : {}) }))
  const findCompanies = async () => {
    const q = draft.name.trim() || draft.inn.trim()
    if (!q) {
      setCompanyStatus('Введите название или ИНН для поиска.')
      return
    }
    try {
      const result = await fetchCompanies(q)
      setCompanies(result.companies)
      setCompanyStatus(result.companies.length ? 'Выберите компанию или оставьте новую.' : 'Совпадений не найдено.')
    } catch {
      setCompanyStatus('Не удалось загрузить компании. Повторите поиск.')
    }
  }
  const submit = async (event: FormEvent) => {
    event.preventDefault()
    if (busyRef.current) return
    const wasPending = !!pending
    let serialized = pending
    if (!serialized) {
      if (files.length) {
        const problem = validateDocumentFiles(files)
        if (problem) {
          setError(problem)
          return
        }
      } else if (sessionStorage.getItem(attachmentKey)) {
        setError('Ранее выбранные файлы недоступны. Выберите их заново или явно продолжите без файлов.')
        return
      }
      if (!draft.offerType || !draft.name.trim() || !draft.chat || !draft.date) {
        setError('Укажите тип предложения, дату, источник и название компании.')
        return
      }
      if (
        (draft.inn && !/^(\d{10}|\d{12})$/.test(draft.inn.trim())) ||
        (draft.bik && !/^\d{9}$/.test(draft.bik.trim())) ||
        (draft.account && !/^\d{20}$/.test(draft.account.trim()))
      ) {
        setError('ИНН должен содержать 10 или 12 цифр, БИК — 9, расчётный счёт — 20.')
        return
      }
      const payload = {
        operation_id: crypto.randomUUID().replace(/-/g, ''),
        date: draft.date,
        chat_id: Number(draft.chat),
        request_type: draft.requestType,
        offer_type: draft.offerType,
        company: { id: draft.companyId, name: draft.name.trim(), inn: nullable(draft.inn) },
        company_vat: nullable(draft.companyVat),
        source_text: draft.sourceText,
        source_rate: nullable(draft.sourceRate),
        markup: nullable(draft.markup),
        fields: {
          subject: nullable(draft.subject),
          final_rate: nullable(draft.finalRate),
          delivery: nullable(draft.delivery),
          bik: nullable(draft.bik),
          account: nullable(draft.account),
        },
        vat_condition: draft.vat,
        groups: draft.groups,
        color: nullable(draft.color),
        comment: draft.comment.trim(),
        invoice:
          draft.offerType === 'invoice'
            ? {
                number: nullable(draft.invoiceNumber),
                date: nullable(draft.invoiceDate),
                amount: nullable(draft.invoiceAmount),
                currency: nullable(draft.invoiceCurrency),
                due_date: nullable(draft.invoiceDue),
                subject: nullable(draft.invoiceSubject),
                vat: nullable(draft.invoiceVat),
                description: nullable(draft.invoiceDescription),
              }
            : null,
      }
      serialized = JSON.stringify(payload)
      if (files.length)
        sessionStorage.setItem(
          attachmentKey,
          JSON.stringify({
            files: files.map((file) => ({ name: file.name, size: file.size })),
            operationId: payload.operation_id,
          }),
        )
      sessionStorage.setItem(storageKey, serialized)
      setPending(serialized)
    }
    busyRef.current = true
    setBusy(true)
    setError('')
    try {
      const payload = JSON.parse(serialized)
      const result = await postCreateOffer(payload)
      const invoice = z.object({ id: z.number().int().positive() }).safeParse(result.item.invoice)
      if (
        result.item.date !== payload.date ||
        result.item.offer_type !== payload.offer_type ||
        result.term_id !== result.item.term_id ||
        (payload.offer_type === 'invoice' && (!invoice.success || result.invoice_id !== invoice.data.id)) ||
        (payload.offer_type === 'company' && result.invoice_id != null)
      )
        throw new Error('Ответ не подтверждает созданное предложение')
      const intendedFiles = sessionStorage.getItem(attachmentKey)
      if (intendedFiles) {
        const intent = JSON.parse(intendedFiles)
        if (
          intent.operationId === payload.operation_id &&
          !cardSchema
            .extend({
              version: z.string().min(1),
              documents: z.array(z.object({ id: z.number().int().positive() })),
              company_documents: z.array(z.object({ id: z.number().int().positive() })),
            })
            .safeParse(result.item).success
        )
          throw new Error('Ответ не содержит данные для безопасной загрузки')
      }
      sessionStorage.setItem(resultKey, JSON.stringify(result.item))
      const attachmentIntent = sessionStorage.getItem(attachmentKey)
      if (attachmentIntent) {
        const value = z
          .object({
            files: z.array(z.object({ name: z.string(), size: z.number().int().positive() })).min(1),
            operationId: z.string().min(1),
          })
          .parse(JSON.parse(attachmentIntent))
        if (value.operationId !== payload.operation_id) throw new Error('Сведения о файлах относятся к другой операции')
        sessionStorage.setItem(
          attachmentResultPrefix + result.term_id,
          JSON.stringify({ files: value.files, termId: result.term_id, operationId: payload.operation_id }),
        )
        sessionStorage.removeItem(attachmentKey)
      }
      sessionStorage.removeItem(storageKey)
      sessionStorage.removeItem(draftKey)
      // The page decides from the saved files record that the window with the files cannot be closed. Announced here
      // so that it does so also when the automatic upload does not start (and so announces nothing itself). The result
      // key is not announced for a live form: that announcement closes the form, onCreated reports it.
      if (attachmentIntent) announcePersisted(attachmentResultPrefix + result.term_id)
      if (alive.current && files.length) {
        setPending(null)
        setCreatedWithFiles(result.item)
      } else if (alive.current) {
        setPending(null)
        onCreated(payload.date, result.item)
      } else {
        // The form is gone, so onCreated cannot tell the page (possibly a newer one) that the creation ended:
        // announce the stored result. A live form reports through onCreated, which makes the one announcement.
        announcePersisted(resultKey)
      }
    } catch (caught) {
      const status = (caught as ApiError).status
      if (!wasPending && status && status >= 400 && status < 500) {
        sessionStorage.removeItem(storageKey)
        setPending(null)
        setError('Не удалось создать предложение. Проверьте данные; ввод сохранён.')
      } else
        setError(
          'Результат предыдущей попытки неизвестен. Проверьте состояние и повторите с теми же данными; новая операция заблокирована.',
        )
    } finally {
      busyRef.current = false
      setBusy(false)
    }
  }
  if (createdWithFiles)
    return (
      <section className="card">
        <h2 id="trading-create-offer-title">Предложение создано: {createdWithFiles.company}</h2>
        <p>Создание подтверждено. Файлы загружаются отдельным запросом; их результат проверяется отдельно.</p>
        <DocumentUpload card={createdWithFiles} initialFiles={files} autoUpload onUpdated={() => {}} />
        <button type="button" onClick={() => onCreated(createdWithFiles.date, createdWithFiles)}>
          Вернуться к предложениям
        </button>
      </section>
    )
  return (
    <section className="card">
      <h2 id="trading-create-offer-title">Новое предложение</h2>
      {onClose && (
        <>
          <p>При закрытии ввод и незавершённая попытка сохраняются; выбранные файлы понадобится выбрать заново.</p>
          <IconButton icon="close" label="Закрыть форму создания" className="create-offer-close" onClick={onClose} />
        </>
      )}
      {sessionStorage.getItem(attachmentKey) && !files.length && (
        <div role="status">
          <p>Ранее выбранные файлы не восстановлены. Выберите их заново или продолжите без файлов.</p>
          {!pending && (
            <button
              type="button"
              onClick={() => {
                sessionStorage.removeItem(attachmentKey)
                setError('')
              }}
            >
              Продолжить без ранее выбранных файлов
            </button>
          )}
        </div>
      )}
      {pending && (
        <p>
          Результат предыдущей попытки неизвестен. Повтор использует сохранённые данные и тот же идентификатор операции.
        </p>
      )}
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
      {groups.isError && (
        <p role="alert">
          Не удалось загрузить группы.{' '}
          <button
            type="button"
            onClick={() => {
              void groups.refetch()
            }}
          >
            Повторить группы
          </button>
        </p>
      )}
      {vat.isError && (
        <p role="alert">
          Не удалось загрузить НДС.{' '}
          <button
            type="button"
            onClick={() => {
              void vat.refetch()
            }}
          >
            Повторить НДС
          </button>
        </p>
      )}
      <form
        onSubmit={(e) => {
          void submit(e)
        }}
      >
        <fieldset disabled={!!pending || busy}>
          <label>
            Тип запроса
            <select value={draft.requestType} onChange={(e) => set('requestType', requestTypeOf(e.target.value))}>
              {requestTypes.map((value) => (
                <option key={value} value={value}>
                  {requestTypeLabels[value]}
                </option>
              ))}
            </select>
          </label>
          <label>
            Тип предложения
            <select required value={draft.offerType} onChange={(e) => set('offerType', e.target.value)}>
              <option value="">Выберите тип</option>
              <option value="company">Компания</option>
              <option value="invoice">Оплата счёта</option>
            </select>
          </label>
          <label>
            Дата предложения
            <input type="date" required value={draft.date} onChange={(e) => set('date', e.target.value)} />
          </label>
          <label>
            Чат-источник
            <select required value={draft.chat} onChange={(e) => set('chat', e.target.value)}>
              <option value="">Выберите источник</option>
              {chats.data?.chats
                .filter((chat) => !chat.hidden)
                .map((chat) => (
                  <option key={chat.id} value={chat.id}>
                    {chat.name}
                  </option>
                ))}
            </select>
            {chats.data && !chats.data.chats.some((chat) => !chat.hidden) && (
              <small>Чатов пока нет. Добавьте чат в разделе «Чаты-получатели» → «Управление чатами».</small>
            )}
          </label>
          <label>
            Название компании
            <input required maxLength={500} value={draft.name} onChange={(e) => set('name', e.target.value)} />
          </label>
          <label>
            ИНН
            <input value={draft.inn} onChange={(e) => set('inn', e.target.value)} />
          </label>
          <button
            type="button"
            className="secondary"
            onClick={() => {
              void findCompanies()
            }}
          >
            Найти компанию
          </button>
          <p>{companyStatus}</p>
          <label>
            Компания из справочника
            <select
              value={draft.companyId ?? ''}
              onChange={(e) => {
                const company = companies.find((x) => String(x.id) === e.target.value)
                setDraft((old) => ({
                  ...old,
                  companyId: company?.id ?? null,
                  ...(company ? { name: company.name, inn: company.inn ?? '' } : {}),
                }))
              }}
            >
              <option value="">Новая компания</option>
              {draft.companyId !== null && !companies.some((company) => company.id === draft.companyId) && (
                <option value={draft.companyId}>
                  {draft.name} · ИНН {draft.inn || 'не указан'} · ID {draft.companyId}
                </option>
              )}
              {companies.map((company) => (
                <option key={company.id} value={company.id}>
                  {company.name} · ИНН {company.inn ?? 'не указан'}
                </option>
              ))}
            </select>
          </label>
          {(
            [
              ['subject', 'Назначение'],
              ['sourceRate', 'Исходная ставка, %'],
              ['markup', 'Наценка, п.п.'],
              ['finalRate', 'Цена для передачи, %'],
              ['bik', 'БИК'],
              ['account', 'Расчётный счёт'],
            ] as const
          ).map(([key, label]) => (
            <label key={key}>
              {label}
              <input value={draft[key]} onChange={(e) => set(key, e.target.value)} />
            </label>
          ))}
          <label>
            Выдача
            <select value={draft.delivery} onChange={(e) => set('delivery', e.target.value)}>
              <option value="">Не указана</option>
              {['День в день', 'Следующий день', 'Через день', '3 - 4 дня'].map((x) => (
                <option key={x}>{x}</option>
              ))}
            </select>
          </label>
          <label>
            НДС компании
            <select value={draft.companyVat} onChange={(e) => set('companyVat', e.target.value)}>
              <option value="">Не менять / не указан</option>
              {vat.data?.map((x) => <option key={x}>{x}</option>)}
            </select>
          </label>
          <p>Изменение НДС компании относится ко всем её предложениям.</p>
          <label>
            НДС предложения
            <select value={draft.vat} onChange={(e) => set('vat', e.target.value)}>
              {vat.data?.map((x) => <option key={x}>{x}</option>)}
            </select>
          </label>
          <label>
            Светофор
            <select value={draft.color} onChange={(e) => set('color', e.target.value)}>
              <option value="">⚪ Не указан</option>
              <option value="green">🟢 Зелёный</option>
              <option value="yellow">🟡 Жёлтый</option>
              <option value="red">🔴 Красный</option>
            </select>
          </label>
          <fieldset>
            <legend>Товарные группы</legend>
            {groups.data?.map((x) => (
              <label key={x}>
                <input
                  type="checkbox"
                  checked={draft.groups.includes(x)}
                  onChange={(e) =>
                    setDraft((old) => ({
                      ...old,
                      groups: e.target.checked ? [...old.groups, x] : old.groups.filter((v) => v !== x),
                    }))
                  }
                />
                {x}
              </label>
            ))}
          </fieldset>
          {draft.offerType === 'invoice' && (
            <fieldset>
              <legend>Данные счёта</legend>
              {(
                [
                  ['invoiceNumber', 'Номер счёта', 'text'],
                  ['invoiceDate', 'Дата счёта', 'date'],
                  ['invoiceAmount', 'Сумма счёта', 'text'],
                  ['invoiceCurrency', 'Валюта счёта', 'text'],
                  ['invoiceDue', 'Оплатить до', 'date'],
                  ['invoiceSubject', 'За что оплата', 'text'],
                  ['invoiceVat', 'НДС счёта', 'text'],
                ] as const
              ).map(([key, label, type]) => (
                <label key={key}>
                  {label}
                  <input type={type} maxLength={20000} value={draft[key]} onChange={(e) => set(key, e.target.value)} />
                </label>
              ))}
              <label>
                Описание счёта
                <textarea
                  maxLength={20000}
                  value={draft.invoiceDescription}
                  onChange={(e) => set('invoiceDescription', e.target.value)}
                />
              </label>
              <p>Неизвестные данные можно оставить пустыми. Сохранение не подтверждает счёт.</p>
            </fieldset>
          )}
          <label>
            Файлы при создании
            <input
              type="file"
              multiple
              onChange={(event) => {
                const selected = Array.from(event.target.files ?? [])
                try {
                  if (selected.length)
                    sessionStorage.setItem(
                      attachmentKey,
                      JSON.stringify({
                        files: selected.map((file) => ({ name: file.name, size: file.size })),
                        operationId: null,
                      }),
                    )
                  else sessionStorage.removeItem(attachmentKey)
                  setFiles(selected)
                } catch {
                  setFiles([])
                  setError('Не удалось сохранить сведения о выбранных файлах. Выберите их заново.')
                }
              }}
            />
          </label>
          <p>Не более 10 файлов, каждый до 10 МиБ и всего до 20 МиБ. Файлы загружаются после создания.</p>
          <label>
            Исходное сообщение
            <textarea maxLength={20000} value={draft.sourceText} onChange={(e) => set('sourceText', e.target.value)} />
          </label>
          <label>
            Комментарий для клиента
            <textarea maxLength={20000} value={draft.comment} onChange={(e) => set('comment', e.target.value)} />
          </label>
        </fieldset>
        {error && <p role="alert">{error}</p>}
        <button
          type="submit"
          disabled={
            busy ||
            (!pending &&
              (chats.isPending || chats.isError || groups.isPending || groups.isError || vat.isPending || vat.isError))
          }
        >
          {pending ? 'Повторить создание' : 'Создать предложение'}
        </button>
      </form>
    </section>
  )
}
