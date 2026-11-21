import { useEffect, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { z } from 'zod'
import { apiClient } from '@/core/api/apiClient'
import { decodeApiResponse } from '@/core/api/errors'
import { SourceMessage } from './SourceMessage'
import { unknownLabels } from './unknownLabels'

const record = z.record(z.unknown())
const schema = z.object({
  items: z.array(record),
  documents: z.array(record),
  requests: z.array(record),
  document_issues: z.array(record),
})
const str = (value: unknown) =>
  typeof value === 'string' && value.trim()
    ? value
    : typeof value === 'number' && Number.isFinite(value)
      ? String(value)
      : 'не указано'
const number = (value: unknown): number | null =>
  typeof value === 'number' && Number.isSafeInteger(value) && value > 0 ? value : null
const obj = (value: unknown): Record<string, unknown> =>
  value && typeof value === 'object' && !Array.isArray(value) ? (value as Record<string, unknown>) : {}
const reasonLabels: Record<string, string> = {
  ...unknownLabels,
  document_unverified: 'документ не подтверждён',
  document_conflict: 'расхождение в документе',
  document_missing_or_changed: 'файл отсутствует или изменён',
  classification_review: 'классификацию нужно проверить',
}
function reasons(value: unknown, fallback?: unknown) {
  const entries = Array.isArray(value) ? value : fallback ? [fallback] : []
  return entries.length
    ? entries
        .map((value) =>
          typeof value === 'string'
            ? (reasonLabels[value] ?? (/^[a-z0-9_]{1,100}$/.test(value) ? value : 'требуется дополнительная проверка'))
            : 'требуется дополнительная проверка',
        )
        .join('; ')
    : 'причина не указана'
}
function ReviewDownload({ id, name }: { id: number; name: string }) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(false)
  const controller = useRef<AbortController | null>(null)
  useEffect(
    () => () => {
      controller.current?.abort()
    },
    [],
  )
  const download = async () => {
    if (controller.current) return
    const request = new AbortController()
    controller.current = request
    setBusy(true)
    setError(false)
    try {
      const response = await apiClient.get(`/api/client/v1/trading/documents/${id}`, {
        responseType: 'blob',
        signal: request.signal,
      })
      if (request.signal.aborted) return
      if (!(response.data instanceof Blob)) throw new Error('invalid file')
      const url = URL.createObjectURL(response.data)
      try {
        const link = document.createElement('a')
        link.href = url
        link.download =
          Array.from(name, (ch) =>
            ch === '/' || ch === '\\' || ch.charCodeAt(0) < 32 || ch.charCodeAt(0) === 127 ? '_' : ch,
          ).join('') || 'Документ'
        document.body.appendChild(link)
        link.click()
        link.remove()
      } finally {
        URL.revokeObjectURL(url)
      }
    } catch {
      if (!request.signal.aborted) setError(true)
    } finally {
      controller.current = null
      if (!request.signal.aborted) setBusy(false)
    }
  }
  return (
    <div>
      <button
        type="button"
        disabled={busy}
        onClick={() => {
          void download()
        }}
      >
        {busy ? 'Скачиваем…' : 'Скачать документ'}
      </button>
      {error && <p role="alert">Не удалось скачать документ. Проверьте его доступность и целостность.</p>}
    </div>
  )
}
export function RegistryReview({ owner }: { owner: string }) {
  const query = useQuery({
    queryKey: ['registry-review', owner],
    refetchOnMount: 'always',
    queryFn: async ({ signal }) => {
      const response = await apiClient.get('/api/client/v1/trading/review', { signal })
      return decodeApiResponse(response, (data) => schema.parse(data))
    },
  })
  return (
    <section className="review-panel">
      <div className="eyebrow">Открытые вопросы</div>
      <h2>Вопросы для проверки</h2>
      <p>Список относится к загруженным данным и не подтверждает полноту истории. Даты указаны по источникам.</p>
      <button
        type="button"
        disabled={query.isFetching}
        onClick={() => {
          void query.refetch()
        }}
      >
        Обновить список проверки
      </button>
      {query.isFetching ? (
        <p role="status">Загружаем вопросы…</p>
      ) : query.isError ? (
        <p role="alert">Не удалось загрузить список проверки. Повторите запрос.</p>
      ) : (
        query.data && (
          <>
            {Object.values(query.data).every((items) => items.length === 0) && (
              <p>Открытых вопросов в загруженных данных нет.</p>
            )}
            {query.data.items.length > 0 && (
              <section>
                <h3>Предложения · {query.data.items.length}</h3>
                <ul>
                  {query.data.items.map((item, index) => {
                    const terms = obj(item.terms)
                    const invoice = obj(item.invoice)
                    return (
                      <li key={number(item.term_id) ?? index}>
                        <strong>{str(item.company)}</strong> ·{' '}
                        {item.offer_type === 'invoice'
                          ? 'Оплата счёта'
                          : item.offer_type === 'company'
                            ? 'Компания'
                            : 'тип не указан'}
                        <p>
                          Источник: {str(item.source_chat)} · {str(item.date)} · ИНН {str(item.inn)}
                        </p>
                        <p>
                          Условия: {str(terms.category)} · ставка {str(terms.rate_text ?? terms.rate)} · счёт{' '}
                          {str(invoice.number)}
                        </p>
                        <p>Причины: {reasons(item.reasons)}</p>
                        <SourceMessage id={item.message_id} />
                      </li>
                    )
                  })}
                </ul>
              </section>
            )}
            {query.data.documents.length > 0 && (
              <section>
                <h3>Документы · {query.data.documents.length}</h3>
                <ul>
                  {query.data.documents.map((item, index) => {
                    const id = number(item.id)
                    const name = str(item.name)
                    return (
                      <li key={id ?? index}>
                        <strong>{name}</strong> · {str(item.company)}
                        <p>
                          Источник: {str(item.source_chat)} · {str(item.date)} · ИНН {str(item.inn)}
                        </p>
                        <p>
                          Статус:{' '}
                          {(
                            {
                              verified: 'подтверждён',
                              unverified: 'не подтверждён',
                              conflict: 'есть расхождение',
                            } as Record<string, string>
                          )[str(item.status)] ?? 'не указан'}{' '}
                          · Причины: {reasons(item.reasons)}
                        </p>
                        <SourceMessage id={item.message_id} />
                        {id && <ReviewDownload id={id} name={name} />}
                      </li>
                    )
                  })}
                </ul>
              </section>
            )}
            {query.data.requests.length > 0 && (
              <section>
                <h3>Неоднозначные заявки · {query.data.requests.length}</h3>
                <ul>
                  {query.data.requests.map((item, index) => (
                    <li key={number(item.request_id) ?? index}>
                      <p>
                        Источник: {str(item.source_chat)} · {str(item.date)}
                      </p>
                      <p>Причины: {reasons(item.reasons)}</p>
                      <p>Текст: {str(obj(item.data).text)}</p>
                      <SourceMessage id={item.message_id} />
                    </li>
                  ))}
                </ul>
              </section>
            )}
            {query.data.document_issues.length > 0 && (
              <section>
                <h3>Проблемы файлов · {query.data.document_issues.length}</h3>
                <ul>
                  {query.data.document_issues.map((item, index) => (
                    <li key={number(item.id) ?? index}>
                      <strong>{str(item.name)}</strong>
                      <p>
                        Записано: {str(item.recorded_at)} ·{' '}
                        {number(item.company_id) ? 'Компания указана' : 'Компания не установлена'}
                      </p>
                      <p>Причины: {reasons(item.reasons, item.reason)}</p>
                      <p>
                        {item.file_available === true
                          ? 'Копия сохранена; связь с компанией и проверка не подтверждены.'
                          : 'Копия файла не подтверждена или недоступна.'}
                      </p>
                      <SourceMessage id={item.message_id} />
                    </li>
                  ))}
                </ul>
              </section>
            )}
          </>
        )
      )}
    </section>
  )
}
