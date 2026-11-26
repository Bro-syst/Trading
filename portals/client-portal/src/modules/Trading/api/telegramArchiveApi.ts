import { z } from 'zod'
import { apiClient } from '@/core/api/apiClient'
import { decodeApiResponse } from '@/core/api/errors'
import { camelize, instant, tgId } from './telegramApi'
import { page, type Candidate } from './telegramCandidatesApi'
const prefix = '/api/client/v1/trading/telegram'
const uuid = z.string().uuid()
const sha = z.string().regex(/^[0-9a-f]{64}$/)
const archive = z
  .object({
    archive_namespace: uuid,
    bot_id: tgId.nullable(),
    label: z.string(),
    role: z.enum(['active', 'historical']),
    access: z.enum(['available', 'unavailable']),
    history_complete: z.literal(false),
  })
  .strict()
const archiveList = z.object({ items: z.array(archive) }).strict()
const file = z
  .object({
    file_id: uuid.nullable(),
    file_version_ref: uuid.nullable(),
    name: z.string().nullable(),
    mime_type: z.string().nullable(),
    size_bytes: z.number().int().nonnegative().safe().nullable(),
    sha256: sha.nullable(),
    state: z.enum(['pending', 'saved', 'error', 'unavailable', 'unsupported', 'corrupt']),
  })
  .strict()
  .superRefine((value, ctx) => {
    if (
      value.state === 'saved' &&
      (!value.file_id || !value.file_version_ref || !value.sha256 || value.size_bytes === 0)
    )
      ctx.addIssue({ code: z.ZodIssueCode.custom })
    if (value.state === 'unsupported' && (value.file_id !== null || value.file_version_ref !== null))
      ctx.addIssue({ code: z.ZodIssueCode.custom })
  })
const message = z
  .object({
    observation_id: uuid,
    message_ref: uuid,
    archive_namespace: uuid,
    telegram_chat_id: tgId,
    message_id: tgId,
    update_id: tgId,
    event_kind: z.enum(['message', 'edited_message', 'channel_post', 'edited_channel_post']),
    revision: z.string().min(1),
    original_at: instant.nullable(),
    edit_at: instant.nullable(),
    received_at: instant,
    current_version: z.boolean(),
    current_version_confidence: z.enum(['confirmed_order', 'preliminary']),
    conflict: z.enum(['none_observed', 'detected', 'unknown']),
    provenance: z
      .object({
        identity: z.enum(['confirmed', 'unknown', 'mismatch']),
        observer_bot_id: tgId.nullable(),
        run_id: uuid.nullable(),
      })
      .strict(),
    author: z.string().nullable(),
    text: z.string().nullable(),
    reply_message_id: tgId.nullable(),
    media_group_id: z.string().nullable(),
    files: z.array(file),
    completeness: z.enum(['partial', 'unknown']),
  })
  .strict()
const messagePage = z
  .object({ items: z.array(message), next_cursor: z.string().nullable(), coverage: z.enum(['partial', 'unknown']) })
  .strict()
const conflicts = z
  .object({
    original_sha256: sha,
    original_update_json: z.string(),
    alternatives: z.array(z.object({ sha256: sha, received_at: instant, update_json: z.string() }).strict()),
    next_cursor: z.string().nullable(),
  })
  .strict()
export type Archive = {
  archiveNamespace: string
  botId: string | null
  label: string
  role: 'active' | 'historical'
  access: 'available' | 'unavailable'
  historyComplete: false
}
export type ArchiveFile = {
  fileId: string | null
  fileVersionRef: string | null
  name: string | null
  mimeType: string | null
  sizeBytes: number | null
  sha256: string | null
  state: 'pending' | 'saved' | 'error' | 'unavailable' | 'unsupported' | 'corrupt'
}
export type ArchiveMessage = {
  observationId: string
  messageRef: string
  archiveNamespace: string
  telegramChatId: string
  messageId: string
  updateId: string
  eventKind: string
  revision: string
  originalAt: string | null
  editAt: string | null
  receivedAt: string
  currentVersion: boolean
  currentVersionConfidence: string
  conflict: string
  provenance: { identity: string; observerBotId: string | null; runId: string | null }
  author: string | null
  text: string | null
  replyMessageId: string | null
  mediaGroupId: string | null
  files: ArchiveFile[]
  completeness: string
}
export type ConflictPage = {
  originalSha256: string
  originalUpdateJson: string
  alternatives: { sha256: string; receivedAt: string; updateJson: string }[]
  nextCursor: string | null
}
export async function getArchives(signal?: AbortSignal): Promise<Archive[]> {
  const response = await apiClient.get(`${prefix}/archives`, { signal })
  return decodeApiResponse(response, (data) => camelize(archiveList.parse(data).items) as Archive[])
}
export async function getArchiveBindings(
  namespace: string,
  cursor: string | null,
  signal?: AbortSignal,
  internalChatId?: number,
): Promise<{ items: Candidate[]; nextCursor: string | null }> {
  const response = await apiClient.get(`${prefix}/chats`, {
    params: {
      scope: 'all',
      archive_namespace: namespace,
      ...(internalChatId === undefined ? {} : { internal_chat_id: internalChatId }),
      ...(cursor === null ? {} : { cursor }),
    },
    signal,
  })
  return decodeApiResponse(
    response,
    (data) => camelize(page.parse(data)) as { items: Candidate[]; nextCursor: string | null },
  )
}
export async function getArchiveMessages(
  bindingId: string,
  namespace: string,
  chatId: string,
  cursor: string | null,
  dateFrom: string,
  dateTo: string,
  signal?: AbortSignal,
): Promise<{ items: ArchiveMessage[]; nextCursor: string | null; coverage: 'partial' | 'unknown' }> {
  const response = await apiClient.get(`${prefix}/chats/${bindingId}/messages`, {
    params: {
      archive_namespace: namespace,
      ...(cursor === null ? {} : { cursor }),
      ...(dateFrom ? { date_from: dateFrom } : {}),
      ...(dateTo ? { date_to: dateTo } : {}),
    },
    signal,
  })
  return decodeApiResponse(response, (data) => {
    const parsed = messagePage.parse(data)
    if (parsed.items.some((item) => item.archive_namespace !== namespace || item.telegram_chat_id !== chatId))
      throw new Error('Unexpected archive')
    return camelize(parsed) as { items: ArchiveMessage[]; nextCursor: string | null; coverage: 'partial' | 'unknown' }
  })
}
export async function getArchiveConflicts(
  observationId: string,
  namespace: string,
  cursor: string | null,
  signal?: AbortSignal,
): Promise<ConflictPage> {
  const response = await apiClient.get(`${prefix}/archive-conflicts/${observationId}`, {
    params: { archive_namespace: namespace, ...(cursor === null ? {} : { cursor }) },
    signal,
  })
  return decodeApiResponse(response, (data) => camelize(conflicts.parse(data)) as ConflictPage)
}
export async function downloadArchiveFile(
  observationId: string,
  fileId: string,
  namespace: string,
  version: string,
  signal: AbortSignal,
): Promise<Blob> {
  const response = await apiClient.get(`${prefix}/messages/${observationId}/files/${fileId}`, {
    params: { archive_namespace: namespace, file_version_ref: version },
    responseType: 'blob',
    signal,
  })
  return decodeApiResponse(response, (data) => {
    if (!(data instanceof Blob) || data.size === 0) throw new Error('Invalid file')
    return data
  })
}
