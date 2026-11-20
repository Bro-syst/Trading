import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('@/core/api/apiClient', () => ({
  apiClient: {
    post: vi.fn(),
    get: vi.fn(),
    delete: vi.fn(),
  },
}))

import { apiClient } from '@/core/api/apiClient'
import { authService } from '@/core/auth/authService'
import { getStorageKey } from '@/shared/storage/storageKeys'

const postMock = apiClient.post as unknown as ReturnType<typeof vi.fn>
const getMock = apiClient.get as unknown as ReturnType<typeof vi.fn>
const deleteMock = apiClient.delete as unknown as ReturnType<typeof vi.fn>

const authContextPayload = {
  admin: {
    user_id: 'admin_123',
    email: 'admin@example.test',
    display_name: 'Admin',
    tenant_id: 'tenant_123',
    role: 'platform_admin',
    permissions: ['admin:read'],
    auth_state: 'authenticated',
    last_login_at: '2026-08-29T10:14:00Z',
  },
  auth_state: 'authenticated',
  csrf_cookie_name: 'otc_admin_csrf',
}

describe('authService', () => {
  beforeEach(() => {
    window.localStorage.clear()
    postMock.mockReset()
    getMock.mockReset()
    deleteMock.mockReset()
  })

  it('reads current admin from the /users/me contract', async () => {
    getMock.mockResolvedValue({ data: authContextPayload })

    const session = await authService.getCurrentAdminUser()

    expect(getMock).toHaveBeenCalledWith('/api/admin/v1/users/me')
    expect(session).toMatchObject({
      adminUser: {
        id: 'admin_123',
        email: 'admin@example.test',
        role: 'platform_admin',
        permissions: ['admin:read'],
        lastLoginAt: '2026-08-29T10:14:00Z',
      },
      authState: {
        authenticated: true,
        verificationRequired: false,
        criticalActionsAllowed: true,
      },
    })
  })

  it('refreshes session from the admin auth envelope', async () => {
    postMock.mockResolvedValue({ data: authContextPayload })

    const session = await authService.refresh()

    expect(postMock).toHaveBeenCalledWith('/api/admin/v1/auth/refresh', {})
    expect(getMock).not.toHaveBeenCalled()
    expect(session.adminUser.email).toBe('admin@example.test')
  })

  it('logs in through the admin portal auth endpoint', async () => {
    postMock.mockResolvedValue({ data: authContextPayload })

    const session = await authService.login('  admin@example.test  ', 'Secret123!')

    expect(postMock).toHaveBeenCalledWith('/api/admin/v1/auth/login', {
      email: 'admin@example.test',
      password: 'Secret123!',
    })
    expect(session).toMatchObject({
      kind: 'authenticated',
      adminUser: { email: 'admin@example.test' },
    })
    expect(authService.getLastLoginEmail()).toBe('admin@example.test')
  })

  it('maps the Admin TOTP-required login without accepting an authenticated session', async () => {
    postMock.mockResolvedValue({
      data: {
        auth_state: 'totp_required',
        challenge_token: 'opaque-admin-challenge-token',
        expires_at: '2030-01-01T00:00:00Z',
      },
    })

    const result = await authService.login('  admin@example.test  ', 'Secret123!')

    expect(result).toEqual({
      kind: 'totp_required',
      challengeToken: 'opaque-admin-challenge-token',
      expiresAt: '2030-01-01T00:00:00Z',
    })
    expect(authService.getLastLoginEmail()).toBe('admin@example.test')
  })

  it('verifies the Admin TOTP challenge through the dedicated endpoint', async () => {
    postMock.mockResolvedValue({ data: authContextPayload })

    const session = await authService.verifyTotp(
      'opaque-admin-challenge-token',
      '123456',
    )

    expect(postMock).toHaveBeenCalledWith('/api/admin/v1/auth/totp/verify', {
      challenge_token: 'opaque-admin-challenge-token',
      code: '123456',
    })
    expect(session.adminUser.email).toBe('admin@example.test')
  })

  it('fails closed on malformed TOTP challenge responses', async () => {
    postMock.mockResolvedValue({
      data: {
        auth_state: 'totp_required',
        challenge_token: 'short',
        expires_at: 'not-a-timestamp',
      },
      status: 200,
      headers: { 'x-request-id': 'req-admin-totp-contract' },
    })

    await expect(
      authService.login('admin@example.test', 'Secret123!'),
    ).rejects.toMatchObject({
      kind: 'unknown',
      status: 200,
      code: 'api_response_contract_invalid',
      requestId: 'req-admin-totp-contract',
    })
  })

  it('logs out through the new endpoint', async () => {
    window.localStorage.setItem(getStorageKey('last_login_email'), 'admin@example.test')
    postMock.mockResolvedValue({ data: { status: 'logged_out', revoked_sessions: 1 } })

    await authService.logout()

    expect(postMock).toHaveBeenCalledWith('/api/admin/v1/auth/logout', {})
    expect(authService.getLastLoginEmail()).toBe('admin@example.test')
  })

  it('loads active sessions for the current admin user', async () => {
    const signal = new AbortController().signal
    getMock.mockResolvedValue({
      data: {
        sessions: [
          {
            id: '11111111-1111-1111-1111-111111111111',
            issued_at: '2026-03-26T09:00:00Z',
            last_seen_at: '2026-03-26T10:00:00Z',
            expires_at: '2026-03-27T09:00:00Z',
            idle_expires_at: '2026-03-26T11:00:00Z',
            status: 'active',
            current: true,
            revoked_at: null,
          },
        ],
      },
    })

    const sessions = await authService.listSessions(signal)

    expect(getMock).toHaveBeenCalledWith('/api/admin/v1/auth/sessions', { signal })
    expect(sessions).toEqual([
      {
        id: '11111111-1111-1111-1111-111111111111',
        createdAt: '2026-03-26T09:00:00Z',
        lastSeenAt: '2026-03-26T10:00:00Z',
        expiresAt: '2026-03-27T09:00:00Z',
        idleExpiresAt: '2026-03-26T11:00:00Z',
        ipAddress: null,
        userAgent: null,
        current: true,
      },
    ])
  })

  it('logs out all sessions through the auth contract', async () => {
    postMock.mockResolvedValue({ data: { status: 'logged_out', revoked_sessions: 2 } })

    const loggedOut = await authService.logoutAll()

    expect(postMock).toHaveBeenCalledWith('/api/admin/v1/auth/logout-all', {})
    expect(loggedOut).toBe(true)
  })

  it('revokes one active session of the current admin user', async () => {
    deleteMock.mockResolvedValue({
      data: {
        status: 'revoked',
        revoked_sessions: 1,
      },
    })

    const result = await authService.revokeSession('11111111-1111-1111-1111-111111111111')

    expect(deleteMock).toHaveBeenCalledWith(
      '/api/admin/v1/auth/sessions/11111111-1111-1111-1111-111111111111',
    )
    expect(result).toEqual({
      sessionId: '11111111-1111-1111-1111-111111111111',
      revoked: true,
      current: false,
    })
  })

  it('confirms first password setup with the capability only in the JSON body', async () => {
    postMock.mockResolvedValue({ data: { status: 'password_setup_completed' } })

    await expect(authService.confirmPasswordSetup('setup-token', 'StrongPassword123!')).resolves.toBe(true)

    expect(postMock).toHaveBeenCalledWith('/api/admin/v1/auth/password-setup/confirm', {
      token: 'setup-token',
      new_password: 'StrongPassword123!',
    })
    expect(String(postMock.mock.calls[postMock.mock.calls.length - 1]?.[0])).not.toContain('setup-token')
  })

  it('requests password reset without locale code', async () => {
    postMock.mockResolvedValue({ data: { status: 'password_reset_requested' } })

    await expect(authService.requestPasswordReset('  admin@example.test  ', 'ru')).resolves.toBe(true)

    expect(postMock).toHaveBeenCalledWith('/api/admin/v1/auth/password-reset/request', {
      email: 'admin@example.test',
    })
  })

  it('confirms password reset with the capability only in the JSON body', async () => {
    postMock.mockResolvedValue({ data: { status: 'password_reset_completed', revoked_sessions: 2 } })

    await expect(authService.confirmPasswordReset('reset-token', 'StrongPassword123!')).resolves.toEqual({
      passwordReset: true,
      sessionsRevoked: true,
    })

    expect(postMock).toHaveBeenCalledWith('/api/admin/v1/auth/password-reset/confirm', {
      token: 'reset-token',
      new_password: 'StrongPassword123!',
    })
    expect(String(postMock.mock.calls[postMock.mock.calls.length - 1]?.[0])).not.toContain('reset-token')
  })

  it('projects malformed successful responses for auth decoders without native Error carriers', async () => {
    const response = (data: unknown) => ({
      data,
      status: 200,
      headers: { 'x-request-id': 'req-auth-contract' },
    })
    const expected = {
      kind: 'unknown',
      status: 200,
      code: 'api_response_contract_invalid',
      requestId: 'req-auth-contract',
    }
    const probes = [
      async () => {
        getMock.mockResolvedValueOnce(response({ admin: { user_id: '', email: 'admin@example.test', role: 'platform_admin' } }))
        return authService.getCurrentAdminUser()
      },
      async () => {
        postMock.mockResolvedValueOnce(response({ admin: { user_id: '', email: 'admin@example.test', role: 'platform_admin' } }))
        return authService.refresh()
      },
      async () => {
        postMock.mockResolvedValueOnce(response({ admin: { user_id: '', email: 'admin@example.test', role: 'platform_admin' } }))
        return authService.login('admin@example.test', 'AUTH_DECODER_SENTINEL_SECRET')
      },
      async () => {
        postMock.mockResolvedValueOnce(response({ admin: { user_id: '', email: 'admin@example.test', role: 'platform_admin' } }))
        return authService.verifyTotp(
          'opaque-admin-challenge-token',
          'AUTH_DECODER_SENTINEL_SECRET',
        )
      },
      async () => {
        getMock.mockResolvedValueOnce(response({ sessions: [{ id: '', issued_at: '2026-03-26T09:00:00Z', last_seen_at: '2026-03-26T10:00:00Z', expires_at: '2026-03-27T09:00:00Z', idle_expires_at: '2026-03-26T11:00:00Z' }] }))
        return authService.listSessions()
      },
      async () => {
        deleteMock.mockResolvedValueOnce(response({
          status: 'revoked',
          revoked_sessions: Symbol('AUTH_DECODER_SENTINEL_SECRET'),
        }))
        return authService.revokeSession('session-contract-probe')
      },
      async () => {
        postMock.mockResolvedValueOnce(response({
          status: 'password_reset_completed',
          revoked_sessions: Symbol('AUTH_DECODER_SENTINEL_SECRET'),
        }))
        return authService.confirmPasswordReset('reset-token', 'AUTH_DECODER_SENTINEL_SECRET')
      },
    ]

    for (const probe of probes) {
      const rejection = await probe().catch((error) => error)
      expect(rejection).toEqual(expected)
      expect(Reflect.ownKeys(rejection).sort()).toEqual(['code', 'kind', 'requestId', 'status'])
      expect(rejection).not.toHaveProperty('message')
      expect(rejection).not.toHaveProperty('stack')
      expect(rejection).not.toHaveProperty('cause')
      expect(JSON.stringify(rejection)).not.toContain('AUTH_DECODER_SENTINEL_SECRET')
    }
  })
})
