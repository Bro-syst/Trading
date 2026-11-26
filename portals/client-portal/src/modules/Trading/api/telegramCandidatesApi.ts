import { z } from 'zod'
import { apiClient } from '@/core/api/apiClient'
import { decodeApiResponse } from '@/core/api/errors'
import { camelize, instant, tgId } from './telegramApi'

const uuid = z.string().uuid()
const chatId = z.number().int().positive().safe()
const currentLink = z
  .object({ internal_chat_id: chatId, linked_at: instant, unlinked_at: z.null(), current: z.literal(true) })
  .strict()
const historicalLink = z
  .object({
    internal_chat_id: chatId,
    linked_at: instant,
    unlinked_at: instant,
    reason: z.string(),
    current: z.literal(false),
  })
  .strict()
const provenance = z
  .object({
    identity: z.enum(['confirmed', 'unknown', 'mismatch']),
    archive_namespace: uuid.nullable(),
    observer_bot_id: tgId.nullable(),
    run_id: uuid.nullable(),
    observation_id: uuid.nullable(),
    confirmed_at: instant.nullable(),
  })
  .strict()
export const binding = z
  .object({
    binding_id: uuid,
    current_link: currentLink.nullable(),
    historical_links: z.array(historicalLink),
    lifecycle: z.enum(['active', 'historical']),
    bot_id: tgId.nullable(),
    telegram_chat_id: tgId,
    internal_chat_id: chatId.nullable(),
    telegram_title: z.string().nullable(),
    internal_name: z.string().nullable(),
    chat_type: z.enum(['group', 'supergroup', 'private', 'other', 'unknown']),
    recipient: z.boolean(),
    source: z.boolean(),
    revision: z.string().min(1),
    provenance: provenance.nullable(),
    state: z.enum(['unbound', 'bound', 'unavailable', 'conflict']),
    send_capability: z.enum(['allowed', 'denied', 'unknown']),
    last_seen_at: instant.nullable(),
  })
  .strict()
export const page = z.object({ items: z.array(binding), next_cursor: z.string().nullable() }).strict()
export type Candidate = {
  bindingId: string
  botId: string | null
  revision: string
  lifecycle: string
  internalChatId: number | null
  internalName: string | null
  source: boolean
  recipient: boolean
  currentLink: { internalChatId: number; linkedAt: string; unlinkedAt: null; current: true } | null
  historicalLinks: { internalChatId: number; linkedAt: string; unlinkedAt: string; reason: string; current: false }[]
  telegramChatId: string
  telegramTitle: string | null
  chatType: string
  lastSeenAt: string | null
  state: string
  sendCapability: string
  provenance: {
    identity: string
    archiveNamespace: string | null
    observerBotId: string | null
    runId: string | null
    observationId: string | null
    confirmedAt: string | null
  } | null
}
export async function getTelegramCandidates(
  cursor: string | null,
  signal?: AbortSignal,
): Promise<{ items: Candidate[]; nextCursor: string | null }> {
  const response = await apiClient.get('/api/client/v1/trading/telegram/chats', {
    params: cursor === null ? {} : { cursor },
    signal,
  })
  return decodeApiResponse(
    response,
    (data) => camelize(page.parse(data)) as { items: Candidate[]; nextCursor: string | null },
  )
}
