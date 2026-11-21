// HTTP calls of the Trading module: offers, cards, search, catalogs. One function per route call the UI makes.
// Paths, parameters, request bodies and the strict Zod schemas are exactly what the components used before.
import { queryOptions } from '@tanstack/react-query'
import { z } from 'zod'
import { apiClient } from '@/core/api/apiClient'
import { decodeApiResponse, projectApiError } from '@/core/api/errors'
import { cardSchema } from '../model/tradingSchema'

export const TRADING_PREFIX = '/api/client/v1/trading'

// Two reads that are compared with each other. A request that fails (network, HTTP status) rejects at once, as the
// raw requests did before the answers were decoded in this module. A wrong response shape (decodeApiResponse marks it
// with the code api_response_contract_invalid) used to surface only after both requests had finished, so it is held
// until then: the caller does not release its lock on a malformed answer while the other request is still running.
type Held<T> = { value: T } | { contractError: unknown }
const holdContractError = <T>(read: Promise<T>): Promise<Held<T>> =>
  read.then(
    (value) => ({ value }),
    (error) => {
      if (projectApiError(error).code !== 'api_response_contract_invalid') throw error
      return { contractError: error }
    },
  )
export async function readBoth<A, B>(first: Promise<A>, second: Promise<B>): Promise<[A, B]> {
  const [a, b] = await Promise.all([holdContractError(first), holdContractError(second)])
  if ('contractError' in a) throw a.contractError
  if ('contractError' in b) throw b.contractError
  return [a.value, b.value]
}

const searchOffersSchema = z.object({ results: z.array(cardSchema), coverage_warning: z.string() })
// The page search: the filters go into the query string.
export async function searchOffers(filters: Record<string, string>, signal: AbortSignal) {
  const params = new URLSearchParams(Object.entries(filters).filter(([, value]) => value !== ''))
  const response = await apiClient.get(`${TRADING_PREFIX}/search?${params}`, { signal })
  return decodeApiResponse(response, (data) => searchOffersSchema.parse(data))
}

const dayResultsSchema = z.object({ results: z.array(cardSchema) })
// The cards of one day, used to compare a card with the server state before and after a write.
export async function searchCards(date: string, signal?: AbortSignal) {
  const response = await apiClient.get(`${TRADING_PREFIX}/search`, { params: { date }, signal })
  return decodeApiResponse(response, (data) => dayResultsSchema.parse(data).results)
}

export const productGroupsQuery = queryOptions({
  queryKey: ['trading-groups'],
  queryFn: async ({ signal }) => {
    const response = await apiClient.get(`${TRADING_PREFIX}/product-groups`, { signal })
    return decodeApiResponse(response, (data) => z.object({ groups: z.array(z.string()) }).parse(data).groups)
  },
})

export const vatOptionsQuery = queryOptions({
  queryKey: ['trading-vat'],
  queryFn: async ({ signal }) => {
    const response = await apiClient.get(`${TRADING_PREFIX}/vat-options`, { signal })
    return decodeApiResponse(response, (data) => z.object({ values: z.array(z.string()) }).parse(data).values)
  },
})

const sourcesSchema = z.object({ sources: z.array(z.object({ id: z.number(), name: z.string(), count: z.number() })) })
export async function fetchSources(date: string, signal: AbortSignal) {
  const response = await apiClient.get(`${TRADING_PREFIX}/sources`, { params: { date }, signal })
  return decodeApiResponse(response, (data) => sourcesSchema.parse(data).sources)
}

const messageSchema = z.object({
  id: z.number().int().positive(),
  text: z.string(),
  date: z.string(),
  time: z.string().nullable(),
  author: z.string().nullable(),
  chat: z.string(),
  platform: z.string().nullable(),
})
export async function fetchSourceMessage(id: number, signal: AbortSignal) {
  const response = await apiClient.get(`${TRADING_PREFIX}/messages/${id}`, { signal })
  return decodeApiResponse(response, (data) => {
    const result = messageSchema.parse(data)
    if (result.id !== id) throw new Error('Неверный источник')
    return result
  })
}

const record = z.record(z.unknown())
const reviewSchema = z.object({
  items: z.array(record),
  documents: z.array(record),
  requests: z.array(record),
  document_issues: z.array(record),
})
export async function fetchReview(signal: AbortSignal) {
  const response = await apiClient.get(`${TRADING_PREFIX}/review`, { signal })
  return decodeApiResponse(response, (data) => reviewSchema.parse(data))
}

const withdrawnSchema = z.object({
  term_id: z.number().int().positive(),
  company: z.string(),
  inn: z.string().nullable(),
  source_chat: z.string(),
  date: z.string(),
  version: z.string().min(1),
  reopenable: z.boolean(),
})
export type Withdrawn = z.infer<typeof withdrawnSchema>
export async function fetchWithdrawn(date: string) {
  const response = await apiClient.get(`${TRADING_PREFIX}/withdrawn`, { params: { date } })
  return decodeApiResponse(response, (data) => z.object({ items: z.array(withdrawnSchema) }).parse(data).items)
}

const lifecycleResultSchema = z.object({ term_id: z.number().int().positive(), active: z.boolean() })
export async function postLifecycle(termId: number, payload: unknown) {
  const response = await apiClient.post(`${TRADING_PREFIX}/terms/${termId}/lifecycle`, payload, {
    skipAuthRefresh: true,
  })
  return decodeApiResponse(response, (data) => lifecycleResultSchema.parse(data))
}

// Creating an offer.
const companySchema = z.object({ id: z.number(), name: z.string(), inn: z.string().nullable() })
export type Company = z.infer<typeof companySchema>
export async function fetchCompanies(q: string) {
  const response = await apiClient.get(`${TRADING_PREFIX}/companies?${new URLSearchParams({ q })}`, {
    signal: undefined,
  })
  return decodeApiResponse(response, (data) => z.object({ companies: z.array(companySchema) }).parse(data))
}

const createChatsSchema = z.object({
  chats: z.array(z.object({ id: z.number(), name: z.string(), hidden: z.boolean() })),
})
export async function fetchCreateChats(signal: AbortSignal) {
  const response = await apiClient.get(`${TRADING_PREFIX}/chat-directory`, { signal })
  return decodeApiResponse(response, (data) => createChatsSchema.parse(data))
}

const createResultSchema = z.object({
  item: cardSchema,
  duplicate: z.boolean(),
  term_id: z.number().int().positive(),
  invoice_id: z.number().int().positive().nullable(),
})
export async function postCreateOffer(payload: unknown) {
  const response = await apiClient.post(`${TRADING_PREFIX}/offers/create`, payload)
  return decodeApiResponse(response, (data) => createResultSchema.parse(data))
}

// Editing the card.
export const editableCardSchema = cardSchema.extend({
  version: z.string().min(1),
  public_text: z.object({ revision: z.number().int().nullable() }).passthrough(),
  client_comment: z.object({ revision: z.number().int().nullable() }).passthrough(),
  operator_review: z.object({ revision: z.number().int().nullable() }).passthrough(),
})
export async function postCard(termId: number, body: unknown) {
  const response = await apiClient.post(`${TRADING_PREFIX}/terms/${termId}/card`, body, { skipAuthRefresh: true })
  return decodeApiResponse(response, (data) => z.object({ item: editableCardSchema }).parse(data).item)
}

// Editing the public text.
const publicTextSchema = z
  .object({
    revision: z.number().int().positive().nullable(),
    text: z.string(),
    preview: z.string(),
    stale: z.boolean(),
    warnings: z.array(z.string()),
  })
  .passthrough()
export const publicTextCardSchema = cardSchema.extend({ version: z.string().min(1), public_text: publicTextSchema })
const publicTextResultSchema = publicTextSchema.extend({
  term_id: z.number().int().positive(),
  version: z.string().min(1),
  revision: z.number().int().positive(),
})
export async function postPublicText(termId: number, body: unknown) {
  const response = await apiClient.post(`${TRADING_PREFIX}/terms/${termId}/public-text`, body, {
    skipAuthRefresh: true,
  })
  return decodeApiResponse(response, (data) => publicTextResultSchema.parse(data))
}
