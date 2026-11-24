import { describe, expect, it, vi, beforeEach } from 'vitest'
import { apiClient } from '@/core/api/apiClient'
import { getTelegramStatus, saveTelegramBot, revealTelegramToken } from './telegramApi'

const direction = { state: 'unknown', restrictions: [], checked_at: null }
const status = {
  bot: null,
  bot_settings_revision: 'r1',
  collector: {
    archive_namespace: null,
    archive_access: 'unconfigured',
    identity: 'unknown',
    observer_bot_id: null,
    identity_evidence: null,
    evidence_at: null,
    webhook: 'unknown',
    receiving: 'unknown',
    last_observed_at: null,
    history_complete: false,
    limitations: [],
  },
  quarantine: { receiving: direction, delivery: direction },
  local_token_reveal_allowed: false,
  upload_limits: { max_files: 10, max_file_bytes: 10, max_total_bytes: 20 },
}
describe('Telegram stage 1 API', () => {
  beforeEach(() => vi.restoreAllMocks())
  it('validates and transforms status without inferring availability', async () => {
    vi.spyOn(apiClient, 'get').mockResolvedValue({ data: status })
    const result = await getTelegramStatus()
    expect(result.collector.archiveAccess).toBe('unconfigured')
    expect(result.quarantine.receiving.state).toBe('unknown')
    expect(result.quarantine.delivery.state).toBe('unknown')
    expect(result.botSettingsRevision).toBe('r1')
  })
  it.each([
    { ...status, extra: true },
    { ...status, quarantine: undefined },
    { ...status, collector: { ...status.collector, identity: 'unexpected' } },
    {
      ...status,
      quarantine: { ...status.quarantine, receiving: { ...direction, checked_at: '2026-01-01T00:00:00Z' } },
    },
  ])('rejects invalid DTO', async (data) => {
    vi.spyOn(apiClient, 'get').mockResolvedValue({ data })
    await expect(getTelegramStatus()).rejects.toMatchObject({ code: 'api_response_contract_invalid' })
  })
  it('uses mutation metadata and does not put reveal into status', async () => {
    const post = vi
      .spyOn(apiClient, 'post')
      .mockResolvedValueOnce({ data: { bot: null, bot_settings_revision: 'r2', collector: status.collector } })
      .mockResolvedValueOnce({ data: { token: 'secret' } })
    await saveTelegramBot({ action: 'connect', token: 'secret', expected_revision: 'r1' })
    expect(post.mock.calls[0][2]).toMatchObject({
      skipAuthRefresh: true,
      headers: { 'Idempotency-Key': expect.any(String) },
    })
    expect(await revealTelegramToken('r2')).toBe('secret')
    expect(post.mock.calls[1][2]).toMatchObject({
      skipAuthRefresh: true,
      headers: { 'Idempotency-Key': expect.any(String) },
    })
  })
})
it.each(['-9223372036854775809', '9223372036854775808', '1e3'])(
  'rejects invalid Telegram identifier %s',
  async (id) => {
    vi.spyOn(apiClient, 'get').mockResolvedValue({
      data: { ...status, bot: { bot_id: id, username: null, display_name: 'Bot', revision: 'r', enabled: true } },
    })
    await expect(getTelegramStatus()).rejects.toMatchObject({ code: 'api_response_contract_invalid' })
    vi.restoreAllMocks()
  },
)
it('accepts signed 64-bit Telegram identifier without numeric conversion', async () => {
  vi.spyOn(apiClient, 'get').mockResolvedValue({
    data: {
      ...status,
      bot: { bot_id: '9223372036854775807', username: null, display_name: 'Bot', revision: 'r', enabled: true },
    },
  })
  expect((await getTelegramStatus()).bot?.botId).toBe('9223372036854775807')
  vi.restoreAllMocks()
})
it.each([
  {
    state: 'clear',
    restrictions: [{ scope: 'instance', reason: 'restore_review' }],
    checked_at: '2026-01-01T00:00:00Z',
  },
  { state: 'restricted', restrictions: [], checked_at: '2026-01-01T00:00:00Z' },
  { state: 'clear', restrictions: [], checked_at: null },
  {
    state: 'restricted',
    restrictions: [
      { scope: 'instance', reason: 'restore_review' },
      { scope: 'affected', reason: 'owner_unconfirmed' },
    ],
    checked_at: '2026-01-01T00:00:00Z',
  },
])('rejects inconsistent quarantine state', async (receiving) => {
  vi.spyOn(apiClient, 'get').mockResolvedValue({ data: { ...status, quarantine: { ...status.quarantine, receiving } } })
  await expect(getTelegramStatus()).rejects.toMatchObject({ code: 'api_response_contract_invalid' })
  vi.restoreAllMocks()
})
it('requires an actual timestamp for observed receipt', async () => {
  vi.spyOn(apiClient, 'get').mockResolvedValue({
    data: { ...status, collector: { ...status.collector, receiving: 'observed' } },
  })
  await expect(getTelegramStatus()).rejects.toMatchObject({ code: 'api_response_contract_invalid' })
  vi.restoreAllMocks()
})
it('preserves independent quarantine directions and known restrictions under unknown coverage', async () => {
  const receiving = {
    state: 'unknown',
    checked_at: null,
    restrictions: [
      { scope: 'affected', reason: 'webhook_unconfirmed' },
      { scope: 'instance', reason: 'restore_review' },
    ],
  }
  const delivery = {
    state: 'restricted',
    checked_at: '2026-01-01T00:00:00Z',
    restrictions: [
      { scope: 'instance', reason: 'history_incomplete' },
      { scope: 'instance', reason: 'owner_unconfirmed' },
    ],
  }
  const get = vi.spyOn(apiClient, 'get').mockResolvedValue({ data: { ...status, quarantine: { receiving, delivery } } })
  const post = vi.spyOn(apiClient, 'post')
  const result = await getTelegramStatus()
  expect(result.quarantine.receiving).toEqual({
    state: 'unknown',
    checkedAt: null,
    restrictions: receiving.restrictions,
  })
  expect(result.quarantine.delivery.state).toBe('restricted')
  expect(get).toHaveBeenCalledTimes(1)
  expect(post).not.toHaveBeenCalled()
  vi.restoreAllMocks()
})
it('returns the validated bot ID from the write response without exposing the submitted token', async () => {
  vi.spyOn(apiClient, 'post').mockResolvedValue({
    data: {
      bot: { bot_id: '456', username: null, display_name: 'B', revision: 'b', enabled: true },
      bot_settings_revision: 'r2',
      collector: status.collector,
    },
  })
  const result = await saveTelegramBot(
    { action: 'connect', token: 'sensitive', expected_revision: 'r1' },
    '12345678-1234-4234-8234-123456789abc',
  )
  expect(result.bot?.botId).toBe('456')
  expect(JSON.stringify(result)).not.toContain('sensitive')
  vi.restoreAllMocks()
})
it.each([
  { state: 'unknown', checked_at: null, restrictions: [{ scope: 'unknown', reason: 'unexpected' }] },
  {
    state: 'unknown',
    checked_at: null,
    restrictions: [
      { scope: 'instance', reason: 'restore_review' },
      { scope: 'instance', reason: 'restore_review' },
    ],
  },
  { state: 'restricted', checked_at: null, restrictions: [{ scope: 'instance', reason: 'restore_review' }] },
])('rejects corrupt restore guard metadata', async (receiving) => {
  vi.spyOn(apiClient, 'get').mockResolvedValue({ data: { ...status, quarantine: { receiving, delivery: direction } } })
  await expect(getTelegramStatus()).rejects.toMatchObject({ code: 'api_response_contract_invalid' })
  vi.restoreAllMocks()
})
