import { useState, type FormEvent } from 'react'
import { useQuery } from '@tanstack/react-query'
import { z } from 'zod'
import { apiClient } from '@/core/api/apiClient'
import { decodeApiResponse } from '@/core/api/errors'

const cardSchema = z.object({ term_id: z.number(), company: z.string(), inn: z.string().nullable(), source_chat: z.string(), date: z.string(), offer_type: z.string(), terms: z.record(z.unknown()), client_fields: z.record(z.unknown()), unknown: z.array(z.string()), match: z.string() }).passthrough()
const searchSchema = z.object({ results: z.array(cardSchema), coverage_warning: z.string() })
const sourcesSchema = z.object({ sources: z.array(z.object({ id: z.number(), name: z.string(), count: z.number() })) })
type Card = z.infer<typeof cardSchema>
type Filters = { date: string; q: string; source_chat_id: string; offer_type: string; category: string; color: string }
function localDate() { const d = new Date(); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}` }
async function search(filters: Filters, signal: AbortSignal) {
  const params = new URLSearchParams(Object.entries(filters).filter(([, value]) => value !== ''))
  const response = await apiClient.get(`/api/client/v1/trading/search?${params}`, { signal })
  return decodeApiResponse(response, (data) => searchSchema.parse(data))
}
async function sources(date: string, signal: AbortSignal) {
  const response = await apiClient.get('/api/client/v1/trading/sources', { params: { date }, signal })
  return decodeApiResponse(response, (data) => sourcesSchema.parse(data).sources)
}
function display(value: unknown): string {
  if (value === null || value === undefined || value === '') return 'Не указано'
  if (typeof value === 'object') return 'Не указано'
  return String(value)
}
const filterUnknown = new Set(['group', 'category', 'color', 'duration', 'rate', 'rate_comparability', 'vat_condition'])
const unknownLabels: Record<string, string> = { category: 'назначение не указано', group: 'группа не определена', color: 'светофор не подтверждён', duration: 'срок не установлен', rate: 'ставка не указана', rate_comparability: 'ставка не сопоставима', vat_condition: 'условие НДС не установлено или противоречиво', invoice_review: 'счёт требует проверки', invoice_document_review: 'файл или данные счёта требуют проверки', possible_invoice_match_review: 'возможное совпадение счёта требует проверки', markup_not_agreed: 'наценка не согласована', rate_unit_unknown: 'единица ставки не указана', duration_unit_unknown: 'единица срока не указана', duration_range_review: 'диапазон срока требует проверки', duration_day_type_review: 'тип дней требует проверки', unsupported_structured_condition: 'сложные условия требуют проверки', color_provenance_review: 'светофор требует подтверждения', company_vat_conflict: 'расхождение в НДС компании', source_missing_or_changed: 'исходное сообщение отсутствует или изменено', identity_review: 'ИНН или идентичность не подтверждены', terms_review: 'условия требуют проверки', rate_unknown: 'ставка не указана', multiple_sources_review: 'несколько источников требуют сравнения', possible_identity_conflict_review: 'возможен конфликт идентичности', message_versions_review: 'есть версии исходного сообщения', invalid_field_provenance_review: 'происхождение поля не подтверждено', inn_unverified: 'ИНН не подтверждён', unrendered_fields_review: 'необходимо проверить условия', reclassified_invoice_document_review: 'файл счёта требует проверки' }
function object(value: unknown): Record<string, unknown> { return value && typeof value === 'object' && !Array.isArray(value) ? value as Record<string, unknown> : {} }
function CardDetails({ card }: { card: Card }) {
  const invoice = object(card.invoice); const publicText = object(card.public_text); const vat = object(card.vat_condition); const companyVat = object(card.company_vat)
  const field = (name: string, fallback: unknown) => Object.prototype.hasOwnProperty.call(card.client_fields, name) ? card.client_fields[name] : fallback
  const finalRate = field('final_rate', card.final_rate)
  return <details><summary>Просмотреть карточку</summary><dl className="trading-details">
    <div><dt>ИНН</dt><dd>{display(card.inn)}</dd></div>
    <div><dt>Источник</dt><dd>{card.source_chat}</dd></div>
    <div><dt>Дата</dt><dd>{card.date}</dd></div>
    <div><dt>Тип</dt><dd>{card.offer_type === 'invoice' ? 'Оплата счёта' : 'Компания'}</dd></div>
    <div><dt>Назначение для клиента</dt><dd>{display(field('subject', card.terms.purpose ?? card.terms.purposes ?? card.terms.assignment ?? card.terms.category ?? invoice.subject))}</dd></div>
    <div><dt>Исходная ставка</dt><dd>{display(card.terms.rate)} {display(card.terms.rate_unit)}</dd></div>
    <div><dt>Цена для клиента</dt><dd>{display(finalRate)}</dd></div>
    <div><dt>Наценка, п.п.</dt><dd>{display(card.markup)}</dd></div>
    <div><dt>Выдача</dt><dd>{display(field('delivery', card.terms.delivery ?? card.terms.delivery_time ?? card.terms.duration_text ?? card.terms.duration ?? card.terms.term))}</dd></div>
    <div><dt>НДС предложения</dt><dd>{vat.status === 'conflict' ? 'Есть расхождение' : display(vat.value)}</dd></div>
    <div><dt>НДС компании</dt><dd>{companyVat.conflict === true ? 'Есть расхождение' : display(companyVat.value)}</dd></div>
    {card.offer_type === 'invoice' && <><div><dt>Номер счёта</dt><dd>{display(invoice.number)}</dd></div><div><dt>Сумма счёта</dt><dd>{display(invoice.amount)} · валюта: {display(invoice.currency)}</dd></div><div><dt>Расхождения счёта</dt><dd>{Array.isArray(invoice.discrepancies) && invoice.discrepancies.length ? invoice.discrepancies.map((x) => display(x)).join('; ') : 'Не указаны'}</dd></div></>}
    {publicText.stale === true && <div><dt>Текст для клиента</dt><dd>Сохранённый текст может устареть; проверьте его перед использованием.</dd></div>}
    {typeof publicText.preview === 'string' && <div><dt>Текст для клиента</dt><dd className="trading-text">{publicText.preview}</dd></div>}
  </dl></details>
}
export function TradingPage() {
  const [draft, setDraft] = useState<Filters>(() => ({ date: localDate(), q: '', source_chat_id: '', offer_type: '', category: '', color: '' }))
  const [filters, setFilters] = useState(draft)
  const sourceQuery = useQuery({ queryKey: ['trading-sources', draft.date], queryFn: ({ signal }) => sources(draft.date, signal), enabled: !!draft.date })
  const results = useQuery({ queryKey: ['trading-search', filters], queryFn: ({ signal }) => search(filters, signal), enabled: !!filters.date })
  const change = (key: keyof Filters, value: string) => setDraft((old) => ({ ...old, [key]: value, ...(key === 'date' ? { source_chat_id: '' } : {}) }))
  const submit = (event: FormEvent) => { event.preventDefault(); setFilters({ ...draft }) }
  return <section className="trading-page"><h1>Предложения</h1><p>Предложения за выбранную дату. Готовность к передаче проверяется отдельно.</p>
    <form className="card trading-filters" onSubmit={submit}>
      <label>Дата<input type="date" required value={draft.date} onChange={(e) => change('date', e.target.value)} /></label>
      <label>Поиск<input type="search" value={draft.q} onChange={(e) => change('q', e.target.value)} placeholder="Компания или ИНН" /></label>
      <label>Источник<select value={draft.source_chat_id} onChange={(e) => change('source_chat_id', e.target.value)} disabled={sourceQuery.isPending || sourceQuery.isError}><option value="">Все источники</option>{sourceQuery.data?.map((source) => <option key={source.id} value={source.id}>{source.name} · {source.count}</option>)}</select></label>
      {sourceQuery.isError && <p role="alert">Не удалось загрузить источники. <button type="button" className="secondary" onClick={() => { void sourceQuery.refetch() }}>Повторить</button></p>}
      <label>Тип предложения<select value={draft.offer_type} onChange={(e) => change('offer_type', e.target.value)}><option value="">Все</option><option value="company">Компании</option><option value="invoice">Оплата счёта</option></select></label>
      <label>Назначение<input value={draft.category} onChange={(e) => change('category', e.target.value)} /></label>
      <label>Светофор<select value={draft.color} onChange={(e) => change('color', e.target.value)}><option value="">Любой</option><option value="green">Зелёный</option><option value="yellow">Жёлтый</option></select></label>
      <button type="submit">Найти</button>
    </form>
    {results.isFetching && <p role="status">Загружаем предложения…</p>}
    {results.isError && <p role="alert">Не удалось загрузить предложения. <button type="button" className="secondary" onClick={() => { void results.refetch() }}>Повторить</button></p>}
    {!results.isFetching && !results.isError && results.data && <><p>{results.data.coverage_warning}</p><p>Параметры поиска: дата {filters.date}; запрос {filters.q || 'все'}; источник {filters.source_chat_id ? (draft.date === filters.date ? (sourceQuery.data?.find((source) => String(source.id) === filters.source_chat_id)?.name ?? filters.source_chat_id) : filters.source_chat_id) : 'все'}; тип {filters.offer_type === 'company' ? 'компании' : filters.offer_type === 'invoice' ? 'оплата счёта' : 'все'}; назначение {filters.category || 'любое'}; светофор {filters.color === 'green' ? 'зелёный' : filters.color === 'yellow' ? 'жёлтый' : 'любой'}.</p>{results.data.results.length === 0 ? <p>Ничего не найдено за выбранную дату.</p> : <>{[['Предложения', (card: Card) => card.unknown.length === 0 && card.match === 'full'], ['Предложения с вопросами на проверке', (card: Card) => card.unknown.length > 0 && !card.unknown.some((x) => filterUnknown.has(x))], ['Соответствие фильтрам не установлено', (card: Card) => card.unknown.some((x) => filterUnknown.has(x)) || (card.match === 'possible' && card.unknown.length === 0)]].map(([title, predicate]) => { const cards = results.data!.results.filter(predicate as (card: Card) => boolean); return cards.length > 0 && <section key={title as string}><h2>{title as string} · {cards.length}</h2><ul className="trading-list">{cards.map((card) => <li className="card" key={card.term_id}><h3>{card.company}</h3><p>{card.source_chat} · {card.offer_type === 'invoice' ? 'Оплата счёта' : 'Компания'}</p>{card.unknown.length > 0 && <p>Требует проверки: {card.unknown.map((x) => unknownLabels[x] ?? 'требуется дополнительная проверка').join(', ')}</p>}<CardDetails card={card} /></li>)}</ul></section> })}</>}</>}
  </section>
}
