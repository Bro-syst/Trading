import { z } from 'zod'
import { apiClient } from '@/core/api/apiClient'
import { decodeApiResponse } from '@/core/api/errors'
import { camelize, tgId } from './telegramApi'
const base = '/api/client/v1/trading/telegram'
const uuid = z.string().uuid()
const id = z.number().int().positive().safe()
const revision = z.string().min(1)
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
const fileResponse = z.object({ file }).strict()
const part = z
  .object({
    part_id: uuid,
    order: z.number().int().safe(),
    kind: z.enum(['text', 'file', 'file_caption']),
    text: z.string().nullable(),
    file: file.nullable(),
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
const recipient = z
  .object({
    binding_id: uuid,
    internal_chat_id: id,
    internal_name: z.string(),
    telegram_title: z.string().nullable(),
    bot_id: tgId,
    telegram_chat_id: tgId,
    binding_revision: revision,
    parts: z.array(part),
  })
  .strict()
const preview = z
  .object({
    preview_id: uuid,
    revision,
    bot_revision: revision,
    delivery_mode: z.enum(['separate', 'caption']),
    caption_file_id: uuid.nullable(),
    recipients: z.array(recipient),
    excluded: z.array(
      z
        .object({
          binding_id: uuid,
          reason_code: z.enum([
            'not_bound',
            'not_recipient',
            'unsupported_chat',
            'bot_mismatch',
            'capability_denied',
            'binding_conflict',
          ]),
        })
        .strict(),
    ),
    coverage: z.enum(['partial', 'unknown']),
  })
  .strict()
export type NotificationFile = {
  fileId: string
  name: string
  mimeType: string | null
  sizeBytes: number
  sha256: string
  state: 'available' | 'unavailable' | 'corrupt'
}
export type Preview = {
  previewId: string
  revision: string
  botRevision: string
  deliveryMode: 'separate' | 'caption'
  captionFileId: string | null
  recipients: {
    bindingId: string
    internalChatId: number
    internalName: string
    telegramTitle: string | null
    botId: string
    telegramChatId: string
    bindingRevision: string
    parts: {
      partId: string
      order: number
      kind: 'text' | 'file' | 'file_caption'
      text: string | null
      file: NotificationFile | null
    }[]
  }[]
  excluded: { bindingId: string; reasonCode: string }[]
  coverage: 'partial' | 'unknown'
}
export type RegisteredFile = {
  document_id: number
  term_id: number
  offer_date: string
  document_scope: 'offer' | 'company'
}
function decodeFile(response: { data: unknown }): NotificationFile {
  return decodeApiResponse(response, (data) => camelize(fileResponse.parse(data).file) as NotificationFile)
}
export async function uploadMessageFile(
  body: { name: string; mime_type: string | null; content_base64: string },
  key: string,
) {
  return decodeFile(
    await apiClient.post(`${base}/message-files`, body, { skipAuthRefresh: true, headers: { 'Idempotency-Key': key } }),
  )
}
export async function copyMessageFile(body: RegisteredFile, key: string) {
  return decodeFile(
    await apiClient.post(`${base}/message-files/from-registered`, body, {
      skipAuthRefresh: true,
      headers: { 'Idempotency-Key': key },
    }),
  )
}
export async function getMessageFile(fileId: string, signal?: AbortSignal) {
  return decodeFile(await apiClient.get(`${base}/message-files/${fileId}`, { signal }))
}
export async function getMessageFileByKey(key: string, signal?: AbortSignal) {
  return decodeFile(await apiClient.get(`${base}/message-files/by-key/${key}`, { signal }))
}
export type PreviewInput = {
  binding_ids: string[]
  text: string
  file_ids: string[]
  delivery_mode: 'separate' | 'caption'
  caption_file_id: string | null
}
export async function createPreview(body: PreviewInput): Promise<Preview> {
  const response = await apiClient.post(`${base}/messages/preview`, body, { skipAuthRefresh: true })
  return decodeApiResponse(response, (data) => {
    const parsed = preview.parse(data)
    const ids = [...parsed.recipients.map((item) => item.binding_id), ...parsed.excluded.map((item) => item.binding_id)]
    if (
      parsed.delivery_mode !== body.delivery_mode ||
      parsed.caption_file_id !== body.caption_file_id ||
      ids.length !== body.binding_ids.length ||
      new Set(ids).size !== ids.length ||
      ids.some((id) => !body.binding_ids.includes(id))
    )
      throw new Error('Unexpected preview')
    const partIds = new Set<string>()
    for (const recipient of parsed.recipients) {
      let previous = -Infinity
      for (const item of recipient.parts) {
        if (
          partIds.has(item.part_id) ||
          item.order <= previous ||
          (item.file && item.file.state !== 'available') ||
          (item.text && /[\uD800-\uDBFF](?![\uDC00-\uDFFF])|(?<![\uD800-\uDBFF])[\uDC00-\uDFFF]/u.test(item.text))
        )
          throw new Error('Unexpected part')
        partIds.add(item.part_id)
        previous = item.order
      }
      const files = recipient.parts.filter((item) => item.file !== null)
      if (
        files.length !== body.file_ids.length ||
        files.some((item, index) => item.file?.file_id !== body.file_ids[index])
      )
        throw new Error('Unexpected files')
      if (body.delivery_mode === 'separate') {
        const textParts = recipient.parts.filter((item) => item.kind === 'text')
        if (
          recipient.parts.some((item, index) =>
            index < textParts.length ? item.kind !== 'text' : item.kind !== 'file',
          ) ||
          textParts.some((item) => (item.text?.length ?? 0) > 4096) ||
          textParts.map((item) => item.text).join('') !== body.text
        )
          throw new Error('Unexpected text')
      } else if (
        recipient.parts.some(
          (item) =>
            item.kind === 'text' ||
            (item.file?.file_id === body.caption_file_id
              ? item.kind !== 'file_caption' || item.text !== body.text
              : item.kind !== 'file'),
        )
      )
        throw new Error('Unexpected caption')
    }
    return camelize(parsed) as Preview
  })
}
