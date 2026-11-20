import { AxiosHeaders } from 'axios'
import { describe, expect, it } from 'vitest'
import { readSafeResponseMetadata } from '@/core/api/errors/safeResponseMetadata'

describe('readSafeResponseMetadata', () => {
  it('retains only valid status and x-request-id from plain or Axios headers', () => {
    expect(readSafeResponseMetadata({
      status: 201,
      headers: { 'X-Request-ID': 'req-plain-safe', 'x-correlation-id': 'ignored' },
    })).toEqual({ status: 201, requestId: 'req-plain-safe' })

    expect(readSafeResponseMetadata({
      status: 599,
      headers: new AxiosHeaders({ 'x-request-id': 'req-axios-safe' }),
    })).toEqual({ status: 599, requestId: 'req-axios-safe' })
  })

  it('drops invalid status, request ids and non-object headers', () => {
    expect(readSafeResponseMetadata({ status: Number.NaN, headers: { 'x-request-id': 'unsafe id\n' } })).toEqual({})
    expect(readSafeResponseMetadata({ status: 600, headers: 'req-body-only' })).toEqual({})
    expect(readSafeResponseMetadata(null)).toEqual({})
  })
})
