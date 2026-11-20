import { describe, expect, it } from 'vitest'
import { decodeApiResponse } from '@/core/api/errors/decodeApiResponse'

function hostileDecoderError(sentinel: string) {
  const error = Object.create({ inherited: sentinel }) as Record<PropertyKey, unknown>
  Object.defineProperty(error, 'message', { value: sentinel, enumerable: false })
  Object.defineProperty(error, 'stack', { value: sentinel, enumerable: false })
  Object.defineProperty(error, 'cause', { value: { nested: sentinel }, enumerable: false })
  error.issues = [{ received: sentinel, message: sentinel }]
  error[Symbol('hostile')] = sentinel
  return error
}

describe('decodeApiResponse', () => {
  it('projects malformed successful response decoder failures without own, inherited, non-enumerable or symbol carriers', () => {
    const sentinel = 'SUCCESS_DECODER_SENTINEL_SECRET'
    const response = {
      data: { status: sentinel },
      status: 201,
      headers: {
        'x-request-id': 'req-success-contract',
        'x-correlation-id': sentinel,
      },
    }

    let rejection: unknown
    try {
      decodeApiResponse(response, () => {
        throw hostileDecoderError(sentinel)
      })
    } catch (error) {
      rejection = error
    }

    expect(rejection).toEqual({
      kind: 'unknown',
      status: 201,
      code: 'api_response_contract_invalid',
      requestId: 'req-success-contract',
    })
    expect(Reflect.ownKeys(rejection as object).sort()).toEqual(['code', 'kind', 'requestId', 'status'])
    expect(JSON.stringify(rejection)).not.toContain(sentinel)
    expect(rejection).not.toBeInstanceOf(Error)
  })

  it('drops invalid success metadata and never copies a body-only request id', () => {
    let rejection: unknown
    try {
      decodeApiResponse({
        data: { correlation_id: 'body-request-id' },
        status: Number.POSITIVE_INFINITY,
        headers: { 'x-request-id': 'unsafe request id\n' },
      }, () => {
        throw new Error('native decoder detail')
      })
    } catch (error) {
      rejection = error
    }

    expect(rejection).toEqual({ kind: 'unknown', code: 'api_response_contract_invalid' })
  })

  it('returns the decoder result unchanged on success', () => {
    const mapped = { id: 'mapped-result' }
    expect(decodeApiResponse({ data: { id: 'wire-result' }, status: 200, headers: {} }, () => mapped)).toBe(mapped)
  })
})
