import axios, { AxiosError, AxiosHeaders } from 'axios'
import { setupErrorInterceptor } from './apiClient'
import { projectApiError } from './errors'
const requestId = 'c8bb0a17-a7d3-4c36-977b-16f17dfc4444'
async function reject(status: number, data: unknown, header?: string) {
  const client = axios.create({
    adapter: async (config) =>
      Promise.reject(
        new AxiosError('secret', 'ERR_BAD_RESPONSE', config, null, {
          config,
          status,
          statusText: '',
          headers: new AxiosHeaders(header ? { 'x-request-id': header } : {}),
          data,
        }),
      ),
  })
  setupErrorInterceptor(client)
  try {
    await client.get('/api/client/v1/trading/telegram/status')
  } catch (e) {
    return projectApiError(e)
  }
  throw new Error('expected rejection')
}
test('preserves only safe, allowed status/code across interceptor and projection', async () => {
  expect(await reject(409, { code: 'revision_conflict', message: 'secret', request_id: requestId })).toEqual({
    kind: 'conflict',
    status: 409,
    code: 'revision_conflict',
    requestId,
  })
  expect(await reject(422, { code: 'revision_conflict', message: 'secret', request_id: requestId })).toMatchObject({
    kind: 'unknown',
  })
  expect(await reject(409, { code: 'revision_conflict', message: 'secret', request_id: 'bad' })).toMatchObject({
    kind: 'unknown',
  })
  expect(await reject(503, { code: 'surprise', message: 'secret', request_id: requestId })).toMatchObject({
    kind: 'unknown',
  })
})

test('prefers a safe header and falls back only to a canonical body UUID', async () => {
  const envelope = { code: 'invalid_bot_token', message: 'secret', request_id: requestId }
  expect((await reject(422, envelope, '1234567890abcdef1234567890abcdef')).requestId).toBe(
    '1234567890abcdef1234567890abcdef',
  )
  expect((await reject(422, envelope, 'bad header!')).requestId).toBe(requestId)
  expect((await reject(422, { ...envelope, request_id: 'bad' })).requestId).toBeUndefined()
  expect((await reject(422, envelope, 'different-valid-id')).requestId).toBe('different-valid-id')
})
test.each([
  [422, 'invalid_bot_token'],
  [503, 'telegram_unavailable'],
  [409, 'revision_conflict'],
  [409, 'operation_blocked'],
  [409, 'idempotency_conflict'],
  [503, 'storage_unavailable'],
] as const)('recognizes the Telegram bot response pair %s/%s through the interceptor', async (status, code) => {
  const result = await reject(status, { code, message: 'sensitive', request_id: requestId })
  expect(result).toMatchObject({ status, code })
  expect(JSON.stringify(result)).not.toContain('sensitive')
})
test('a damaged terminal envelope does not expose its terminal code', async () => {
  const result = await reject(503, { code: 'telegram_unavailable', message: 'sensitive', request_id: 'bad' })
  expect(result.code).toBeUndefined()
  expect(result.kind).toBe('unknown')
})
