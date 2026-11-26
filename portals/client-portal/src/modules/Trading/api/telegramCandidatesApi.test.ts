import { apiClient } from '@/core/api/apiClient'
import { getTelegramCandidates } from './telegramCandidatesApi'
const id = '12345678-1234-4234-8234-123456789abc'
const item = {
  binding_id: id,
  current_link: null,
  historical_links: [],
  lifecycle: 'active',
  bot_id: null,
  telegram_chat_id: '-9223372036854775808',
  internal_chat_id: null,
  telegram_title: 'Same',
  internal_name: null,
  chat_type: 'group',
  recipient: false,
  source: false,
  revision: 'r',
  provenance: {
    identity: 'unknown',
    archive_namespace: id,
    observer_bot_id: null,
    run_id: null,
    observation_id: id,
    confirmed_at: null,
  },
  state: 'unbound',
  send_capability: 'unknown',
  last_seen_at: null,
}
afterEach(() => vi.restoreAllMocks())
test('reads the strict paged DTO and keeps Telegram IDs as strings', async () => {
  const get = vi.spyOn(apiClient, 'get').mockResolvedValue({ data: { items: [item], next_cursor: 'next' } })
  const result = await getTelegramCandidates(null)
  expect(get).toHaveBeenCalledWith('/api/client/v1/trading/telegram/chats', {
    params: {},
    signal: undefined,
  })
  expect(result.items[0]).toMatchObject({
    telegramChatId: '-9223372036854775808',
    provenance: { archiveNamespace: id, identity: 'unknown' },
  })
  await getTelegramCandidates('next')
  expect(get.mock.calls[1][1]?.params).toEqual({ cursor: 'next' })
})
test.each([
  { ...item, extra: true },
  { ...item, chat_type: 'new' },
  { ...item, provenance: { ...item.provenance, identity: 'new' } },
  { ...item, telegram_chat_id: '9223372036854775808' },
  { ...item, internal_chat_id: 9007199254740992 },
])('rejects malformed candidate', async (invalid) => {
  vi.spyOn(apiClient, 'get').mockResolvedValue({ data: { items: [invalid], next_cursor: null } })
  await expect(getTelegramCandidates(null)).rejects.toMatchObject({ code: 'api_response_contract_invalid' })
})
test('rejects invalid page and propagates failures', async () => {
  vi.spyOn(apiClient, 'get')
    .mockResolvedValueOnce({ data: { items: [], next_cursor: null, extra: true } })
    .mockRejectedValueOnce({ kind: 'network' })
  await expect(getTelegramCandidates(null)).rejects.toMatchObject({ code: 'api_response_contract_invalid' })
  await expect(getTelegramCandidates(null)).rejects.toMatchObject({ kind: 'network' })
})
