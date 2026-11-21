import { apiClient } from './apiClient'
import { CLIENT_API_PREFIX, clientApi } from './clientApi'

const authDto = {
  client_user: {
    user_id: '11111111-1111-4111-8111-111111111111',
    client_account_id: '22222222-2222-4222-8222-222222222222',
    email: 'client@example.test',
    role_code: 'client_admin',
    auth_state: 'authenticated',
  },
  auth_state: 'authenticated',
  csrf_cookie_name: 'custom_client_csrf',
} as const

const response = (data: unknown) => ({ data, status: 200, headers: { 'x-request-id': 'req-1' } })

describe('clientApi contract and mappers', () => {
  test('uses the exact client namespace and maps authenticated login/current/refresh', async () => {
    expect(CLIENT_API_PREFIX).toBe('/api/client/v1')
    const post = vi.spyOn(apiClient, 'post').mockResolvedValue(response(authDto))
    const get = vi.spyOn(apiClient, 'get').mockResolvedValue(response(authDto))

    await expect(clientApi.login(' user@example.test ', 'secret')).resolves.toMatchObject({
      kind: 'authenticated',
      user: { userId: authDto.client_user.user_id, clientAccountId: authDto.client_user.client_account_id },
      csrfCookieName: 'custom_client_csrf',
    })
    await expect(clientApi.current()).resolves.toMatchObject({ kind: 'authenticated' })
    await expect(clientApi.refresh()).resolves.toMatchObject({ kind: 'authenticated' })

    expect(post).toHaveBeenNthCalledWith(
      1,
      '/api/client/v1/auth/login',
      {
        email: 'user@example.test',
        password: 'secret',
      },
      expect.anything(),
    )
    expect(get).toHaveBeenCalledWith('/api/client/v1/users/me')
    expect(post).toHaveBeenNthCalledWith(2, '/api/client/v1/auth/refresh', {}, expect.anything())
  })

  test('maps the TOTP-required login union without authenticated state', async () => {
    vi.spyOn(apiClient, 'post').mockResolvedValue(
      response({
        auth_state: 'totp_required',
        challenge_token: 'challenge-token-opaque',
        expires_at: '2030-01-01T00:00:00Z',
      }),
    )
    await expect(clientApi.login('user@example.test', 'secret')).resolves.toEqual({
      kind: 'totp_required',
      challengeToken: 'challenge-token-opaque',
      expiresAt: '2030-01-01T00:00:00Z',
    })
  })

  test('calls verify/logout/logout-all and validates exact results', async () => {
    const post = vi
      .spyOn(apiClient, 'post')
      .mockResolvedValueOnce(response(authDto))
      .mockResolvedValueOnce(response({ status: 'logged_out' }))
      .mockResolvedValueOnce(response({ status: 'logged_out', revoked_sessions: 3 }))

    await expect(clientApi.verifyTotp('challenge-token-opaque', '123456')).resolves.toMatchObject({
      kind: 'authenticated',
    })
    await expect(clientApi.logout()).resolves.toBeUndefined()
    await expect(clientApi.logoutAll()).resolves.toBe(3)
    expect(post.mock.calls).toEqual([
      [
        '/api/client/v1/auth/totp/verify',
        { challenge_token: 'challenge-token-opaque', code: '123456' },
        { skipAuthRefresh: true },
      ],
      ['/api/client/v1/auth/logout', {}, { skipAuthRefresh: true }],
      ['/api/client/v1/auth/logout-all', {}, { skipAuthRefresh: true }],
    ])
  })

  test('maps sessions and encodes an owned non-current session id', async () => {
    const signal = new AbortController().signal
    const get = vi.spyOn(apiClient, 'get').mockResolvedValue(
      response({
        sessions: [
          {
            id: '33333333-3333-4333-8333-333333333333',
            issued_at: '2029-01-01T00:00:00Z',
            last_seen_at: '2029-01-01T01:00:00Z',
            expires_at: '2030-01-01T00:00:00Z',
            idle_expires_at: '2029-01-01T02:00:00Z',
            current: false,
            status: 'active',
            revoked_at: null,
            revocation_reason: null,
          },
        ],
      }),
    )
    const del = vi.spyOn(apiClient, 'delete').mockResolvedValue(response({ status: 'revoked', revoked_sessions: 1 }))

    await expect(clientApi.sessions(signal)).resolves.toEqual([
      {
        id: '33333333-3333-4333-8333-333333333333',
        issuedAt: '2029-01-01T00:00:00Z',
        lastSeenAt: '2029-01-01T01:00:00Z',
        expiresAt: '2030-01-01T00:00:00Z',
        idleExpiresAt: '2029-01-01T02:00:00Z',
        current: false,
        status: 'active',
        revokedAt: null,
        revocationReason: null,
      },
    ])
    await expect(clientApi.revokeSession('33333333-3333-4333-8333-333333333333')).resolves.toBe(1)
    expect(get).toHaveBeenCalledWith('/api/client/v1/auth/sessions', { signal })
    expect(del).toHaveBeenCalledWith('/api/client/v1/auth/sessions/33333333-3333-4333-8333-333333333333', {
      skipAuthRefresh: true,
    })
  })

  test('uses the three exact password contracts with capabilities only in JSON bodies', async () => {
    const post = vi
      .spyOn(apiClient, 'post')
      .mockResolvedValueOnce(response({ status: 'password_setup_completed' }))
      .mockResolvedValueOnce(response({ status: 'password_reset_requested' }))
      .mockResolvedValueOnce(response({ status: 'password_reset_completed', revoked_sessions: 2 }))
    await expect(clientApi.setupPassword('opaque-setup-token', 'new-password')).resolves.toBeUndefined()
    await expect(clientApi.requestPasswordReset(' client@example.test ')).resolves.toBeUndefined()
    await expect(clientApi.confirmPasswordReset('opaque-reset-token', 'new-password')).resolves.toBe(2)
    expect(post.mock.calls).toEqual([
      [
        '/api/client/v1/auth/password-setup/confirm',
        { token: 'opaque-setup-token', new_password: 'new-password' },
        { skipAuthRefresh: true },
      ],
      ['/api/client/v1/auth/password-reset/request', { email: 'client@example.test' }, { skipAuthRefresh: true }],
      [
        '/api/client/v1/auth/password-reset/confirm',
        { token: 'opaque-reset-token', new_password: 'new-password' },
        { skipAuthRefresh: true },
      ],
    ])
    const requestUrls = post.mock.calls.map(([url]) => String(url)).join(' ')
    expect(requestUrls).not.toContain('opaque-setup-token')
    expect(requestUrls).not.toContain('opaque-reset-token')
  })

  test('enforces all four TOTP state variants and mutation paths', async () => {
    const signal = new AbortController().signal
    const disabled = {
      status: 'disabled',
      enrollment_id: null,
      expires_at: null,
      issuer: null,
      account_label: null,
      otpauth_uri: null,
      manual_setup_key: null,
    }
    const pending = {
      status: 'pending',
      enrollment_id: '44444444-4444-4444-8444-444444444444',
      expires_at: '2030-01-01T00:00:00Z',
      issuer: 'OTC Desk',
      account_label: 'client@example.test',
      otpauth_uri: null,
      manual_setup_key: null,
    }
    const provisioning = { ...pending, otpauth_uri: 'otpauth://totp/Simple', manual_setup_key: 'ABCDEF' }
    const enabled = { ...disabled, status: 'enabled' }
    const get = vi
      .spyOn(apiClient, 'get')
      .mockResolvedValueOnce(response(disabled))
      .mockResolvedValueOnce(response(pending))
    const post = vi
      .spyOn(apiClient, 'post')
      .mockResolvedValueOnce(response(provisioning))
      .mockResolvedValueOnce(response(enabled))
      .mockResolvedValueOnce(response(disabled))

    await expect(clientApi.totpStatus(signal)).resolves.toEqual({ kind: 'disabled' })
    await expect(clientApi.totpStatus()).resolves.toMatchObject({
      kind: 'pending',
      enrollmentId: pending.enrollment_id,
      provisioning: null,
    })
    await expect(clientApi.beginTotpEnrollment()).resolves.toMatchObject({
      kind: 'pending',
      provisioning: { uri: provisioning.otpauth_uri, manualKey: 'ABCDEF' },
    })
    await expect(clientApi.confirmTotpEnrollment(pending.enrollment_id, '123456')).resolves.toEqual({ kind: 'enabled' })
    await expect(clientApi.disableTotp('654321')).resolves.toEqual({ kind: 'disabled' })
    expect(get).toHaveBeenNthCalledWith(1, '/api/client/v1/auth/totp', { signal })
    expect(post.mock.calls).toEqual([
      ['/api/client/v1/auth/totp/enrollment', {}, { skipAuthRefresh: true }],
      [
        '/api/client/v1/auth/totp/confirm',
        { enrollment_id: pending.enrollment_id, code: '123456' },
        { skipAuthRefresh: true },
      ],
      ['/api/client/v1/auth/totp/disable', { code: '654321' }, { skipAuthRefresh: true }],
    ])
  })

  test('fails closed on malformed required fields, enums, nullable and extra TOTP fields', async () => {
    const post = vi.spyOn(apiClient, 'post').mockResolvedValue(response({ ...authDto, auth_state: 'unexpected' }))
    await expect(clientApi.login('a@b.test', 'x')).rejects.toMatchObject({ code: 'api_response_contract_invalid' })
    post.mockResolvedValue(
      response({
        status: 'pending',
        enrollment_id: null,
        expires_at: null,
        issuer: null,
        account_label: null,
        otpauth_uri: 'secret',
        manual_setup_key: 'key',
        extra: true,
      }),
    )
    await expect(clientApi.beginTotpEnrollment()).rejects.toMatchObject({ code: 'api_response_contract_invalid' })
  })
})
