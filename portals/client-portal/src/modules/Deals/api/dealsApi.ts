import { z } from 'zod'
import { apiClient } from '@/core/api/apiClient'
import { decodeApiResponse } from '@/core/api/errors'

const prefix = '/api/client/v1/trading'
const id = z.number().int().positive().safe()
const nullableText = z.string().nullable()
const date = z.string().date()
const decimal = z.string().regex(/^-?\d{1,12}(?:\.\d{1,6})?$/)
const amount = z.string().regex(/^\d{1,12}(?:\.\d{1,6})?$/)
const timestamp = z.string().datetime({ offset: true })
const status = z.enum(['created', 'under_review', 'in_progress', 'paid', 'completed', 'cancelled'])
const chat = z.object({ id, name: z.string(), platform: nullableText }).strict()
const executor = chat.extend({ type: z.literal('chat') }).strict()
const sourceValue = z
  .object({
    value: nullableText,
    unit: nullableText,
    basis: nullableText,
    text: nullableText,
    provenance: nullableText,
  })
  .strict()
const details = z
  .object({
    subject: nullableText,
    delivery: nullableText,
    conditions: nullableText,
    restrictions: nullableText,
    vat: nullableText,
  })
  .strict()
export const offerSchema = z
  .object({
    term_id: id,
    message_id: id,
    offer_date: date,
    company_id: id,
    company_name: z.string(),
    inn: nullableText,
    source_chat: chat,
    source_rate: sourceValue,
    client_rate: sourceValue,
    amount: amount.nullable(),
    currency: nullableText,
    details,
    raw_details: details,
    warnings: z.array(z.enum(['unrepresentable_conditions', 'unconfirmed_conditions'])),
  })
  .strict()
const action = z
  .object({ text: nullableText, due_date: date.nullable(), party: z.enum(['source', 'executor']).nullable() })
  .strict()
const state = z
  .object({
    executor,
    payer: nullableText,
    amount: amount.nullable(),
    currency: nullableText,
    source_percent: decimal.nullable(),
    sale_percent: decimal.nullable(),
    comment: nullableText,
    next_action: action,
    status,
    archived: z.boolean(),
    paid_at: timestamp.nullable(),
    closed_at: timestamp.nullable(),
  })
  .strict()
export const dealSchema = state
  .extend({
    id,
    version: z.string().min(1),
    term_id: id,
    offer: offerSchema,
    created_at: timestamp,
    updated_at: timestamp,
  })
  .strict()
const actor = z.object({ id: z.string(), name: nullableText }).strict()
export const documentSchema = z
  .object({
    id,
    name: z.string(),
    kind: z.enum(['invoice', 'contract', 'payment_confirmation', 'other']).nullable(),
    created_at: timestamp,
    actor,
    availability: z.enum(['available', 'missing', 'corrupt', 'unchecked']),
  })
  .strict()
const history = z
  .object({
    id,
    at: timestamp,
    actor,
    kind: z.enum([
      'created',
      'edited',
      'transitioned',
      'cancelled',
      'restored',
      'corrected',
      'archived',
      'unarchived',
      'document_uploaded',
    ]),
    before: state.nullable(),
    after: state,
    reason: nullableText,
    corrected_event_id: id.nullable(),
    document_ids: z.array(id),
  })
  .strict()
const detail = z.object({ item: dealSchema, history: z.array(history), documents: z.array(documentSchema) }).strict()
const source = z
  .object({
    term_id: id,
    message_id: id,
    version: z.string().min(1),
    active: z.boolean(),
    replaced_by: id.nullable(),
    snapshot: offerSchema,
    suggested_source_percent: decimal.nullable(),
    suggested_sale_percent: decimal.nullable(),
  })
  .strict()
const list = z
  .object({
    items: z.array(dealSchema),
    total: z.number().int().nonnegative().safe(),
    groups: z
      .object({
        overdue: z.number().int().nonnegative(),
        today: z.number().int().nonnegative(),
        future: z.number().int().nonnegative(),
        undated: z.number().int().nonnegative(),
      })
      .strict(),
    archived_unfinished: z.number().int().nonnegative(),
  })
  .strict()
export type Deal = z.infer<typeof dealSchema>
export type DealDetail = z.infer<typeof detail>
export type DealSource = z.infer<typeof source>
export type DealDocument = z.infer<typeof documentSchema>

export async function fetchDeals(params: Record<string, string | number>, signal: AbortSignal) {
  const response = await apiClient.get(`${prefix}/deals`, { params, signal })
  return decodeApiResponse(response, (data) => list.parse(data))
}
export async function fetchDeal(dealId: number, signal: AbortSignal) {
  const response = await apiClient.get(`${prefix}/deals/${dealId}`, { signal })
  return decodeApiResponse(response, (data) => {
    const result = detail.parse(data)
    if (result.item.id !== dealId) throw new Error('Unexpected deal')
    return result
  })
}
export async function fetchDealSource(termId: number, signal: AbortSignal) {
  const response = await apiClient.get(`${prefix}/terms/${termId}/deal-source`, { signal })
  return decodeApiResponse(response, (data) => {
    const result = z.object({ item: source }).strict().parse(data).item
    if (
      result.term_id !== termId ||
      result.snapshot.term_id !== termId ||
      result.message_id !== result.snapshot.message_id
    )
      throw new Error('Unexpected source')
    return result
  })
}
const directory = z
  .object({
    chats: z.array(
      z.object({ id, name: z.string(), platform: nullableText, hidden: z.boolean(), recipient: z.boolean() }).strict(),
    ),
  })
  .strict()
export async function fetchDealChats(signal: AbortSignal) {
  const response = await apiClient.get(`${prefix}/chat-directory`, { signal })
  return decodeApiResponse(response, (data) => directory.parse(data).chats)
}
export async function createDeal(body: unknown) {
  const response = await apiClient.post(`${prefix}/deals`, body, { skipAuthRefresh: true })
  return decodeApiResponse(response, (data) =>
    z.object({ item: dealSchema, duplicate: z.boolean() }).strict().parse(data),
  )
}
export async function editDeal(dealId: number, body: unknown) {
  const response = await apiClient.post(`${prefix}/deals/${dealId}/edit`, body, { skipAuthRefresh: true })
  return decodeApiResponse(response, (data) => z.object({ item: dealSchema }).strict().parse(data).item)
}
export async function transitionDeal(dealId: number, body: unknown) {
  const response = await apiClient.post(`${prefix}/deals/${dealId}/transition`, body, { skipAuthRefresh: true })
  return decodeApiResponse(response, (data) => z.object({ item: dealSchema }).strict().parse(data).item)
}
export async function uploadDealDocuments(dealId: number, body: unknown) {
  const response = await apiClient.post(`${prefix}/deals/${dealId}/documents`, body, { skipAuthRefresh: true })
  return decodeApiResponse(response, (data) =>
    z
      .object({ documents: z.array(documentSchema), version: z.string().min(1), duplicate: z.boolean() })
      .strict()
      .parse(data),
  )
}
export async function downloadDealDocument(dealId: number, documentId: number) {
  const response = await apiClient.get(`${prefix}/deals/${dealId}/documents/${documentId}`, {
    responseType: 'blob',
    skipAuthRefresh: true,
  })
  return response.data as Blob
}

export async function fetchDealMessage(messageId: number, signal: AbortSignal) {
  const response = await apiClient.get(`${prefix}/messages/${messageId}`, { signal })
  return decodeApiResponse(response, (data) =>
    z
      .object({
        id,
        text: z.string(),
        date: z.string(),
        time: nullableText,
        author: nullableText,
        chat: z.string(),
        platform: nullableText,
      })
      .parse(data),
  )
}
