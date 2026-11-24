import { apiClient } from '@/core/api/apiClient'
import { getOperation, getOperationByKey, getOperations, resolveOperation, sendMessage } from './telegramDeliveryApi'
const id = '12345678-1234-4234-8234-123456789abc'
const time = '2026-01-01T00:00:00Z'
const attempt = {
  attempt_id: id,
  state: 'unknown',
  cancelled: false,
  late_conflict: true,
  conflict_observation_ids: [id],
  telegram_message_id: null,
  telegram_message_id_zero: true,
  started_at: time,
  completed_at: time,
  reason_code: null,
  retry_after_seconds: null,
  next_attempt_at: null,
}
const part = {
  part_id: id,
  order: 1,
  kind: 'text',
  text: 'hello',
  file: null,
  status: 'unknown',
  cancelled: false,
  pause_reason: 'ambiguous_delivery',
  attempts: [attempt],
  decisions: [],
  late_observations: [
    { observation_id: id, attempt_id: id, at: time, result: 'accepted', telegram_message_id: '123', reason_code: null },
  ],
  late_conflict: true,
  duplicate_risk: 'unresolved',
}
const recipient = {
  binding_id: id,
  internal_chat_id: 1,
  internal_name: 'Name',
  telegram_title: 'Group',
  telegram_chat_id: '-100',
  bot_id: '9007199254740993',
  state: 'unknown',
  pause_reason: null,
  parts: [part],
}
const operation = {
  operation_id: id,
  preview_id: id,
  bot_id: '9007199254740993',
  bot_name: 'Bot',
  revision: 'r',
  created_at: time,
  updated_at: time,
  delivery_mode: 'separate',
  caption_file_id: null,
  status: 'unknown',
  recipients: [recipient],
}
const resolution = {
  action: 'resolve_late_conflict' as const,
  part_id: id,
  binding_id: null,
  resolution: 'confirm_sent' as const,
  attempt_id: id,
  observation_ids: [id],
  reason: 'checked',
  expected_revision: 'r',
}
afterEach(() => vi.restoreAllMocks())
test('mutations use idempotency and do not refresh authorization', async () => {
  const post = vi
    .spyOn(apiClient, 'post')
    .mockResolvedValueOnce({ data: { operation_id: id, status: 'pending' } })
    .mockResolvedValueOnce({ data: { operation } })
  expect((await sendMessage({ preview_id: id, expected_revision: 'r' }, id)).operationId).toBe(id)
  const result = await resolveOperation(id, resolution, id)
  expect(result.recipients[0].parts[0].lateObservations[0].telegramMessageId).toBe('123')
  for (const call of post.mock.calls)
    expect(call[2]).toMatchObject({ skipAuthRefresh: true, headers: { 'Idempotency-Key': id } })
})
test('list and details preserve large Telegram IDs and support filters and cancellation', async () => {
  const summary = {
    operation_id: id,
    created_at: time,
    status: 'unknown',
    recipient_count: 1,
    bot_id: operation.bot_id,
    bot_name: 'Bot',
    recipients: [
      { binding_id: id, internal_chat_id: 1, internal_name: 'Name', telegram_title: null, telegram_chat_id: '-100' },
    ],
  }
  const get = vi
    .spyOn(apiClient, 'get')
    .mockResolvedValueOnce({ data: { items: [summary], next_cursor: 'next' } })
    .mockResolvedValue({ data: { operation } })
  const signal = new AbortController().signal
  expect((await getOperations({ status: 'unknown', cursor: 'cursor' }, signal)).items[0].botId).toBe('9007199254740993')
  expect((await getOperation(id, signal)).recipients[0].parts[0].attempts[0].telegramMessageIdZero).toBe(true)
  await getOperationByKey(id, signal)
  expect(get.mock.calls[2][0]).toContain('/operations/by-key/')
})
test.each([
  { ...operation, extra: true },
  { ...operation, status: 'sent' },
  { ...operation, recipients: [{ ...recipient, parts: [{ ...part, kind: 'file' }] }] },
  { ...operation, bot_id: 100 },
  { ...operation, recipients: [{ ...recipient, parts: [{ ...part, kind: 'file_caption', text: '', file: null }] }] },
])('rejects malformed operation DTO', async (invalid) => {
  vi.spyOn(apiClient, 'get').mockResolvedValue({ data: { operation: invalid } })
  await expect(getOperation(id)).rejects.toMatchObject({ code: 'api_response_contract_invalid' })
})
test('validates file and caption parts without splitting file and caption facts', async () => {
  const file = { file_id: id, name: 'doc', mime_type: null, size_bytes: 1, sha256: 'a'.repeat(64), state: 'available' }
  const withFile = {
    ...operation,
    recipients: [
      {
        ...recipient,
        parts: [
          { ...part, kind: 'file', text: null, file },
          { ...part, part_id: '22345678-1234-4234-8234-123456789abc', kind: 'file_caption', text: 'caption', file },
        ],
      },
    ],
  }
  vi.spyOn(apiClient, 'get').mockResolvedValue({ data: { operation: withFile } })
  expect((await getOperation(id)).recipients[0].parts.map((item) => item.kind)).toEqual(['file', 'file_caption'])
})
