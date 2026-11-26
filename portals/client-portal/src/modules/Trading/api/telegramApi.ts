import { z } from 'zod'
import { apiClient } from '@/core/api/apiClient'
import { decodeApiResponse } from '@/core/api/errors'

const prefix = '/api/client/v1/trading/telegram'
const revision = z.string().min(1)
export const tgId = z
  .string()
  .regex(/^-?\d+$/)
  .refine((value) => {
    try {
      const id = BigInt(value)
      return id >= -(2n ** 63n) && id < 2n ** 63n
    } catch {
      return false
    }
  })
export const instant = z.string().datetime({ offset: true })
const bot = z
  .object({ bot_id: tgId, username: z.string().nullable(), display_name: z.string(), revision, enabled: z.boolean() })
  .strict()
const collector = z
  .object({
    archive_namespace: z.string().uuid().nullable(),
    archive_access: z.enum(['available', 'unavailable', 'unconfigured']),
    identity: z.enum(['confirmed', 'unknown', 'mismatch']),
    observer_bot_id: tgId.nullable(),
    identity_evidence: z.string().nullable(),
    evidence_at: instant.nullable(),
    webhook: z.enum(['configured', 'different', 'unknown']),
    receiving: z.enum(['observed', 'unknown']),
    last_observed_at: instant.nullable(),
    history_complete: z.literal(false),
    limitations: z.array(z.string()),
  })
  .strict()
  .superRefine((value, ctx) => {
    if (value.receiving === 'observed' && value.last_observed_at === null) ctx.addIssue({ code: z.ZodIssueCode.custom })
  })
const restriction = z
  .object({
    reason: z.enum(['restore_review', 'owner_unconfirmed', 'history_incomplete', 'webhook_unconfirmed', 'other_guard']),
    scope: z.enum(['instance', 'affected', 'unknown']),
  })
  .strict()
const direction = z
  .object({
    state: z.enum(['clear', 'restricted', 'unknown']),
    restrictions: z.array(restriction),
    checked_at: instant.nullable(),
  })
  .strict()
  .superRefine((value, ctx) => {
    const keys = value.restrictions.map((r) => `${r.scope}:${r.reason}`)
    if (
      keys.some((key, i) => i > 0 && keys[i - 1] >= key) ||
      (value.state === 'unknown' ? value.checked_at !== null : value.checked_at === null) ||
      (value.state === 'clear' && keys.length > 0) ||
      (value.state === 'restricted' && keys.length === 0)
    )
      ctx.addIssue({ code: z.ZodIssueCode.custom })
  })
const statusSchema = z
  .object({
    bot: bot.nullable(),
    bot_settings_revision: revision,
    collector,
    quarantine: z.object({ receiving: direction, delivery: direction }).strict(),
    local_token_reveal_allowed: z.boolean(),
    upload_limits: z
      .object({
        max_files: z.number().int().nonnegative(),
        max_file_bytes: z.number().int().nonnegative(),
        max_total_bytes: z.number().int().nonnegative(),
      })
      .strict(),
  })
  .strict()
const botResponse = z.object({ bot: bot.nullable(), bot_settings_revision: revision, collector }).strict()
const revealResponse = z.object({ token: z.string().min(1) }).strict()

// Only validated non-secret status is transformed and may enter the query cache.
export function camelize(value: unknown): unknown {
  if (Array.isArray(value)) return value.map(camelize)
  if (value !== null && typeof value === 'object')
    return Object.fromEntries(
      Object.entries(value).map(([key, item]) => [
        key.replace(/_([a-z])/g, (_, letter: string) => letter.toUpperCase()),
        camelize(item),
      ]),
    )
  return value
}
type Status = {
  bot: { botId: string; username: string | null; displayName: string; revision: string; enabled: boolean } | null
  botSettingsRevision: string
  collector: {
    archiveNamespace: string | null
    archiveAccess: string
    identity: string
    observerBotId: string | null
    identityEvidence: string | null
    evidenceAt: string | null
    webhook: string
    receiving: string
    lastObservedAt: string | null
    historyComplete: false
    limitations: string[]
  }
  quarantine: {
    receiving: { state: string; restrictions: { reason: string; scope: string }[]; checkedAt: string | null }
    delivery: { state: string; restrictions: { reason: string; scope: string }[]; checkedAt: string | null }
  }
  localTokenRevealAllowed: boolean
  uploadLimits: { maxFiles: number; maxFileBytes: number; maxTotalBytes: number }
}
export async function getTelegramStatus(signal?: AbortSignal): Promise<Status> {
  const response = await apiClient.get(`${prefix}/status`, { signal })
  return decodeApiResponse(response, (data) => camelize(statusSchema.parse(data)) as Status)
}
export async function saveTelegramBot(
  body:
    | { action: 'connect'; token: string; expected_revision: string }
    | { action: 'disconnect'; expected_revision: string },
  key: string = crypto.randomUUID(),
) {
  const response = await apiClient.post(`${prefix}/bot`, body, {
    skipAuthRefresh: true,
    headers: { 'Idempotency-Key': key },
  })
  return decodeApiResponse(
    response,
    (data) =>
      camelize(botResponse.parse(data)) as {
        bot: Status['bot']
        botSettingsRevision: string
        collector: Status['collector']
      },
  )
}
export async function revealTelegramToken(expectedRevision: string) {
  const response = await apiClient.post(
    `${prefix}/bot/reveal`,
    { expected_revision: expectedRevision },
    { skipAuthRefresh: true, headers: { 'Idempotency-Key': crypto.randomUUID() } },
  )
  return decodeApiResponse(response, (data) => revealResponse.parse(data).token)
}
