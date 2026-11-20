import { describe, expect, it } from 'vitest'
import { readApiErrorSupportDetails } from '@/core/api/errors/readApiErrorSupportDetails'

describe('readApiErrorSupportDetails', () => {
  it('retains only approved codes and validated request ids', () => {
    expect(readApiErrorSupportDetails({
      code: 'client_account_not_found',
      requestId: 'req-safe_123',
      message: 'SUPPORT_SENTINEL_SECRET',
    })).toEqual({ code: 'client_account_not_found', requestId: 'req-safe_123' })

    expect(readApiErrorSupportDetails({
      code: 'SUPPORT_SENTINEL_SECRET',
      requestId: 'SUPPORT SENTINEL SECRET\n',
    })).toBeNull()
  })
})
