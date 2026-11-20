import axios, { AxiosError } from 'axios'
import { describe, expect, it } from 'vitest'
import { setupErrorInterceptor } from '@/core/api/interceptors/errorInterceptor'

function hostileClient(status: number | null, approvedCode?: string, transportCode = 'ERR_NETWORK') {
  const sentinel = `INTERCEPTOR_SECRET_${status ?? transportCode}`
  const client = axios.create({
    adapter: async (config) => {
      const response = status === null
        ? undefined
        : {
            data: {
              code: approvedCode ?? sentinel,
              message: sentinel,
              description: sentinel,
              detail: [sentinel, { msg: sentinel }],
              status: { description: sentinel },
              error: { description: sentinel },
              correlation_id: sentinel,
            },
            status,
            statusText: 'hostile',
            headers: {
              'x-request-id': approvedCode ? 'req-safe_123' : `${sentinel} invalid`,
              'x-correlation-id': sentinel,
            },
            config,
          }
      throw new AxiosError(
        sentinel,
        status === null ? transportCode : 'ERR_BAD_RESPONSE',
        { ...config, data: sentinel, body: sentinel } as typeof config,
        { data: sentinel },
        response,
      )
    },
  })
  setupErrorInterceptor(client)
  return { client, sentinel }
}

describe('errorInterceptor closed projection', () => {
  it.each([
    [null, 'network', 'ERR_NETWORK'],
    [null, 'timeout', 'ECONNABORTED'],
    [400, 'validation', 'ERR_BAD_RESPONSE'],
    [401, 'unauthorized', 'ERR_BAD_RESPONSE'],
    [403, 'forbidden', 'ERR_BAD_RESPONSE'],
    [404, 'not_found', 'ERR_BAD_RESPONSE'],
    [409, 'conflict', 'ERR_BAD_RESPONSE'],
    [422, 'validation', 'ERR_BAD_RESPONSE'],
    [423, 'locked', 'ERR_BAD_RESPONSE'],
    [500, 'server', 'ERR_BAD_RESPONSE'],
    [418, 'unknown', 'ERR_BAD_RESPONSE'],
  ] as const)('rejects hostile %s transport with safe %s projection', async (status, kind, transportCode) => {
    const { client, sentinel } = hostileClient(
      status,
      status === 409 ? 'idempotency_key_conflict' : undefined,
      transportCode,
    )

    const rejection = await client.post('/probe', { password: sentinel }).catch((error) => error)

    expect(rejection.kind).toBe(kind)
    expect(Object.keys(rejection).sort()).toEqual(
      status === null
        ? ['kind']
        : status === 409
          ? ['code', 'kind', 'requestId', 'status']
          : ['kind', 'status'],
    )
    expect(JSON.stringify(rejection)).not.toContain(sentinel)
    expect(rejection).not.toHaveProperty('message')
    expect(rejection).not.toHaveProperty('response')
    expect(rejection).not.toHaveProperty('request')
    expect(rejection).not.toHaveProperty('config')
    expect(rejection).not.toHaveProperty('data')
    expect(rejection).not.toHaveProperty('body')
    expect(rejection).not.toHaveProperty('headers')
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
  ] as const)('accepts only finite integer HTTP statuses through the actual interceptor: %s', async (status, expected) => {
    const client = axios.create({
      adapter: async (config) => {
        throw new AxiosError(
          'INTERCEPTOR_STATUS_SENTINEL',
          'ERR_BAD_RESPONSE',
          config,
          undefined,
          {
            data: { code: 'validation_error', message: 'INTERCEPTOR_STATUS_SENTINEL' },
            status: status as number,
            statusText: 'hostile',
            headers: { 'x-request-id': 'req-safe-status' },
            config,
          },
        )
      },
    })
    setupErrorInterceptor(client)

    const rejection = await client.get('/status-probe').catch((error) => error)
    expect(rejection.kind).toBe(expected === 599 ? 'server' : 'unknown')
    if (expected === undefined) expect(rejection).not.toHaveProperty('status')
    else expect(rejection.status).toBe(expected)
    expect(rejection.code).toBe('validation_error')
    expect(rejection.requestId).toBe('req-safe-status')
  })
})
