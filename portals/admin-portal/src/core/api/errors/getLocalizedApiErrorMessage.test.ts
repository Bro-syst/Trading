import { describe, expect, it } from 'vitest'
import { getLocalizedApiErrorMessage } from '@/core/api/errors/getLocalizedApiErrorMessage'
import { APPROVED_API_ERROR_CODES } from '@/core/api/errors/ApiError'
import { messages } from '@/core/i18n/messages'

const t = (key: string) => messages.en[key] ?? key

describe('getLocalizedApiErrorMessage', () => {
  it('uses approved code, then kind, then local fallback without reading a hostile message', () => {
    const hostile = 'LOCALIZATION_SENTINEL_SECRET'

    expect(getLocalizedApiErrorMessage({
      kind: 'conflict',
      code: 'idempotency_key_conflict',
      message: hostile,
    }, t, 'local fallback')).toBe(
      'This creation attempt conflicts with an earlier request. Review the form and submit a new intent.',
    )
    expect(getLocalizedApiErrorMessage({ kind: 'network', message: hostile }, t, 'local fallback')).toBe(
      'Network error. Check the connection to the server.',
    )
    expect(getLocalizedApiErrorMessage({ kind: 'not-a-kind', code: 'unknown_code', message: hostile }, t, 'local fallback'))
      .toBe('local fallback')
  })

  it('backs every canonical approved code with a localized registry entry', () => {
    for (const code of APPROVED_API_ERROR_CODES) {
      for (const locale of ['en', 'es', 'ru', 'zh'] as const) {
        expect(messages[locale][`errors.backend.${code}`], `${locale}:${code}`).toBeTruthy()
      }
    }
  })
})
