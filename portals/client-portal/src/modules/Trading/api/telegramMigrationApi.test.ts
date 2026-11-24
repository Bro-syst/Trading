import { apiClient } from '@/core/api/apiClient'
import { confirmMigrationReview, getMigrationReview } from './telegramMigrationApi'
const id = '12345678-1234-4234-8234-123456789abc'
const revision = 'a'.repeat(64)
const payload = {
  chat_ids: ['-100', '-200'],
  attempts: [
    {
      operation_id: id,
      part_id: id,
      attempt_id: id,
      state: 'rejected',
      cancelled: false,
      late_conflict: false,
      duplicate_risk: 'none',
    },
  ],
  decisions: [{ id: '1', actor_id: 'worker', reason: 'prior review', at: '2026-01-01T00:00:00Z' }],
  revision,
  conflict: true,
}
afterEach(() => vi.restoreAllMocks())
test('reads linked graph and confirms with idempotency without authentication replay', async () => {
  const get = vi.spyOn(apiClient, 'get').mockResolvedValue({ data: payload })
  const post = vi.spyOn(apiClient, 'post').mockResolvedValue({ data: { ...payload, conflict: false } })
  const signal = new AbortController().signal
  expect((await getMigrationReview('-100', signal)).attempts[0]).toMatchObject({ operationId: id, attemptId: id })
  expect(get).toHaveBeenCalledWith('/api/client/v1/trading/telegram/migration-reviews/-100', { signal })
  expect((await confirmMigrationReview('-100', { expected_revision: revision, reason: 'checked' }, id)).conflict).toBe(
    false,
  )
  expect(post).toHaveBeenCalledWith(
    '/api/client/v1/trading/telegram/migration-reviews/-100/confirm',
    { expected_revision: revision, reason: 'checked' },
    { skipAuthRefresh: true, headers: { 'Idempotency-Key': id } },
  )
})
test.each([
  { ...payload, extra: true },
  { ...payload, chat_ids: ['-01'] },
  { ...payload, chat_ids: ['0'] },
  { ...payload, chat_ids: ['-100', '-100'] },
  { ...payload, attempts: [...payload.attempts, ...payload.attempts] },
  { ...payload, attempts: [{ ...payload.attempts[0], state: 'complete' }] },
  { ...payload, revision: 'x' },
  { ...payload, decisions: [{ id: '0', actor_id: 'x', reason: 'r', at: '2026-01-01T00:00:00Z' }] },
])('rejects invalid or ambiguous review DTO', async (data) => {
  vi.spyOn(apiClient, 'get').mockResolvedValue({ data })
  await expect(getMigrationReview('-100')).rejects.toMatchObject({ code: 'api_response_contract_invalid' })
})
test('rejects a noncanonical or out-of-range chat ID before HTTP', async () => {
  const get = vi.spyOn(apiClient, 'get')
  await expect(getMigrationReview('-01')).rejects.toThrow()
  await expect(getMigrationReview('9223372036854775808')).rejects.toThrow()
  expect(get).not.toHaveBeenCalled()
})
