import { z } from 'zod'
import { apiClient } from '@/core/api/apiClient'
import { decodeApiResponse } from '@/core/api/errors'
import { camelize, instant, tgId } from './telegramApi'

const base = '/api/client/v1/trading/telegram'
const uuid = z.string().uuid()
const revision = z.string().min(1)
const id = z.number().int().positive().safe()
const status = z.enum(['pending', 'in_flight', 'completed', 'partial', 'rejected', 'unknown', 'cancelled'])
const pauseReason = z.enum([
  'rate_limit',
  'ambiguous_delivery',
  'binding_changed',
  'bot_changed',
  'file_unavailable',
  'worker_recovery',
  'chat_migrated',
  'manual_review',
])
const reasonCode = z.enum([
  'telegram_rejected',
  'rate_limited',
  'network_ambiguous',
  'telegram_message_id_zero',
  'worker_interrupted',
  'late_result_conflict',
])
const attemptState = z.enum(['pending', 'in_flight', 'accepted', 'rejected', 'unknown'])
const file = z
  .object({
    file_id: uuid,
    name: z.string(),
    mime_type: z.string().nullable(),
    size_bytes: z.number().int().nonnegative().safe(),
    sha256: z.string().regex(/^[0-9a-f]{64}$/),
    state: z.enum(['available', 'unavailable', 'corrupt']),
  })
  .strict()
const attempt = z
  .object({
    attempt_id: uuid,
    state: attemptState,
    cancelled: z.boolean(),
    late_conflict: z.boolean(),
    conflict_observation_ids: z.array(uuid),
    telegram_message_id: tgId.nullable(),
    telegram_message_id_zero: z.boolean(),
    started_at: instant.nullable(),
    completed_at: instant.nullable(),
    reason_code: reasonCode.nullable(),
    retry_after_seconds: z.number().int().nonnegative().nullable(),
    next_attempt_at: instant.nullable(),
  })
  .strict()
const observation = z
  .object({
    observation_id: uuid,
    attempt_id: uuid,
    at: instant,
    result: z.enum(['accepted', 'rejected']),
    telegram_message_id: tgId.nullable(),
    reason_code: reasonCode.nullable(),
  })
  .strict()
const action = z.enum([
  'confirm_sent',
  'confirm_rejected',
  'cancel_remaining',
  'retry_rejected',
  'resolve_late_conflict',
  'acknowledge_duplicate',
])
const resolution = z.enum(['confirm_sent', 'confirm_rejected'])
const decision = z
  .object({
    decision_id: uuid,
    action,
    resolution: resolution.nullable(),
    attempt_id: uuid.nullable(),
    observation_ids: z.array(uuid),
    reason: z.string(),
    actor_id: z.string(),
    at: instant,
  })
  .strict()
const part = z
  .object({
    part_id: uuid,
    order: z.number().int().safe(),
    kind: z.enum(['text', 'file', 'file_caption']),
    text: z.string().nullable(),
    file: file.nullable(),
    status: attemptState,
    cancelled: z.boolean(),
    pause_reason: pauseReason.nullable(),
    attempts: z.array(attempt),
    decisions: z.array(decision),
    late_observations: z.array(observation),
    late_conflict: z.boolean(),
    duplicate_risk: z.enum(['none', 'unresolved', 'acknowledged']),
  })
  .strict()
  .superRefine((v, ctx) => {
    if (
      (v.kind === 'text' && (!v.text || v.file !== null)) ||
      (v.kind === 'file' && (v.text !== null || v.file === null)) ||
      (v.kind === 'file_caption' && (!v.text || v.file === null))
    )
      ctx.addIssue({ code: z.ZodIssueCode.custom })
  })
const result = z
  .object({
    binding_id: uuid,
    internal_chat_id: id,
    internal_name: z.string(),
    telegram_title: z.string().nullable(),
    telegram_chat_id: tgId,
    bot_id: tgId,
    state: status,
    pause_reason: pauseReason.nullable(),
    parts: z.array(part),
  })
  .strict()
const operation = z
  .object({
    operation_id: uuid,
    preview_id: uuid,
    bot_id: tgId,
    bot_name: z.string(),
    revision,
    created_at: instant,
    updated_at: instant,
    delivery_mode: z.enum(['separate', 'caption']),
    caption_file_id: uuid.nullable(),
    status,
    recipients: z.array(result),
  })
  .strict()
const summaryRecipient = z
  .object({
    binding_id: uuid,
    internal_chat_id: id,
    internal_name: z.string(),
    telegram_title: z.string().nullable(),
    telegram_chat_id: tgId,
  })
  .strict()
const summary = z
  .object({
    operation_id: uuid,
    created_at: instant,
    status,
    recipient_count: z.number().int().nonnegative().safe(),
    bot_id: tgId,
    bot_name: z.string(),
    recipients: z.array(summaryRecipient),
  })
  .strict()
const page = z.object({ items: z.array(summary), next_cursor: z.string().nullable() }).strict()
const operationResponse = z.object({ operation }).strict()
const sendResponse = z.object({ operation_id: uuid, status: z.literal('pending') }).strict()

type Camel<S extends string> = S extends `${infer A}_${infer B}` ? `${A}${Capitalize<Camel<B>>}` : S
type Camelized<T> = T extends readonly (infer U)[]
  ? Camelized<U>[]
  : T extends object
    ? { [K in keyof T as K extends string ? Camel<K> : K]: Camelized<T[K]> }
    : T
export type Operation = Camelized<z.infer<typeof operation>>
export type OperationPage = Camelized<z.infer<typeof page>>
export type ResolveBody = {
  action: z.infer<typeof action>
  part_id: string | null
  binding_id: string | null
  resolution: z.infer<typeof resolution> | null
  attempt_id: string | null
  observation_ids: string[]
  reason: string
  expected_revision: string
}
export type OperationFilters = {
  status?: z.infer<typeof status>
  binding_id?: string
  internal_chat_id?: number
  bot_id?: string
  from?: string
  to?: string
  cursor?: string
}
export async function sendMessage(body: { preview_id: string; expected_revision: string }, key: string) {
  return decodeApiResponse(
    await apiClient.post(`${base}/messages/send`, body, { skipAuthRefresh: true, headers: { 'Idempotency-Key': key } }),
    (data) => camelize(sendResponse.parse(data)) as { operationId: string; status: 'pending' },
  )
}
export async function getOperations(filters: OperationFilters, signal?: AbortSignal): Promise<OperationPage> {
  return decodeApiResponse(
    await apiClient.get(`${base}/operations`, { params: filters, signal }),
    (data) => camelize(page.parse(data)) as OperationPage,
  )
}
export async function getOperation(id: string, signal?: AbortSignal): Promise<Operation> {
  return decodeApiResponse(
    await apiClient.get(`${base}/operations/${id}`, { signal }),
    (data) => camelize(operationResponse.parse(data).operation) as Operation,
  )
}
export async function getOperationByKey(key: string, signal?: AbortSignal): Promise<Operation> {
  return decodeApiResponse(
    await apiClient.get(`${base}/operations/by-key/${key}`, { signal }),
    (data) => camelize(operationResponse.parse(data).operation) as Operation,
  )
}
export async function resolveOperation(id: string, body: ResolveBody, key: string): Promise<Operation> {
  return decodeApiResponse(
    await apiClient.post(`${base}/operations/${id}/resolve`, body, {
      skipAuthRefresh: true,
      headers: { 'Idempotency-Key': key },
    }),
    (data) => camelize(operationResponse.parse(data).operation) as Operation,
  )
}
