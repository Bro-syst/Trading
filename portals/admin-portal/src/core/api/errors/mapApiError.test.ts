import { AxiosError, AxiosHeaders } from 'axios'
import type { InternalAxiosRequestConfig } from 'axios'
import { describe, expect, it } from 'vitest'
import { mapApiError } from '@/core/api/errors/mapApiError'

function passwordBearingTransportError(code: string, field: 'password' | 'new_password', secret: string) {
  const config = {
    headers: new AxiosHeaders(),
    method: 'post',
    url: '/api/admin/v1/clients',
    data: JSON.stringify({ [field]: secret }),
  } as InternalAxiosRequestConfig
  return new AxiosError(
    code === 'ECONNABORTED' ? 'timeout' : 'Network Error',
    code,
    config,
    { requestBody: config.data },
  )
}

describe('mapApiError', () => {
  it('maps 401 to unauthorized', () => {
    const error = {
      isAxiosError: true,
      message: 'Request failed',
      response: {
        status: 401,
        data: { status: { description: 'Unauthorized' } },
        headers: {
          'x-request-id': 'req_401',
        },
      },
    }

    expect(mapApiError(error)).toMatchObject({
      kind: 'unauthorized',
      status: 401,
      requestId: 'req_401',
    })
    expect(mapApiError(error)).not.toHaveProperty('message')
  })

  it('maps backend code and locked status', () => {
    const error = {
      isAxiosError: true,
      message: 'Request failed',
      response: {
        status: 423,
        data: {
          error_code: 'account_locked',
          message: 'Admin account is locked',
          correlation_id: 'corr_locked',
        },
        headers: {},
      },
    }

    expect(mapApiError(error)).toMatchObject({
      kind: 'locked',
      status: 423,
      code: 'account_locked',
    })
    expect(mapApiError(error)).not.toHaveProperty('message')
    expect(mapApiError(error)).not.toHaveProperty('requestId')
  })

  it('keeps a code fallback for compatibility error envelopes', () => {
    const error = {
      isAxiosError: true,
      message: 'Request failed',
      response: {
        status: 403,
        data: {
          code: 'permission_denied',
          message: 'Permission denied',
        },
        headers: {},
      },
    }

    expect(mapApiError(error)).toMatchObject({
      kind: 'forbidden',
      status: 403,
      code: 'permission_denied',
    })
  })

  it('maps forbidden, not found, and conflict responses to dedicated kinds', () => {
    const forbidden = mapApiError({
      isAxiosError: true,
      message: 'Request failed',
      response: {
        status: 403,
        data: { detail: 'Forbidden for current admin user scope' },
        headers: { 'x-request-id': 'req_403' },
      },
    })

    const notFound = mapApiError({
      isAxiosError: true,
      message: 'Request failed',
      response: {
        status: 404,
        data: { detail: 'Requested resource was not found in current scope' },
        headers: { 'x-request-id': 'req_404' },
      },
    })

    const conflict = mapApiError({
      isAxiosError: true,
      message: 'Request failed',
      response: {
        status: 409,
        data: { detail: 'Resource state does not allow this operation' },
        headers: { 'x-request-id': 'req_409' },
      },
    })

    expect(forbidden).toMatchObject({
      kind: 'forbidden',
      status: 403,
      requestId: 'req_403',
    })
    expect(notFound).toMatchObject({
      kind: 'not_found',
      status: 404,
      requestId: 'req_404',
    })
    expect(conflict).toMatchObject({
      kind: 'conflict',
      status: 409,
      requestId: 'req_409',
    })
  })

  it('maps timeout network error', () => {
    const error = {
      isAxiosError: true,
      code: 'ECONNABORTED',
      message: 'timeout',
    }

    expect(mapApiError(error)).toMatchObject({
      kind: 'timeout',
    })
    expect(mapApiError(error)).not.toHaveProperty('message')
  })

  it.each([
    ['ERR_NETWORK', 'password', 'CreateSecret1', 'network'],
    ['ECONNABORTED', 'new_password', 'ReplaceSecret1', 'timeout'],
  ] as const)('drops every Axios request carrier for %s errors', (code, field, secret, kind) => {
    const mapped = mapApiError(passwordBearingTransportError(code, field, secret))
    const serialized = JSON.stringify(mapped)

    expect(mapped.kind).toBe(kind)
    expect(mapped).not.toHaveProperty('details')
    expect(serialized).not.toContain(secret)
    expect(serialized).not.toContain(field)
    expect(serialized).not.toContain('config')
    expect(serialized).not.toContain('requestBody')
  })

  it('preserves safe compatibility fields for an unknown HTTP status without retaining the response body', () => {
    const headers = new AxiosHeaders({ 'x-request-id': 'safe-unknown-request' })
    const mapped = mapApiError({
      isAxiosError: true,
      message: 'Request failed',
      response: {
        status: 418,
        data: { detail: [], diagnostic: 'must-not-be-retained' },
        headers,
      },
    })

    expect(mapped).toEqual({
      kind: 'unknown',
      status: 418,
      requestId: 'safe-unknown-request',
    })
    expect(JSON.stringify(mapped)).not.toContain('diagnostic')
  })

  it.each([
    { detail: ['array detail'] },
    { detail: [null, { msg: 'validation detail' }] },
    { error: { description: 'nested error detail' } },
  ])('drops untrusted message extraction while retaining the local kind for %o', (data) => {
    const mapped = mapApiError({
      isAxiosError: true,
      message: 'Request failed',
      response: { status: 400, data, headers: {} },
    })

    expect(mapped).toEqual({ kind: 'validation', status: 400 })
    expect(mapped).not.toHaveProperty('details')
  })

  it('maps non-axios error to unknown', () => {
    expect(mapApiError(new Error('boom'))).toEqual({ kind: 'unknown' })
  })

  it.each([
    [400, 'validation'],
    [401, 'unauthorized'],
    [403, 'forbidden'],
    [404, 'not_found'],
    [409, 'conflict'],
    [422, 'validation'],
    [423, 'locked'],
    [500, 'server'],
    [418, 'unknown'],
  ] as const)('returns only closed safe fields for hostile HTTP %s', (status, kind) => {
    const sentinel = `SENTINEL_${status}`
    const mapped = mapApiError({
      isAxiosError: true,
      message: sentinel,
      config: { data: sentinel, body: sentinel, headers: { secret: sentinel } },
      request: { body: sentinel },
      response: {
        status,
        data: {
          code: status === 409 ? 'idempotency_key_conflict' : sentinel,
          message: sentinel,
          description: sentinel,
          detail: [sentinel, { msg: sentinel }],
          status: { description: sentinel },
          error: { description: sentinel },
          correlation_id: sentinel,
        },
        headers: {
          'x-request-id': status === 409 ? 'req-safe_409' : `${sentinel}\ninvalid`,
          'x-correlation-id': sentinel,
        },
      },
    })

    expect(mapped.kind).toBe(kind)
    expect(mapped.status).toBe(status)
    expect(Object.keys(mapped).sort()).toEqual(
      status === 409 ? ['code', 'kind', 'requestId', 'status'] : ['kind', 'status'],
    )
    expect(JSON.stringify(mapped)).not.toContain(sentinel)
  })

  it('retains only approved codes and a bounded request id from x-request-id', () => {
    const approved = mapApiError({
      isAxiosError: true,
      message: 'hostile',
      response: {
        status: 409,
        data: { code: 'client_invalid_status_transition', correlation_id: 'body-only' },
        headers: { 'x-request-id': 'req-safe_ABC-123' },
      },
    })
    const unknown = mapApiError({
      isAxiosError: true,
      message: 'hostile',
      response: {
        status: 400,
        data: { code: 'unknown_secret_code' },
        headers: { 'x-request-id': 'x'.repeat(129) },
      },
    })

    expect(approved).toEqual({
      kind: 'conflict',
      status: 409,
      code: 'client_invalid_status_transition',
      requestId: 'req-safe_ABC-123',
    })
    expect(unknown).toEqual({ kind: 'validation', status: 400 })
  })

  it.each([
    [100, 100],
    [200, 200],
    [599, 599],
    [Number.NaN, undefined],
    [Number.POSITIVE_INFINITY, undefined],
    [Number.NEGATIVE_INFINITY, undefined],
    [99, undefined],
    [600, undefined],
    [418.5, undefined],
    ['500', undefined],
    [null, undefined],
  ] as const)('accepts only finite integer HTTP statuses: %s', (status, expected) => {
    const mapped = mapApiError({
      isAxiosError: true,
      response: {
        status,
        data: { code: 'validation_error' },
        headers: { 'x-request-id': 'req-safe-status' },
      },
    })

    expect(mapped.kind).toBe(expected === 599 ? 'server' : 'unknown')
    if (expected === undefined) expect(mapped).not.toHaveProperty('status')
    else expect(mapped.status).toBe(expected)
    expect(mapped.code).toBe('validation_error')
    expect(mapped.requestId).toBe('req-safe-status')
  })

  it('does not let a backend payload spoof a frontend-local error code', () => {
    expect(mapApiError({
      isAxiosError: true,
      response: {
        status: 500,
        data: { code: 'api_response_contract_invalid' },
        headers: {},
      },
    })).toEqual({ kind: 'server', status: 500 })
  })
})
