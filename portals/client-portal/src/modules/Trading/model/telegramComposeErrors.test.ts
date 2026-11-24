import { AxiosError, AxiosHeaders } from 'axios'
import { createApiClient } from '@/core/api/apiClient'
import { projectApiError } from '@/core/api/errors'
import { activateCompose, clearCompose, currentCompose } from './telegramComposeState'
import { addRegistered, verifyFiles } from './telegramComposeFiles'
const api = vi.hoisted(() => ({
  copyMessageFile: vi.fn(),
  getMessageFile: vi.fn(),
  getMessageFileByKey: vi.fn(),
  uploadMessageFile: vi.fn(),
}))
vi.mock('../api/telegramComposeApi', () => api)
const owner = 'account:user'
const uuid = '12345678-1234-4234-8234-123456789abc'
const file = { fileId: uuid, name: 'file', mimeType: null, sizeBytes: 1, sha256: 'a'.repeat(64), state: 'available' }
async function mapped(status: number, code: string) {
  const client = createApiClient()
  client.defaults.adapter = async (config) =>
    Promise.reject(
      new AxiosError('secret', 'ERR_BAD_RESPONSE', config, null, {
        config,
        status,
        statusText: '',
        headers: new AxiosHeaders(),
        data: { code, message: 'secret path', request_id: uuid },
      }),
    )
  try {
    await client.get('/api/client/v1/trading/telegram/message-files/' + uuid, { skipAuthRefresh: true })
  } catch (e) {
    return projectApiError(e)
  }
  throw new Error('expected')
}
beforeEach(() => {
  clearCompose(owner)
  sessionStorage.clear()
  vi.resetAllMocks()
  activateCompose(owner)
  api.copyMessageFile.mockResolvedValue(file)
})
afterEach(() => clearCompose(owner))
test.each([
  [404, 'not_found', 'missing'],
  [403, 'forbidden', 'access_denied'],
  [503, 'storage_unavailable', 'storage_error'],
] as const)('file check %i becomes an individual blocking state', async (status, code, expected) => {
  await addRegistered(owner, [{ document_id: 1, term_id: 2, offer_date: '2026-01-01', document_scope: 'offer' }])
  api.getMessageFile.mockRejectedValue(await mapped(status, code))
  await verifyFiles(owner)
  expect(currentCompose()!.attachments[0]).toMatchObject({
    status: expected,
    errorStatus: status,
    errorCode: code,
    file,
  })
})
test('network failure remains distinct from preparation uncertainty', async () => {
  await addRegistered(owner, [{ document_id: 1, term_id: 2, offer_date: '2026-01-01', document_scope: 'offer' }])
  api.getMessageFile.mockRejectedValue({ kind: 'network' })
  await verifyFiles(owner)
  expect(currentCompose()!.attachments[0]).toMatchObject({ status: 'network_error', file })
})
test.each(['file_too_large', 'request_too_large'] as const)('413 %s survives the full mapper', async (code) => {
  expect(await mapped(413, code)).toMatchObject({ kind: 'validation', status: 413, code })
})
