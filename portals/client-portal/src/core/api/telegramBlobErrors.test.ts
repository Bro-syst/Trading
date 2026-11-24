import { AxiosError, AxiosHeaders } from 'axios'
import { createApiClient } from './apiClient'
import { projectApiError } from './errors'
import { clearAuthRuntime } from '@/core/auth/authRuntime'
const id = '12345678-1234-4234-8234-123456789abc'
const url = `/api/client/v1/trading/telegram/messages/${id}/files/${id}`
async function request(
  status: number,
  payload: string,
  options: { mime?: string; url?: string; header?: string } = {},
) {
  const client = createApiClient()
  client.defaults.adapter = async (config) =>
    Promise.reject(
      new AxiosError('raw transport secret', 'ERR_BAD_RESPONSE', config, null, {
        config,
        status,
        statusText: '',
        headers: new AxiosHeaders(options.header ? { 'content-type': options.header } : {}),
        data: new Blob([payload], { type: options.mime ?? 'application/json' }),
      }),
    )
  try {
    await client.get(options.url ?? url, { responseType: 'blob', skipAuthRefresh: true })
  } catch (cause) {
    return projectApiError(cause)
  }
  throw new Error('expected failure')
}
beforeEach(() => clearAuthRuntime())
test.each([
  [401, 'unauthorized', 'unauthorized'],
  [403, 'forbidden', 'forbidden'],
  [409, 'file_not_available', 'conflict'],
  [503, 'archive_unavailable', 'server'],
] as const)('full client decodes %i JSON blob without exposing message', async (status, code, kind) => {
  const error = await request(status, JSON.stringify({ code, message: 'secret/path', request_id: id }))
  expect(error).toEqual({ kind, status, code, requestId: id })
  expect(JSON.stringify(error)).not.toContain('secret')
})
test.each([
  ['{bad', 'application/json'],
  [JSON.stringify({ code: 'file_not_available', message: 'secret', request_id: 'broken' }), 'application/json'],
  [
    JSON.stringify({ code: 'file_not_available', message: 'secret', request_id: id, extra: 'unsafe' }),
    'application/json',
  ],
  [JSON.stringify({ code: 'file_not_available', message: 'secret', request_id: id }), 'text/html'],
  ['x'.repeat(65537), 'application/json'],
] as const)('rejects malformed, oversized or non-JSON blobs safely', async (payload, mime) => {
  expect(await request(409, payload, { mime })).toEqual({ kind: 'unknown' })
})
test('does not decode Blob errors for other endpoints', async () => {
  const error = await request(409, JSON.stringify({ code: 'file_not_available', message: 'secret', request_id: id }), {
    url: '/api/client/v1/trading/telegram/status',
  })
  expect(error).toEqual({ kind: 'unknown' })
})
test('does not decode conflicting content types', async () => {
  const error = await request(409, JSON.stringify({ code: 'file_not_available', message: 'secret', request_id: id }), {
    header: 'text/html',
  })
  expect(error).toEqual({ kind: 'unknown' })
})
test('duplicate JSON keys, including escaped spellings, are not classified', async () => {
  const duplicate = `{"code":"file_not_available","\\u0063ode":"file_not_available","message":"secret","request_id":"${id}"}`
  expect(await request(409, duplicate)).toEqual({ kind: 'unknown' })
})
test('escaped quotes inside a safe message do not resemble another key', async () => {
  const payload = JSON.stringify({
    code: 'file_not_available',
    message: 'text with "code": and \\ slash',
    request_id: id,
  })
  expect(await request(409, payload)).toMatchObject({ kind: 'conflict', code: 'file_not_available' })
})
test('legacy authentication envelopes retain their established contract', async () => {
  const error = await request(403, JSON.stringify({ code: 'csrf_failed', detail: 'never display this' }))
  expect(error).toEqual({ kind: 'forbidden', status: 403, code: 'csrf_failed' })
  expect(JSON.stringify(error)).not.toContain('never display')
})
