// HTTP calls of the Trading module for chats, the recipient queue and transfers (blocks, sends, corrections).
import { z } from 'zod'
import { apiClient } from '@/core/api/apiClient'
import { decodeApiResponse } from '@/core/api/errors'
import { TRADING_PREFIX } from './tradingApi'

// Chat management.
const chatDirectoryEntrySchema = z.object({
  id: z.number().int().positive(),
  name: z.string(),
  recipient: z.boolean(),
  hidden: z.boolean(),
  platform: z.string().nullable(),
})
export type ChatDirectoryEntry = z.infer<typeof chatDirectoryEntrySchema>
const chatDirectorySchema = z.object({ chats: z.array(chatDirectoryEntrySchema) })
export async function fetchChatDirectory() {
  const response = await apiClient.get(`${TRADING_PREFIX}/chat-directory`)
  return decodeApiResponse(response, (data) => chatDirectorySchema.parse(data).chats)
}

const chatOperationPaths = {
  create: 'chat',
  recipient: 'recipient',
  platform: 'chat-platform',
  visibility: 'chat-visibility',
}
// The result is deliberately not decoded: the caller treats any answer as "to be reconciled with the directory".
export async function postChatOperation(kind: keyof typeof chatOperationPaths, body: unknown) {
  await apiClient.post(`${TRADING_PREFIX}/${chatOperationPaths[kind]}`, body, { skipAuthRefresh: true })
}

// Recipient chats and queue.
const countsSchema = z.object({
  pending: z.number().int().nonnegative(),
  review: z.number().int().nonnegative(),
  sent: z.number().int().nonnegative(),
  excluded: z.number().int().nonnegative(),
  withdrawn: z.number().int().nonnegative(),
})
const chatOverviewSchema = z.object({
  chats: z.array(
    z.object({
      id: z.number().int().positive(),
      name: z.string(),
      recipient: z.boolean(),
      hidden: z.boolean(),
      platform: z.string().nullable(),
      counts: countsSchema,
    }),
  ),
  past_dates: z.array(z.object({ date: z.string(), count: z.number().int().nonnegative() })),
})
export async function fetchChats(date: string, signal?: AbortSignal) {
  const response = await apiClient.get(`${TRADING_PREFIX}/chats`, { params: { date }, signal })
  return decodeApiResponse(response, (data) => chatOverviewSchema.parse(data))
}

const queueTaskSchema = z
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
export type QueueTask = z.infer<typeof queueTaskSchema>
const queueSchema = z.object({ tasks: z.array(queueTaskSchema), coverage: z.string() })
export async function fetchQueue(date: string, chatId: number | null, signal?: AbortSignal) {
  const response = await apiClient.get(`${TRADING_PREFIX}/tasks`, { params: { date, chat_id: chatId }, signal })
  return decodeApiResponse(response, (data) => queueSchema.parse(data))
}

// Preparation of a transfer block.
export const preparationTaskSchema = z
  .object({
    id: z.number().int().positive(),
    term_id: z.number().int().positive(),
    company: z.string(),
    status: z.string(),
    version: z.string().min(1),
  })
  .passthrough()
export type PreparationTask = z.infer<typeof preparationTaskSchema>
const preparationQueueSchema = z.object({ tasks: z.array(preparationTaskSchema) })
export async function fetchPreparationTasks(date: string, chatId: number) {
  const response = await apiClient.get(`${TRADING_PREFIX}/tasks`, { params: { date, chat_id: chatId } })
  return decodeApiResponse(response, (data) => preparationQueueSchema.parse(data).tasks)
}

const createdBlockSchema = z.object({
  id: z.number().int().positive(),
  version: z.string().min(1),
  text: z.string(),
  task_ids: z.array(z.number().int().positive()),
  stale: z.boolean(),
  warnings: z.array(z.unknown()),
})
export async function postBlock(payload: unknown) {
  const response = await apiClient.post(`${TRADING_PREFIX}/blocks`, payload, { skipAuthRefresh: true })
  return decodeApiResponse(response, (data) => createdBlockSchema.parse(data))
}

const preparedBlockSchema = z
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
export type PreparedBlock = z.infer<typeof preparedBlockSchema>
export async function fetchPreparedBlock(id: number) {
  const response = await apiClient.get(`${TRADING_PREFIX}/blocks/${id}`)
  return decodeApiResponse(response, (data) => preparedBlockSchema.parse(data))
}

const previewSchema = z.object({
  text: z.string(),
  term_ids: z.array(z.number().int().positive()),
  warnings: z.array(z.object({ term_id: z.number(), reason: z.string() })),
})
export type CommonPreview = z.infer<typeof previewSchema>
export async function postCommonPreview(payload: unknown) {
  const response = await apiClient.post(`${TRADING_PREFIX}/common-preview`, payload)
  return decodeApiResponse(response, (data) => previewSchema.parse(data))
}

// Confirmation of a send.
export const confirmationBlockSchema = z.object({
  id: z.number().int().positive(),
  version: z.string().min(1),
  stale: z.boolean(),
  chat_id: z.number().int().positive(),
  date: z.string(),
  task_ids: z.array(z.number().int().positive()),
  items: z.array(z.object({ id: z.number().int().positive(), company: z.string() }).passthrough()),
  documents: z.array(z.object({ id: z.number().int().positive() }).passthrough()),
  document_candidates: z.array(
    z.object({ id: z.number().int().positive(), name: z.string(), ready: z.boolean() }).passthrough(),
  ),
})
export type ConfirmationBlock = z.infer<typeof confirmationBlockSchema>
export async function fetchConfirmationBlock(id: number) {
  const response = await apiClient.get(`${TRADING_PREFIX}/blocks/${id}`)
  return decodeApiResponse(response, (data) => confirmationBlockSchema.parse(data))
}

const sendFactsSchema = z.object({
  sends: z.array(
    z.object({
      id: z.number().int().positive(),
      block_id: z.number().int().positive(),
      actual_text: z.string().nullable(),
      actual_time: z.string().nullable(),
      term_id: z.number().int().positive().nullable(),
      document_id: z.number().int().positive().nullable(),
      corrections: z.array(
        z.object({
          id: z.number().int().positive(),
          reason: z.string(),
          cancels: z.union([z.boolean(), z.number()]),
        }),
      ),
    }),
  ),
})
export async function fetchSendFacts() {
  const response = await apiClient.get(`${TRADING_PREFIX}/history`)
  return decodeApiResponse(response, (data) => sendFactsSchema.parse(data).sends)
}

const sendResultSchema = z.object({
  id: z.number().int().positive(),
  send_ids: z.array(z.number().int().positive()).min(1),
  warning: z.string().nullable(),
})
export async function postBlockSend(blockId: number, payload: unknown) {
  const response = await apiClient.post(`${TRADING_PREFIX}/blocks/${blockId}/send`, payload, {
    skipAuthRefresh: true,
  })
  return decodeApiResponse(response, (data) => sendResultSchema.parse(data))
}

// History and corrections.
const sendSchema = z.object({
  id: z.number().int().positive(),
  block_id: z.number().int().positive(),
  term_id: z.number().int().positive().nullable(),
  document_id: z.number().int().positive().nullable(),
  actual_text: z.string().nullable(),
  actual_time: z.string().nullable(),
  recorded_at: z.string(),
  corrections: z.array(
    z.object({
      id: z.number().int().positive(),
      send_id: z.number().int().positive(),
      reason: z.string(),
      cancels: z.union([z.boolean(), z.number()]),
      recorded_at: z.string(),
    }),
  ),
})
export type Send = z.infer<typeof sendSchema>
const historySchema = z.object({ sends: z.array(sendSchema) })
export async function fetchHistory() {
  const response = await apiClient.get(`${TRADING_PREFIX}/history`)
  return decodeApiResponse(response, (data) => historySchema.parse(data))
}

const repeatBlockSchema = z.object({ id: z.number().int().positive() }).passthrough()
export async function fetchRepeatBlock(id: number) {
  const response = await apiClient.get(`${TRADING_PREFIX}/blocks/${id}`)
  return decodeApiResponse(response, (data) => repeatBlockSchema.parse(data))
}

const correctionResultSchema = z.object({ correction_id: z.number().int().positive() })
export async function postCorrection(body: unknown) {
  const response = await apiClient.post(`${TRADING_PREFIX}/correction`, body, { skipAuthRefresh: true })
  return decodeApiResponse(response, (data) => correctionResultSchema.parse(data))
}
