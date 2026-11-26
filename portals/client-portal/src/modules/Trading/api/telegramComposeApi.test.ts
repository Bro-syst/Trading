import { apiClient } from '@/core/api/apiClient'
import {
  createPreview,
  getMessageFile,
  getMessageFileByKey,
  copyMessageFile,
  uploadMessageFile,
} from './telegramComposeApi'
const uuid = '12345678-1234-4234-8234-123456789abc'
const file = {
  file_id: uuid,
  name: 'file.txt',
  mime_type: 'text/plain',
  size_bytes: 1,
  sha256: 'a'.repeat(64),
  state: 'available',
}
const body = {
  binding_ids: [uuid],
  text: 'text',
  file_ids: [],
  delivery_mode: 'separate' as const,
  caption_file_id: null,
}
const response = {
  preview_id: uuid,
  revision: 'r',
  bot_revision: 'b',
  delivery_mode: 'separate',
  caption_file_id: null,
  recipients: [
    {
      binding_id: uuid,
      internal_chat_id: 1,
      internal_name: 'Name',
      telegram_title: null,
      bot_id: '9007199254740993',
      telegram_chat_id: '-100',
      binding_revision: 'br',
      parts: [{ part_id: uuid, order: 1, kind: 'text', text: 'text', file: null }],
    },
  ],
  excluded: [],
  coverage: 'partial',
}
afterEach(() => vi.restoreAllMocks())
test('strictly decodes preview and does not request a send', async () => {
  const post = vi.spyOn(apiClient, 'post').mockResolvedValue({ data: response })
  const result = await createPreview(body)
  expect(result.recipients[0].botId).toBe('9007199254740993')
  expect(result.recipients[0].parts[0].text).toBe('text')
  expect(post).toHaveBeenCalledWith('/api/client/v1/trading/telegram/messages/preview', body, { skipAuthRefresh: true })
})
test.each([
  { ...response, extra: true },
  { ...response, coverage: 'complete' },
  { ...response, excluded: [{ binding_id: uuid, reason_code: 'unexpected' }] },
  { ...response, recipients: [{ ...response.recipients[0], parts: [{ ...response.recipients[0].parts[0], file }] }] },
])('rejects malformed preview', async (data) => {
  vi.spyOn(apiClient, 'post').mockResolvedValue({ data })
  await expect(createPreview(body)).rejects.toMatchObject({ code: 'api_response_contract_invalid' })
})
test('file endpoints use idempotency and preserve safe DTO', async () => {
  const post = vi.spyOn(apiClient, 'post').mockResolvedValue({ data: { file } })
  const get = vi.spyOn(apiClient, 'get').mockResolvedValue({ data: { file } })
  expect(
    (await uploadMessageFile({ name: 'file.txt', mime_type: 'text/plain', content_base64: 'YQ==' }, uuid)).fileId,
  ).toBe(uuid)
  await copyMessageFile({ document_id: 1, term_id: 2, offer_date: '2026-01-01', document_scope: 'company' }, uuid)
  expect(post.mock.calls[0][2]).toMatchObject({ skipAuthRefresh: true, headers: { 'Idempotency-Key': uuid } })
  await getMessageFile(uuid)
  await getMessageFileByKey(uuid)
  expect(get.mock.calls[1][0]).toContain('/message-files/by-key/')
})
test('rejects unknown file state and extra fields', async () => {
  vi.spyOn(apiClient, 'get').mockResolvedValue({ data: { file: { ...file, state: 'deleted' } } })
  await expect(getMessageFile(uuid)).rejects.toMatchObject({ code: 'api_response_contract_invalid' })
})
test('validates exact caption target, file order and server exclusions', async () => {
  const second = '22345678-1234-4234-8234-123456789abc'
  const firstFile = { ...file, file_id: uuid }
  const secondFile = { ...file, file_id: second }
  const captionBody = {
    binding_ids: [uuid],
    text: 'caption',
    file_ids: [uuid, second],
    delivery_mode: 'caption' as const,
    caption_file_id: second,
  }
  const valid = {
    ...response,
    delivery_mode: 'caption',
    caption_file_id: second,
    recipients: [
      {
        ...response.recipients[0],
        parts: [
          { part_id: uuid, order: 1, kind: 'file', text: null, file: firstFile },
          { part_id: second, order: 2, kind: 'file_caption', text: 'caption', file: secondFile },
        ],
      },
    ],
  }
  const post = vi
    .spyOn(apiClient, 'post')
    .mockResolvedValueOnce({ data: valid })
    .mockResolvedValueOnce({
      data: {
        ...valid,
        recipients: [
          {
            ...valid.recipients[0],
            parts: [{ ...valid.recipients[0].parts[0], file: secondFile }, valid.recipients[0].parts[1]],
          },
        ],
      },
    })
    .mockResolvedValueOnce({
      data: { ...response, recipients: [], excluded: [{ binding_id: uuid, reason_code: 'not_recipient' }] },
    })
  expect((await createPreview(captionBody)).recipients[0].parts[1].kind).toBe('file_caption')
  await expect(createPreview(captionBody)).rejects.toMatchObject({ code: 'api_response_contract_invalid' })
  expect((await createPreview(body)).excluded[0].reasonCode).toBe('not_recipient')
  expect(post).toHaveBeenCalledTimes(3)
})
test('rejects preview when returned text or recipient set differs', async () => {
  const post = vi
    .spyOn(apiClient, 'post')
    .mockResolvedValueOnce({
      data: {
        ...response,
        recipients: [{ ...response.recipients[0], parts: [{ ...response.recipients[0].parts[0], text: 'changed' }] }],
      },
    })
    .mockResolvedValueOnce({ data: { ...response, recipients: [], excluded: [] } })
  await expect(createPreview(body)).rejects.toMatchObject({ code: 'api_response_contract_invalid' })
  await expect(createPreview(body)).rejects.toMatchObject({ code: 'api_response_contract_invalid' })
  expect(post).toHaveBeenCalledTimes(2)
})
