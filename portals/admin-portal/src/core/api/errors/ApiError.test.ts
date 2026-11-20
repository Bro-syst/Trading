import { describe, expect, it } from 'vitest'
import * as apiErrorModule from '@/core/api/errors/ApiError'
import { projectApiError } from '@/core/api/errors/ApiError'

const validStatusCases = [100, 200, 599] as const
const invalidStatusCases = [Number.NaN, Number.POSITIVE_INFINITY, Number.NEGATIVE_INFINITY, 99, 600, 418.5, '500', null] as const

describe('ApiError status contract', () => {
  it('accepts only finite integer HTTP statuses in the shared reader and projector', () => {
    const readValidHttpStatus = (apiErrorModule as typeof apiErrorModule & {
      readValidHttpStatus?: (value: unknown) => number | undefined
    }).readValidHttpStatus

    expect(readValidHttpStatus).toBeTypeOf('function')
    for (const status of validStatusCases) {
      expect(readValidHttpStatus?.(status)).toBe(status)
      expect(projectApiError({ kind: 'unknown', status })).toEqual({ kind: 'unknown', status })
    }
    for (const status of invalidStatusCases) {
      expect(readValidHttpStatus?.(status)).toBeUndefined()
      expect(projectApiError({ kind: 'server', status })).toEqual({ kind: 'server' })
    }
  })
})
