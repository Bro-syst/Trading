import { apiClient } from '@/core/api/apiClient'
import { getRoute, putRoute } from './telegramRoutesApi'
const uuid = '12345678-1234-4234-8234-123456789abc'
afterEach(() => vi.restoreAllMocks())
test('reads and transforms a closed route', async () => {
  const get = vi
    .spyOn(apiClient, 'get')
    .mockResolvedValue({ data: { source_id: 1, recipient_ids: [2, 3], revision: 'r' } })
  expect(await getRoute(1)).toEqual({ sourceId: 1, recipientIds: [2, 3], revision: 'r' })
  expect(get).toHaveBeenCalledWith('/api/client/v1/trading/telegram/routes/1', { signal: undefined })
})
test('writes the exact snapshot with idempotency and no auth replay', async () => {
  const put = vi
    .spyOn(apiClient, 'put')
    .mockResolvedValue({ data: { source_id: 1, recipient_ids: [], revision: 'next' } })
  expect((await putRoute(1, [], 'r', uuid)).revision).toBe('next')
  expect(put).toHaveBeenCalledWith(
    '/api/client/v1/trading/telegram/routes/1',
    { recipient_ids: [], expected_revision: 'r' },
    { skipAuthRefresh: true, headers: { 'Idempotency-Key': uuid } },
  )
})
test.each([
  { source_id: 2, recipient_ids: [], revision: 'r' },
  { source_id: 1, recipient_ids: [2, 2], revision: 'r' },
  { source_id: 1, recipient_ids: [9007199254740992], revision: 'r' },
  { source_id: 1, recipient_ids: [], revision: 'r', extra: true },
  { source_id: 1, recipient_ids: [], revision: '' },
])('rejects malformed response', async (data) => {
  vi.spyOn(apiClient, 'get').mockResolvedValue({ data })
  await expect(getRoute(1)).rejects.toMatchObject({ code: 'api_response_contract_invalid' })
})
test('rejects a successful write response that does not match the submitted selection', async () => {
  vi.spyOn(apiClient, 'put').mockResolvedValue({ data: { source_id: 1, recipient_ids: [3], revision: 'next' } })
  await expect(putRoute(1, [2], 'r', uuid)).rejects.toMatchObject({ code: 'api_response_contract_invalid' })
})
