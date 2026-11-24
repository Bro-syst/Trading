import { z } from 'zod'
import { apiClient } from '@/core/api/apiClient'
import { decodeApiResponse } from '@/core/api/errors'
import { camelize, instant, tgId } from './telegramApi'

const base = '/api/client/v1/trading/telegram/migration-reviews'
const canonicalChatId = tgId.refine((value) => /^-?[1-9][0-9]*$/.test(value))
const uuid = z.string().uuid()
const review = z
  .object({
    chat_ids: z.array(canonicalChatId),
    attempts: z.array(
      z
        .object({
          operation_id: uuid,
          part_id: uuid,
          attempt_id: uuid,
          state: z.enum(['pending', 'in_flight', 'accepted', 'rejected', 'unknown']),
          cancelled: z.boolean(),
          late_conflict: z.boolean(),
          duplicate_risk: z.enum(['none', 'unresolved', 'acknowledged']),
        })
        .strict(),
    ),
    decisions: z.array(
      z
        .object({ id: z.string().regex(/^[1-9][0-9]*$/), actor_id: z.string(), reason: z.string(), at: instant })
        .strict(),
    ),
    revision: z.string().regex(/^[0-9a-f]{64}$/),
    conflict: z.boolean(),
  })
  .strict()
  .superRefine((value, ctx) => {
    if (
      new Set(value.chat_ids).size !== value.chat_ids.length ||
      new Set(value.attempts.map((item) => item.attempt_id)).size !== value.attempts.length
    )
      ctx.addIssue({ code: z.ZodIssueCode.custom })
  })
export type MigrationReview = {
  chatIds: string[]
  attempts: {
    operationId: string
    partId: string
    attemptId: string
    state: 'pending' | 'in_flight' | 'accepted' | 'rejected' | 'unknown'
    cancelled: boolean
    lateConflict: boolean
    duplicateRisk: 'none' | 'unresolved' | 'acknowledged'
  }[]
  decisions: { id: string; actorId: string; reason: string; at: string }[]
  revision: string
  conflict: boolean
}
function decode(response: { data: unknown }): MigrationReview {
  return decodeApiResponse(response, (data) => camelize(review.parse(data)) as MigrationReview)
}
export async function getMigrationReview(chatId: string, signal?: AbortSignal): Promise<MigrationReview> {
  return decode(await apiClient.get(`${base}/${encodeURIComponent(canonicalChatId.parse(chatId))}`, { signal }))
}
export async function confirmMigrationReview(
  chatId: string,
  body: { expected_revision: string; reason: string },
  key: string,
): Promise<MigrationReview> {
  return decode(
    await apiClient.post(`${base}/${encodeURIComponent(canonicalChatId.parse(chatId))}/confirm`, body, {
      skipAuthRefresh: true,
      headers: { 'Idempotency-Key': key },
    }),
  )
}
