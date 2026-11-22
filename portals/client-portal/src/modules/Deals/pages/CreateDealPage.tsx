import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import { useAuth } from '@/core/auth/useAuth'
import { projectApiError } from '@/core/api/errors'
import {
  createDeal,
  fetchDeal,
  fetchDealChats,
  fetchDealMessage,
  fetchDealSource,
  type DealSource,
} from '../api/dealsApi'
import '@/shared/workspace.css'
import './deals.css'

const detailLabels: Record<string, string> = {
  subject: 'Назначение',
  delivery: 'Срок',
  conditions: 'Условия',
  restrictions: 'Ограничения',
  vat: 'НДС',
}
const blank = (value: FormDataEntryValue | null) => (typeof value === 'string' && value.trim() ? value : null)
export function CreateDealPage() {
  const { user } = useAuth()
  const [params] = useSearchParams()
  return <CreateDealForm key={`${user?.clientAccountId}:${user?.userId}:${params.get('term_id')}`} />
}
function CreateDealForm() {
  const [params] = useSearchParams()
  const term = Number(params.get('term_id'))
  const readOnly = params.get('readonly') === '1'
  const { user } = useAuth()
  const owner = user ? `${encodeURIComponent(user.clientAccountId)}:${encodeURIComponent(user.userId)}` : ''
  const key = `deals-create-pending-v1:${owner}:${term}`
  const navigate = useNavigate()
  const client = useQueryClient()
  const source = useQuery({
    queryKey: ['deal-source', term],
    queryFn: ({ signal }) => fetchDealSource(term, signal),
    enabled: Number.isSafeInteger(term) && term > 0,
  })
  const [draftSource, setDraftSource] = useState<DealSource | null>(null)
  useEffect(() => {
    if (source.data && !draftSource) setDraftSource(source.data)
  }, [source.data, draftSource])
  const chats = useQuery({
    queryKey: ['deal-chats'],
    queryFn: ({ signal }) => fetchDealChats(signal),
    enabled: !readOnly,
  })
  const message = useQuery({
    queryKey: ['deal-source-message', source.data?.message_id],
    queryFn: ({ signal }) => fetchDealMessage(source.data!.message_id, signal),
    enabled: !!source.data,
  })
  const [pending, setPending] = useState(false)
  const lock = useRef(false)
  const [notice, setNotice] = useState('')
  const [operationConflict, setOperationConflict] = useState(false)
  const [staleNeedsReview, setStaleNeedsReview] = useState(false)
  const [staleRefreshReady, setStaleRefreshReady] = useState(false)
  const refreshStaleSource = async () => {
    setStaleRefreshReady(false)
    const result = await source.refetch()
    if (result.isSuccess) setStaleRefreshReady(true)
  }
  const [uncertain, setUncertain] = useState(() => {
    try {
      return !!sessionStorage.getItem(key)
    } catch {
      return true
    }
  })
  const send = async (body: string) => {
    if (lock.current) return
    lock.current = true
    setPending(true)
    try {
      const result = await createDeal(JSON.parse(body) as unknown)
      if (result.duplicate)
        await client.fetchQuery({
          queryKey: ['deal', result.item.id],
          queryFn: ({ signal }) => fetchDeal(result.item.id, signal),
        })
      sessionStorage.removeItem(key)
      await client.invalidateQueries({ queryKey: ['deals'] })
      navigate(`/deals/${result.item.id}`)
    } catch (error) {
      const safe = projectApiError(error)
      if (safe.code === 'deal_operation_conflict') {
        setUncertain(true)
        setOperationConflict(true)
        setNotice('Ключ операции уже использован с другими данными. Сверьте результат вручную.')
      } else if (
        safe.code !== 'api_response_contract_invalid' &&
        safe.status &&
        safe.status >= 400 &&
        safe.status < 500 &&
        safe.status !== 401
      ) {
        sessionStorage.removeItem(key)
        setUncertain(false)
        if (safe.code === 'deal_executor_hidden') void chats.refetch()
        if (safe.code === 'deal_stale') {
          setStaleNeedsReview(true)
          void refreshStaleSource()
        } else if (safe.code === 'deal_inactive_confirmation') void source.refetch()
        setNotice(
          safe.code === 'deal_stale'
            ? 'Исходное предложение изменилось. Сверьте условия и повторите создание.'
            : 'Запрос отклонён. Проверьте данные и актуальность предложения.',
        )
      } else {
        setUncertain(true)
        setNotice('Результат неизвестен. Проверьте список сделок или повторите то же намерение с прежним ключом.')
      }
    } finally {
      lock.current = false
      setPending(false)
    }
  }
  if (!Number.isSafeInteger(term) || term <= 0) return <p>Вариант предложения не указан.</p>
  if (source.isLoading || (source.data && !draftSource) || (!readOnly && chats.isLoading)) return <p>Загрузка…</p>
  if (!source.data || (!readOnly && !chats.data)) {
    const status = projectApiError(!source.data ? source.error : chats.error).status
    return (
      <p role="alert">
        {status === 401
          ? 'Сессия завершена.'
          : status === 403
            ? 'Доступ запрещён.'
            : status === 404
              ? 'Предложение или чаты не найдены.'
              : 'Не удалось загрузить предложение или чаты.'}{' '}
        <button
          onClick={() => {
            void source.refetch()
            void chats.refetch()
          }}
        >
          Повторить
        </button>
      </p>
    )
  }
  const offer = source.data
  const sourceChanged = staleNeedsReview || (!!draftSource && draftSource.version !== offer.version)
  return (
    <section className="workspace-page deals-page">
      <Link className="back-link" to="/deals">
        К списку сделок
      </Link>
      <div className="page-heading">
        <div>
          <div className="eyebrow">Сделка</div>
          <h1>{readOnly ? 'Исходный вариант' : 'Создать сделку'}</h1>
        </div>
      </div>
      <div className="card deal-source">
        <p>
          {offer.snapshot.company_name} · Вариант {term} · Источник {offer.snapshot.source_chat.name} (ID{' '}
          {offer.snapshot.source_chat.id})
        </p>
        <p>
          Дата: {offer.snapshot.offer_date} · ИНН: {offer.snapshot.inn ?? 'Не указан'}
        </p>
        <p>
          Ставка источника: {offer.snapshot.source_rate.value ?? 'Не указано'} {offer.snapshot.source_rate.unit ?? ''} ·
          Происхождение: {offer.snapshot.source_rate.provenance ?? 'Не указано'} · Основание:{' '}
          {offer.snapshot.source_rate.basis ?? 'Не указано'} · Формулировка:{' '}
          {offer.snapshot.source_rate.text ?? 'Не указано'}
        </p>
        <p>
          Ставка клиента: {offer.snapshot.client_rate.value ?? 'Не указано'} {offer.snapshot.client_rate.unit ?? ''} ·
          Происхождение: {offer.snapshot.client_rate.provenance ?? 'Не указано'} · Основание:{' '}
          {offer.snapshot.client_rate.basis ?? 'Не указано'} · Формулировка:{' '}
          {offer.snapshot.client_rate.text ?? 'Не указано'}
        </p>
        {offer.snapshot.warnings.length > 0 && (
          <p role="alert">Условия неполны или не подтверждены. Проверьте исходное сообщение.</p>
        )}
        {Object.entries(offer.snapshot.details).map(([key, value]) => (
          <p key={key}>
            {detailLabels[key]}:{' '}
            {value ??
              (offer.snapshot.raw_details[key as keyof typeof offer.snapshot.raw_details] !== null
                ? 'Не представлено текстом'
                : 'Не указано')}
            {value === null && offer.snapshot.raw_details[key as keyof typeof offer.snapshot.raw_details] !== null && (
              <span>
                {' '}
                · Исходное JSON-значение: {offer.snapshot.raw_details[key as keyof typeof offer.snapshot.raw_details]}
              </span>
            )}
          </p>
        ))}
        <details>
          <summary>Исходное сообщение</summary>
          {message.isLoading ? (
            'Загрузка…'
          ) : message.data ? (
            <pre>{message.data.text}</pre>
          ) : (
            <p>
              Сообщение недоступно. <button onClick={() => void message.refetch()}>Повторить</button>
            </p>
          )}
        </details>
      </div>
      {!readOnly && sourceChanged && (
        <section className="card">
          <p role="alert">
            Исходное предложение изменилось. Сверьте показанные условия с черновиком; сохранение приостановлено.
          </p>
          <p>Прежние условия:</p>
          {draftSource &&
            Object.entries(draftSource.snapshot.details).map(([name, value]) => (
              <p key={name}>
                {detailLabels[name]}:{' '}
                {value ??
                  (draftSource.snapshot.raw_details[name as keyof typeof draftSource.snapshot.raw_details] !== null
                    ? 'Не представлено текстом'
                    : 'Не указано')}
                {value === null &&
                  draftSource.snapshot.raw_details[name as keyof typeof draftSource.snapshot.raw_details] !== null && (
                    <span>
                      {' '}
                      · Исходное JSON-значение:{' '}
                      {draftSource.snapshot.raw_details[name as keyof typeof draftSource.snapshot.raw_details]}
                    </span>
                  )}
              </p>
            ))}
          <p>
            Прежняя ставка источника: {draftSource?.snapshot.source_rate.value ?? 'Не указано'}{' '}
            {draftSource?.snapshot.source_rate.unit ?? ''} · Предлагавшийся процент:{' '}
            {draftSource?.suggested_source_percent ?? 'Не указан'}
          </p>
          <p>
            Прежняя ставка клиента: {draftSource?.snapshot.client_rate.value ?? 'Не указано'}{' '}
            {draftSource?.snapshot.client_rate.unit ?? ''} · Предлагавшийся процент:{' '}
            {draftSource?.suggested_sale_percent ?? 'Не указан'}
          </p>
          <p>
            Прежняя сумма: {draftSource?.snapshot.amount ?? 'Не указана'} {draftSource?.snapshot.currency ?? ''}
          </p>
          <p>
            Актуальная сумма: {offer.snapshot.amount ?? 'Не указана'} {offer.snapshot.currency ?? ''}
          </p>
          <p>
            Актуальный предлагаемый процент источника: {offer.suggested_source_percent ?? 'Не указан'} · продажи:{' '}
            {offer.suggested_sale_percent ?? 'Не указан'}
          </p>
          {staleNeedsReview && !staleRefreshReady && (
            <p role="alert">
              Не удалось подтвердить актуальность источника.{' '}
              <button type="button" onClick={() => void refreshStaleSource()}>
                Повторить загрузку
              </button>
            </p>
          )}
          <button
            type="button"
            disabled={staleNeedsReview && !staleRefreshReady}
            onClick={() => {
              setDraftSource(offer)
              setStaleNeedsReview(false)
            }}
          >
            Я сверил условия, использовать новую версию
          </button>
        </section>
      )}
      {notice && <p role="alert">{notice}</p>}
      {!readOnly && uncertain && (
        <p>
          Есть незавершённое намерение.{' '}
          <button
            disabled={pending || operationConflict}
            onClick={() => {
              try {
                const saved = sessionStorage.getItem(key)
                if (saved) void send(saved)
                else setNotice('Хранилище недоступно. Сверьте список сделок вручную.')
              } catch {
                setNotice('Хранилище недоступно. Сверьте список сделок вручную.')
              }
            }}
          >
            Повторить то же намерение
          </button>{' '}
          <button
            disabled={pending}
            onClick={() => {
              try {
                sessionStorage.removeItem(key)
                setUncertain(false)
                setOperationConflict(false)
                setNotice('Предыдущее намерение снято после ручной сверки.')
              } catch {
                setNotice('Хранилище недоступно.')
              }
            }}
          >
            Подтвердить ручную сверку
          </button>
        </p>
      )}
      {!readOnly && (
        <form
          className="card deal-form"
          onSubmit={(event) => {
            event.preventDefault()
            if (lock.current || uncertain || sourceChanged || !draftSource) return
            const data = new FormData(event.currentTarget)
            const amount = blank(data.get('amount'))
            const currency = blank(data.get('currency'))
            const body = JSON.stringify({
              operation_id: crypto.randomUUID(),
              term_id: term,
              source_version: draftSource.version,
              accept_inactive: data.get('accept_inactive') === 'on',
              snapshot_amount_from_source:
                amount === draftSource.snapshot.amount &&
                currency === draftSource.snapshot.currency &&
                data.get('source_amount') === 'on',
              fields: {
                executor_chat_id: Number(data.get('executor')),
                payer: blank(data.get('payer')),
                amount,
                currency,
                source_percent: blank(data.get('source_percent')),
                sale_percent: blank(data.get('sale_percent')),
                comment: blank(data.get('comment')),
                next_action: {
                  text: blank(data.get('action')),
                  due_date: blank(data.get('due_date')),
                  party: blank(data.get('party')),
                },
              },
            })
            try {
              sessionStorage.setItem(key, body)
              setUncertain(true)
              void send(body)
            } catch {
              setNotice('Не удалось сохранить намерение для безопасной сверки. Запись не отправлена.')
            }
          }}
        >
          {(!offer.active || offer.replaced_by != null) && (
            <label>
              <input type="checkbox" name="accept_inactive" required /> Подтверждаю использование снятого или
              заменённого варианта
            </label>
          )}
          <label>
            Исполнитель{' '}
            <select name="executor" required defaultValue="">
              <option value="">Выберите чат</option>
              {chats
                .data!.filter((chat) => !chat.hidden)
                .map((chat) => (
                  <option key={chat.id} value={chat.id}>
                    {chat.name} {chat.platform ?? ''}
                  </option>
                ))}
            </select>
          </label>
          <label>
            Плательщик <input name="payer" maxLength={500} />
          </label>
          <label>
            Сумма <input name="amount" defaultValue={offer.snapshot.amount ?? ''} pattern="\d{1,12}(\.\d{1,6})?" />
          </label>
          <label>
            Валюта <input name="currency" maxLength={32} defaultValue={offer.snapshot.currency ?? ''} />
          </label>
          <label>
            <input type="checkbox" name="source_amount" /> Перенести сумму и валюту из предложения в снимок
          </label>
          <label>
            Процент источника{' '}
            <input
              name="source_percent"
              defaultValue={offer.suggested_source_percent ?? ''}
              pattern="-?\d{1,12}(\.\d{1,6})?"
            />
          </label>
          <label>
            Процент продажи{' '}
            <input
              name="sale_percent"
              defaultValue={offer.suggested_sale_percent ?? ''}
              pattern="-?\d{1,12}(\.\d{1,6})?"
            />
          </label>
          <label>
            Комментарий <textarea name="comment" maxLength={5000} />
          </label>
          <label>
            Следующее действие <input name="action" maxLength={1000} />
          </label>
          <label>
            Дата <input name="due_date" type="date" />
          </label>
          <label>
            Куда{' '}
            <select name="party">
              <option value="">Не указано</option>
              <option value="source">Источнику</option>
              <option value="executor">Исполнителю</option>
            </select>
          </label>
          <p>Файлы можно загрузить после создания сделки.</p>
          <button disabled={pending || uncertain || sourceChanged}>Создать сделку</button>
        </form>
      )}
    </section>
  )
}
