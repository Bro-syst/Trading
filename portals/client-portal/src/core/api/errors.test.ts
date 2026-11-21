import { AxiosError, AxiosHeaders, type InternalAxiosRequestConfig } from 'axios'
import { decodeApiResponse, mapApiError, projectApiError, safeErrorMessage } from './errors'

describe('closed client API error boundary', () => {
  test.each([
    [401, 'unauthorized'],
    [403, 'forbidden'],
    [404, 'not_found'],
    [409, 'conflict'],
    [423, 'locked'],
    [400, 'validation'],
    [422, 'validation'],
    [500, 'server'],
  ])('maps safe status %s', (status, kind) => {
    const error = new AxiosError(
      'raw secret',
      'ERR_BAD_RESPONSE',
      { headers: new AxiosHeaders() } as InternalAxiosRequestConfig,
      null,
      {
        data: { code: 'invalid_credentials', message: 'raw backend secret' },
        status,
        statusText: '',
        headers: { 'x-request-id': 'safe-req' },
        config: { headers: new AxiosHeaders() },
      },
    )
    expect(mapApiError(error)).toEqual({ kind, status, code: 'invalid_credentials', requestId: 'safe-req' })
  })

  test('rejects raw carriers, hostile status and unapproved code/request metadata', () => {
    const hostile = {
      kind: 'server',
      status: Number.NaN,
      code: 'not-approved',
      requestId: 'bad\nvalue',
      message: 'secret',
      cause: { secret: true },
    }
    expect(projectApiError(hostile)).toEqual({ kind: 'server' })
    for (const status of [99, 600, Infinity, -Infinity, 200.5, '401']) {
      expect(projectApiError({ kind: 'unknown', status })).toEqual({ kind: 'unknown' })
    }
  })

  test('turns native/Zod success decoder failures into a fresh local error only', () => {
    const marker = new Error('decoder secret')
    Object.defineProperty(marker, 'hidden', { value: 'sentinel' })
    try {
      decodeApiResponse({ data: {}, status: 200, headers: { 'x-request-id': 'req-safe' } }, () => {
        throw marker
      })
    } catch (error) {
      expect(error).toEqual({
        kind: 'unknown',
        status: 200,
        code: 'api_response_contract_invalid',
        requestId: 'req-safe',
      })
      expect(JSON.stringify(error)).not.toContain('sentinel')
    }
  })

  test('uses only local safe messages and never the backend message', () => {
    expect(safeErrorMessage({ kind: 'unauthorized', code: 'invalid_credentials' }, 'login')).toBe(
      'The credentials or code could not be accepted.',
    )
    expect(safeErrorMessage({ kind: 'network' }, 'general')).toBe('The service could not be reached. Try again.')
    expect(
      safeErrorMessage({ kind: 'conflict', code: 'client_password_token_already_consumed' }, 'password'),
    ).toContain('already used')
  })

  test('covers safe network/timeout and local presentation categories', () => {
    expect(mapApiError(new AxiosError('offline'))).toEqual({ kind: 'network' })
    expect(mapApiError(new AxiosError('timeout', 'ECONNABORTED'))).toEqual({ kind: 'timeout' })
    expect(mapApiError({ kind: 'locked', status: 423, requestId: ' req-2 ' })).toEqual({
      kind: 'locked',
      status: 423,
      requestId: 'req-2',
    })
    expect(mapApiError({ kind: 'invalid', status: 204 })).toEqual({ kind: 'unknown', status: 204 })
    expect(safeErrorMessage({ kind: 'forbidden' })).toBe('This action is not allowed.')
    expect(safeErrorMessage({ kind: 'not_found' })).toBe('The requested item was not found.')
    expect(safeErrorMessage({ kind: 'conflict' })).toBe('The request conflicts with the current state.')
    expect(safeErrorMessage({ kind: 'locked' })).toContain('temporarily unavailable')
    expect(safeErrorMessage({ kind: 'server' })).toContain('could not be completed safely')
    expect(safeErrorMessage({ kind: 'unauthorized', code: 'client_password_token_expired' }, 'password')).toContain(
      'invalid or expired',
    )
  })
})
