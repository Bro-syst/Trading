import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('@/core/api/apiClient', () => ({
  apiClient: {
    get: vi.fn(),
    post: vi.fn(),
  },
}))

import { apiClient } from '@/core/api/apiClient'
import {
  beginAdminTotpEnrollment,
  confirmAdminTotpEnrollment,
  disableAdminTotp,
  getAdminTotpState,
  isAdminAccountLockedError,
  isCsrfOrSameOriginError,
  readApiErrorMessage,
} from '@/modules/AdminSecurity/api/adminSecurityApi'
import { messages } from '@/core/i18n/messages'

const getMock = apiClient.get as unknown as ReturnType<typeof vi.fn>
const postMock = apiClient.post as unknown as ReturnType<typeof vi.fn>

describe('adminSecurityApi', () => {
  beforeEach(() => {
    getMock.mockReset()
    postMock.mockReset()
  })

  it('maps current admin TOTP state', async () => {
    const signal = new AbortController().signal
    getMock.mockResolvedValue({
      data: {
        status: 'pending',
        enrollment_id: 'enrollment_123',
        expires_at: '2026-05-04T12:15:00Z',
        issuer: 'Admin Portal',
        account_label: 'admin@example.test',
      },
    })

    await expect(getAdminTotpState(signal)).resolves.toEqual({
      enabled: false,
      pendingEnrollment: true,
    })

    expect(getMock).toHaveBeenCalledWith('/api/admin/v1/auth/totp', { signal })
  })

  it('maps TOTP enrollment payload', async () => {
    postMock.mockResolvedValue({
      data: {
        status: 'pending',
        enrollment_id: 'enrollment_123',
        expires_at: '2026-05-04T12:15:00Z',
        issuer: 'Admin Portal',
        account_label: 'admin@example.test',
        otpauth_uri: 'otpauth://totp/example',
        manual_setup_key: 'JBSWY3DPEHPK3PXP',
      },
    })

    await expect(beginAdminTotpEnrollment()).resolves.toEqual({
      totp: {
        enabled: false,
        pendingEnrollment: true,
      },
      enrollment: {
        enrollmentId: 'enrollment_123',
        otpauthUri: 'otpauth://totp/example',
        manualEntryKey: 'JBSWY3DPEHPK3PXP',
        issuer: 'Admin Portal',
        accountLabel: 'admin@example.test',
        expiresAt: '2026-05-04T12:15:00Z',
      },
    })
  })

  it('maps TOTP confirm payload', async () => {
    postMock.mockResolvedValue({
      data: {
        status: 'enabled',
        enrollment_id: null,
        expires_at: null,
        issuer: 'Admin Portal',
        account_label: 'admin@example.test',
      },
    })

    await expect(confirmAdminTotpEnrollment('enrollment_123', '123456')).resolves.toEqual({
      confirmed: true,
      totp: {
        enabled: true,
        pendingEnrollment: false,
      },
    })

    expect(postMock).toHaveBeenCalledWith('/api/admin/v1/auth/totp/confirm', {
      enrollment_id: 'enrollment_123',
      code: '123456',
    })
  })

  it('maps TOTP disable payload', async () => {
    postMock.mockResolvedValue({
      data: {
        status: 'disabled',
        enrollment_id: null,
        expires_at: null,
        issuer: null,
        account_label: null,
      },
    })

    await expect(disableAdminTotp('654321')).resolves.toEqual({
      disabled: true,
      totp: {
        enabled: false,
        pendingEnrollment: false,
      },
    })

    expect(postMock).toHaveBeenCalledWith('/api/admin/v1/auth/totp/disable', {
      code: '654321',
    })
  })

  it('localizes approved TOTP errors without trusting a hostile message', () => {
    const t = (key: string) => messages.en[key] ?? key
    expect(readApiErrorMessage({
      kind: 'validation',
      code: 'totp_code_invalid',
      message: 'TOTP_SENTINEL_SECRET',
    }, 'fallback', t)).toBe('The authenticator code is invalid.')
  })

  it('projects malformed successful responses for every TOTP decoder without native Error carriers', async () => {
    const response = (data: unknown) => ({
      data,
      status: 200,
      headers: { 'x-request-id': 'req-totp-contract' },
    })
    getMock.mockResolvedValueOnce(response({ status: 'TOTP_DECODER_SENTINEL_SECRET' }))
    postMock
      .mockResolvedValueOnce(response({ status: 'pending', enrollment_id: '', otpauth_uri: '', manual_setup_key: '', issuer: '', account_label: '' }))
      .mockResolvedValueOnce(response({ status: 'TOTP_DECODER_SENTINEL_SECRET' }))
      .mockResolvedValueOnce(response({ status: 'TOTP_DECODER_SENTINEL_SECRET' }))

    const probes = [
      () => getAdminTotpState(),
      () => beginAdminTotpEnrollment(),
      () => confirmAdminTotpEnrollment('enrollment_123', '123456'),
      () => disableAdminTotp('654321'),
    ]
    for (const probe of probes) {
      const rejection = await probe().catch((error) => error)
      expect(rejection).toEqual({
        kind: 'unknown',
        status: 200,
        code: 'api_response_contract_invalid',
        requestId: 'req-totp-contract',
      })
      expect(Reflect.ownKeys(rejection).sort()).toEqual(['code', 'kind', 'requestId', 'status'])
      expect(rejection).not.toHaveProperty('message')
      expect(rejection).not.toHaveProperty('stack')
      expect(rejection).not.toHaveProperty('cause')
      expect(JSON.stringify(rejection)).not.toContain('TOTP_DECODER_SENTINEL_SECRET')
    }
  })

  it('keeps security error classification on approved projected codes only', () => {
    expect(isAdminAccountLockedError({ kind: 'locked', code: 'account_locked' })).toBe(true)
    expect(isAdminAccountLockedError({ kind: 'locked', code: 'hostile' })).toBe(false)
    expect(isCsrfOrSameOriginError({ kind: 'forbidden', code: 'csrf_failed' })).toBe(true)
    expect(isCsrfOrSameOriginError(new Error('csrf_failed'))).toBe(false)
  })

  it('projects an enrollment response with the wrong status before it escapes the adapter', async () => {
    postMock.mockResolvedValue({
      data: { status: 'enabled' },
      status: 200,
      headers: { 'x-request-id': 'req-wrong-enrollment' },
    })
    await expect(beginAdminTotpEnrollment()).rejects.toEqual({
      kind: 'unknown',
      status: 200,
      code: 'api_response_contract_invalid',
      requestId: 'req-wrong-enrollment',
    })
  })

})
