import { apiClient } from '@/core/api/apiClient'
import { getSources, getRoles, putRoles, postBinding } from './telegramBindingsApi'
const id = '12345678-1234-4234-8234-123456789abc'
const roles = {
  internal_chat_id: 1,
  name: 'Source',
  source: true,
  source_basis: 'user',
  recipient: false,
  revision: 'r',
}
const binding = {
  binding_id: id,
  current_link: null,
  historical_links: [],
  lifecycle: 'active',
  bot_id: null,
  telegram_chat_id: '-100',
  internal_chat_id: null,
  telegram_title: 'Name',
  internal_name: null,
  chat_type: 'group',
  recipient: false,
  source: false,
  revision: 'br',
  provenance: null,
  state: 'unbound',
  send_capability: 'unknown',
  last_seen_at: null,
}
afterEach(() => vi.restoreAllMocks())
test('strictly reads paged source roles with hidden selection', async () => {
  const get = vi
    .spyOn(apiClient, 'get')
    .mockResolvedValue({ data: { items: [{ ...roles, hidden: true }], next_cursor: 'next' } })
  expect(await getSources('q', true, 'c')).toMatchObject({
    items: [{ internalChatId: 1, sourceBasis: 'user', hidden: true }],
    nextCursor: 'next',
  })
  expect(get.mock.calls[0][1]?.params).toEqual({ q: 'q', include_hidden: true, cursor: 'c' })
})
test('reads and writes role DTO through authenticated client', async () => {
  vi.spyOn(apiClient, 'get').mockResolvedValue({ data: roles })
  const put = vi.spyOn(apiClient, 'put').mockResolvedValue({ data: roles })
  expect((await getRoles(1)).revision).toBe('r')
  await putRoles(
    1,
    { source: true, recipient: false, source_action: 'preserve', expected_revision: 'r', reason: 'check' },
    id,
  )
  expect(put.mock.calls[0][2]).toMatchObject({ skipAuthRefresh: true, headers: { 'Idempotency-Key': id } })
})
test('sends bind with explicit CAS and idempotency', async () => {
  const post = vi.spyOn(apiClient, 'post').mockResolvedValue({ data: { binding } })
  const body = {
    action: 'unbind' as const,
    binding_id: id,
    expected_revision: 'br',
    internal_chat_id: null,
    expected_chat_revision: null,
    source: false,
    recipient: false,
    source_action: 'preserve' as const,
    reason: 'check',
  }
  expect((await postBinding(body, id)).bindingId).toBe(id)
  expect(post.mock.calls[0][1]).toEqual(body)
  expect(post.mock.calls[0][2]).toMatchObject({ skipAuthRefresh: true, headers: { 'Idempotency-Key': id } })
})
test.each([
  { ...roles, source_basis: 'bad' },
  { ...roles, other: 1 },
  { ...roles, internal_chat_id: 9007199254740992 },
])('rejects malformed role', async (data) => {
  vi.spyOn(apiClient, 'get').mockResolvedValue({ data })
  await expect(getRoles(1)).rejects.toMatchObject({ code: 'api_response_contract_invalid' })
})
test('first source page omits cursor', async () => {
  const get = vi.spyOn(apiClient, 'get').mockResolvedValue({ data: { items: [], next_cursor: null } })
  await getSources('', false, null)
  expect(get.mock.calls[0][1]?.params).toEqual({ q: '', include_hidden: false })
})
