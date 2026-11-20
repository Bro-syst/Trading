import { act, renderHook, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { I18nProvider } from '@/core/i18n/I18nProvider'
import { createPortalQueryClient } from '@/core/query/createPortalQueryClient'

const getAdminTotpStateMock = vi.fn()
const beginAdminTotpEnrollmentMock = vi.fn()
const confirmAdminTotpEnrollmentMock = vi.fn()
const disableAdminTotpMock = vi.fn()

vi.mock('@/modules/AdminSecurity/api/adminSecurityApi', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/modules/AdminSecurity/api/adminSecurityApi')>()
  return {
    ...actual,
    getAdminTotpState: (...args: unknown[]) => getAdminTotpStateMock(...args),
    beginAdminTotpEnrollment: (...args: unknown[]) => beginAdminTotpEnrollmentMock(...args),
    confirmAdminTotpEnrollment: (...args: unknown[]) => confirmAdminTotpEnrollmentMock(...args),
    disableAdminTotp: (...args: unknown[]) => disableAdminTotpMock(...args),
  }
})

import { useAdminTotpManager } from '@/modules/AdminSecurity/model/useAdminTotpManager'

const wrapper = ({ children }: { children: ReactNode }) => (
  <QueryClientProvider client={createPortalQueryClient()}>
    <I18nProvider>{children}</I18nProvider>
  </QueryClientProvider>
)

function hostileError(sentinel: string) {
  const error = { kind: 'unknown', code: 'api_response_contract_invalid', requestId: 'req-totp-state' } as Record<PropertyKey, unknown>
  Object.defineProperty(error, 'message', { value: sentinel, enumerable: false })
  Object.defineProperty(error, 'cause', { value: { sentinel }, enumerable: false })
  error[Symbol('hostile')] = sentinel
  return error
}

describe('useAdminTotpManager safe error state', () => {
  beforeEach(() => {
    getAdminTotpStateMock.mockReset()
    beginAdminTotpEnrollmentMock.mockReset()
    confirmAdminTotpEnrollmentMock.mockReset()
    disableAdminTotpMock.mockReset()
  })

  it('projects malformed successful response before retaining the load cause', async () => {
    const sentinel = 'TOTP_MANAGER_LOAD_SENTINEL_SECRET'
    getAdminTotpStateMock.mockRejectedValue(hostileError(sentinel))

    const { result } = renderHook(() => useAdminTotpManager(), { wrapper })
    await waitFor(() => expect(result.current.status).toBe('error'))

    expect(result.current.loadErrorCause).toEqual({
      kind: 'unknown',
      code: 'api_response_contract_invalid',
      requestId: 'req-totp-state',
    })
    expect(Reflect.ownKeys(result.current.loadErrorCause as object).sort()).toEqual(['code', 'kind', 'requestId'])
    expect(JSON.stringify(result.current.loadErrorCause)).not.toContain(sentinel)
  })

  it('projects a local native confirm failure before retaining the action cause', async () => {
    getAdminTotpStateMock.mockResolvedValue({ enabled: false, pendingEnrollment: false })
    const { result } = renderHook(() => useAdminTotpManager(), { wrapper })
    await waitFor(() => expect(result.current.status).toBe('ready'))

    await act(async () => {
      await result.current.confirmEnrollment('123456')
    })

    expect(result.current.actionErrorCause).toEqual({ kind: 'unknown' })
    expect(Reflect.ownKeys(result.current.actionErrorCause as object)).toEqual(['kind'])
    expect(result.current.actionErrorCause).not.toBeInstanceOf(Error)
  })

  it('projects enrollment decoder failure before retaining the action cause', async () => {
    const sentinel = 'TOTP_MANAGER_ENROLL_SENTINEL_SECRET'
    getAdminTotpStateMock.mockResolvedValue({ enabled: false, pendingEnrollment: false })
    beginAdminTotpEnrollmentMock.mockRejectedValue(hostileError(sentinel))
    const { result } = renderHook(() => useAdminTotpManager(), { wrapper })
    await waitFor(() => expect(result.current.status).toBe('ready'))

    await act(async () => {
      await result.current.beginEnrollment()
    })

    expect(result.current.actionErrorCause).toEqual({
      kind: 'unknown',
      code: 'api_response_contract_invalid',
      requestId: 'req-totp-state',
    })
    expect(JSON.stringify(result.current.actionErrorCause)).not.toContain(sentinel)
  })

  it('projects confirm decoder failure after a real enrollment state transition', async () => {
    const sentinel = 'TOTP_MANAGER_CONFIRM_SENTINEL_SECRET'
    getAdminTotpStateMock.mockResolvedValue({ enabled: false, pendingEnrollment: false })
    beginAdminTotpEnrollmentMock.mockResolvedValue({
      totp: { enabled: false, pendingEnrollment: true },
      enrollment: {
        enrollmentId: 'enrollment_123',
        otpauthUri: 'otpauth://totp/example',
        manualEntryKey: 'SAFEKEY',
        issuer: 'Admin Portal',
        accountLabel: 'admin@example.test',
        expiresAt: null,
      },
    })
    confirmAdminTotpEnrollmentMock.mockRejectedValue(hostileError(sentinel))
    const { result } = renderHook(() => useAdminTotpManager(), { wrapper })
    await waitFor(() => expect(result.current.status).toBe('ready'))
    await act(async () => {
      await result.current.beginEnrollment()
    })

    await act(async () => {
      await result.current.confirmEnrollment('123456')
    })

    expect(confirmAdminTotpEnrollmentMock).toHaveBeenCalledWith('enrollment_123', '123456')
    expect(result.current.actionErrorCause).toEqual({
      kind: 'unknown',
      code: 'api_response_contract_invalid',
      requestId: 'req-totp-state',
    })
    expect(JSON.stringify(result.current.actionErrorCause)).not.toContain(sentinel)
  })

  it('projects disable decoder failure before retaining the action cause', async () => {
    const sentinel = 'TOTP_MANAGER_DISABLE_SENTINEL_SECRET'
    getAdminTotpStateMock.mockResolvedValue({ enabled: true, pendingEnrollment: false })
    disableAdminTotpMock.mockRejectedValue(hostileError(sentinel))
    const { result } = renderHook(() => useAdminTotpManager(), { wrapper })
    await waitFor(() => expect(result.current.status).toBe('ready'))

    await act(async () => {
      await result.current.disableTotp('654321')
    })

    expect(result.current.actionErrorCause).toEqual({
      kind: 'unknown',
      code: 'api_response_contract_invalid',
      requestId: 'req-totp-state',
    })
    expect(JSON.stringify(result.current.actionErrorCause)).not.toContain(sentinel)
  })
})
