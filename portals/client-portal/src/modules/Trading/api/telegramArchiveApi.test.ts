import { apiClient } from '@/core/api/apiClient'
import {
  getArchives,
  getArchiveBindings,
  getArchiveMessages,
  getArchiveConflicts,
  downloadArchiveFile,
} from './telegramArchiveApi'
const id = '12345678-1234-4234-8234-123456789abc'
const hash = 'a'.repeat(64)
const file = {
  file_id: id,
  file_version_ref: id,
  name: 'a.txt',
  mime_type: 'text/plain',
  size_bytes: 1,
  sha256: hash,
  state: 'saved',
}
const msg = {
  observation_id: id,
  message_ref: id,
  archive_namespace: id,
  telegram_chat_id: '-100',
  message_id: '9007199254740993',
  update_id: '9007199254740994',
  event_kind: 'message',
  revision: 'r',
  original_at: null,
  edit_at: null,
  received_at: '2026-01-01T00:00:00Z',
  current_version: true,
  current_version_confidence: 'preliminary',
  conflict: 'none_observed',
  provenance: { identity: 'unknown', observer_bot_id: null, run_id: null },
  author: null,
  text: null,
  reply_message_id: null,
  media_group_id: null,
  files: [file],
  completeness: 'partial',
}
const binding = {
  binding_id: id,
  current_link: null,
  historical_links: [],
  lifecycle: 'active',
  bot_id: null,
  telegram_chat_id: '-100',
  internal_chat_id: null,
  telegram_title: null,
  internal_name: null,
  chat_type: 'unknown',
  recipient: false,
  source: false,
  revision: 'r',
  provenance: null,
  state: 'unbound',
  send_capability: 'unknown',
  last_seen_at: null,
}
afterEach(() => vi.restoreAllMocks())
test('strict archive and binding selection uses namespace and historical scope', async () => {
  const get = vi
    .spyOn(apiClient, 'get')
    .mockResolvedValueOnce({
      data: {
        items: [
          {
            archive_namespace: id,
            bot_id: null,
            label: 'Archive',
            role: 'active',
            access: 'available',
            history_complete: false,
          },
        ],
      },
    })
    .mockResolvedValueOnce({ data: { items: [binding], next_cursor: null } })
  expect((await getArchives())[0].archiveNamespace).toBe(id)
  expect((await getArchiveBindings(id, null)).items[0].telegramChatId).toBe('-100')
  expect(get.mock.calls[1][1]?.params).toEqual({ scope: 'all', archive_namespace: id })
})
test('messages preserve 64-bit IDs and use all filters', async () => {
  const get = vi
    .spyOn(apiClient, 'get')
    .mockResolvedValue({ data: { items: [msg], next_cursor: 'next', coverage: 'partial' } })
  const result = await getArchiveMessages(id, id, '-100', 'cursor', '2026-01-01', '2026-01-02')
  expect(result.items[0].messageId).toBe('9007199254740993')
  expect(get.mock.calls[0][1]?.params).toEqual({
    archive_namespace: id,
    cursor: 'cursor',
    date_from: '2026-01-01',
    date_to: '2026-01-02',
  })
})
test.each([
  { ...msg, extra: true },
  { ...msg, event_kind: 'new' },
  { ...msg, archive_namespace: '22345678-1234-4234-8234-123456789abc' },
  { ...msg, telegram_chat_id: '-101' },
  { ...msg, files: [{ ...file, sha256: null }] },
  { ...msg, files: [{ ...file, size_bytes: 0 }] },
  { ...msg, files: [{ ...file, state: 'unsupported' }] },
])('rejects invalid or cross-archive data', async (invalid) => {
  vi.spyOn(apiClient, 'get').mockResolvedValue({ data: { items: [invalid], next_cursor: null, coverage: 'partial' } })
  await expect(getArchiveMessages(id, id, '-100', null, '', '')).rejects.toMatchObject({
    code: 'api_response_contract_invalid',
  })
})
test('conflict strings preserve large integers without JSON parsing', async () => {
  const original = '{"id":9007199254740993}'
  vi.spyOn(apiClient, 'get').mockResolvedValue({
    data: {
      original_sha256: hash,
      original_update_json: original,
      alternatives: [{ sha256: hash, received_at: '2026-01-01T00:00:00Z', update_json: '<script>bad</script>' }],
      next_cursor: null,
    },
  })
  expect((await getArchiveConflicts(id, id, null)).originalUpdateJson).toBe(original)
})
test('downloads through the authenticated client using the exact file version', async () => {
  const blob = new Blob(['a'])
  const get = vi
    .spyOn(apiClient, 'get')
    .mockResolvedValueOnce({ data: blob })
    .mockResolvedValueOnce({ data: new Blob([]) })
  const signal = new AbortController().signal
  expect(await downloadArchiveFile(id, id, id, id, signal)).toBe(blob)
  expect(get.mock.calls[0][1]).toMatchObject({
    params: { archive_namespace: id, file_version_ref: id },
    responseType: 'blob',
    signal,
  })
  await expect(downloadArchiveFile(id, id, id, id, signal)).rejects.toMatchObject({
    code: 'api_response_contract_invalid',
  })
})
test('source archive view filters by internal chat without altering namespace', async () => {
  const get = vi.spyOn(apiClient, 'get').mockResolvedValue({ data: { items: [binding], next_cursor: 'next' } })
  await getArchiveBindings(id, 'cursor', undefined, 123)
  expect(get.mock.calls[0][1]?.params).toEqual({
    scope: 'all',
    archive_namespace: id,
    internal_chat_id: 123,
    cursor: 'cursor',
  })
})
test.each([
  {
    items: [
      { archive_namespace: id, bot_id: null, label: 'x', role: 'new', access: 'available', history_complete: false },
    ],
  },
  { items: [], next_cursor: null },
])('rejects malformed archive registry', async (data) => {
  vi.spyOn(apiClient, 'get').mockResolvedValue({ data })
  await expect(getArchives()).rejects.toMatchObject({ code: 'api_response_contract_invalid' })
})
test('rejects wrong conflict envelope and non-blob file', async () => {
  vi.spyOn(apiClient, 'get')
    .mockResolvedValueOnce({
      data: { original_sha256: 'bad', original_update_json: '{}', alternatives: [], next_cursor: null },
    })
    .mockResolvedValueOnce({ data: 'not blob' })
  await expect(getArchiveConflicts(id, id, null)).rejects.toMatchObject({ code: 'api_response_contract_invalid' })
  await expect(downloadArchiveFile(id, id, id, id, new AbortController().signal)).rejects.toMatchObject({
    code: 'api_response_contract_invalid',
  })
})
