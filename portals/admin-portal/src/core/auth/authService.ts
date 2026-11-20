import { apiClient } from '@/core/api/apiClient'
import { decodeApiResponse } from '@/core/api/errors/decodeApiResponse'
import { getLocalizedApiErrorMessage } from '@/core/api/errors/getLocalizedApiErrorMessage'
import { getStorageKey } from '@/shared/storage/storageKeys'

export type AuthAdminUser = {
  id: string
  email: string
  role: string
  status: string
  lastLoginAt: string | null
  roles?: string[]
  permissions?: string[]
}

export type AuthState = {
  authenticated: boolean
  verificationRequired: boolean
  criticalActionsAllowed: boolean
}

export type AuthSession = {
  adminUser: AuthAdminUser
  authState: AuthState
}

export type AdminAuthenticatedLogin = AuthSession & { kind: 'authenticated' }

export type AdminTOTPChallenge = {
  kind: 'totp_required'
  challengeToken: string
  expiresAt: string
}

export type AdminLoginResult = AdminAuthenticatedLogin | AdminTOTPChallenge

export type AdminAuthSessionItem = {
  id: string
  createdAt: string
  lastSeenAt: string | null
  expiresAt: string
  idleExpiresAt: string
  ipAddress: string | null
  userAgent: string | null
  current: boolean
}

export type AdminSessionRevocationResult = {
  sessionId: string
  revoked: boolean
  current: boolean
}

type AdminAuthStatePayload = 'authenticated' | string

type AdminUserPayload = {
  user_id?: string
  email?: string
  display_name?: string | null
  tenant_id?: string | null
  role?: string
  permissions?: string[]
  auth_state?: AdminAuthStatePayload
  last_login_at?: string | null
}

type AuthContextPayload = {
  admin?: AdminUserPayload
  auth_state?: AdminAuthStatePayload
  csrf_cookie_name?: string
}

type AdminTOTPChallengePayload = {
  auth_state?: string
  challenge_token?: string
  expires_at?: string
}

type LogoutResponse = {
  status?: string
  revoked_sessions?: number
}

type PasswordSetupConfirmResponse = {
  status?: string
}

type PasswordResetRequestResponse = {
  status?: string
}

type PasswordResetConfirmResponse = {
  status?: string
  revoked_sessions?: number
}

type AuthSessionPayload = {
  id?: string
  issued_at?: string
  last_seen_at?: string
  expires_at?: string
  idle_expires_at?: string
  current?: boolean
  status?: string
  revoked_at?: string | null
}

type AuthSessionsResponse = {
  sessions?: AuthSessionPayload[]
}

type AuthSessionRevocationResponse = {
  status?: string
  revoked_sessions?: number
}

const AUTH_PREFIX = '/api/admin/v1/auth'
const USERS_PREFIX = '/api/admin/v1/users'
const LAST_LOGIN_EMAIL_STORAGE_KEY = getStorageKey('last_login_email')

function normalizeEmail(email: string) {
  return email.trim()
}

function getStoredLastLoginEmail() {
  try {
    return window.localStorage.getItem(LAST_LOGIN_EMAIL_STORAGE_KEY)?.trim() || ''
  } catch {
    return ''
  }
}

function setStoredLastLoginEmail(email: string) {
  try {
    window.localStorage.setItem(LAST_LOGIN_EMAIL_STORAGE_KEY, email)
  } catch {
    return
  }
}

function mapAuthState(payload?: AdminAuthStatePayload): AuthState {
  const authenticated = payload === 'authenticated'
  return {
    authenticated,
    verificationRequired: false,
    criticalActionsAllowed: authenticated,
  }
}

function mapSession(payload: AuthContextPayload | undefined): AuthSession {
  const admin = payload?.admin
  if (!admin?.user_id || !admin.email || !admin.role) {
    throw new Error('Invalid auth response')
  }

  const authState = mapAuthState(payload?.auth_state ?? admin.auth_state)
  return {
    adminUser: {
      id: String(admin.user_id),
      email: String(admin.email),
      role: String(admin.role),
      status: authState.authenticated ? 'active' : String(admin.auth_state ?? payload?.auth_state ?? 'inactive'),
      lastLoginAt: readOptionalTimestamp(admin.last_login_at, 'last_login_at'),
      roles: [String(admin.role)],
      permissions: Array.isArray(admin.permissions) ? admin.permissions.filter((item): item is string => typeof item === 'string') : [],
    },
    authState,
  }
}

function mapLoginResult(
  payload: AuthContextPayload | AdminTOTPChallengePayload | undefined,
): AdminLoginResult {
  if (payload?.auth_state === 'totp_required') {
    const challenge = payload as AdminTOTPChallengePayload
    const challengeToken = readRequiredString(challenge.challenge_token, 'challenge_token')
    const expiresAt = readRequiredString(challenge.expires_at, 'expires_at')
    if (challengeToken.length < 16 || !Number.isFinite(Date.parse(expiresAt))) {
      throw new Error('Invalid auth response: TOTP challenge')
    }
    return {
      kind: 'totp_required',
      challengeToken,
      expiresAt,
    }
  }
  return {
    ...mapSession(payload as AuthContextPayload | undefined),
    kind: 'authenticated',
  }
}

function mapAuthSessionItem(payload: AuthSessionPayload): AdminAuthSessionItem {
  return {
    id: readRequiredString(payload.id, 'id'),
    createdAt: readRequiredString(payload.issued_at, 'issued_at'),
    lastSeenAt: readRequiredString(payload.last_seen_at, 'last_seen_at'),
    expiresAt: readRequiredString(payload.expires_at, 'expires_at'),
    idleExpiresAt: readRequiredString(payload.idle_expires_at, 'idle_expires_at'),
    ipAddress: null,
    userAgent: null,
    current: payload.current === true,
  }
}

function readRequiredString(value: unknown, field: string) {
  if (typeof value !== 'string' || !value.trim()) {
    throw new Error(`Invalid auth response: ${field}`)
  }

  return value
}

function readOptionalTimestamp(value: unknown, field: string) {
  if (value === null || value === undefined) return null
  if (typeof value !== 'string' || !Number.isFinite(Date.parse(value))) {
    throw new Error(`Invalid auth response: ${field}`)
  }
  return value
}

async function getCurrentAdminUser() {
  const response = await apiClient.get<AuthContextPayload>(`${USERS_PREFIX}/me`)
  return decodeApiResponse(response, mapSession)
}

export const authService = {
  getLastLoginEmail(): string {
    return getStoredLastLoginEmail()
  },

  async getCurrentAdminUser(): Promise<AuthSession> {
    return getCurrentAdminUser()
  },

  async refresh(): Promise<AuthSession> {
    const response = await apiClient.post<AuthContextPayload>(`${AUTH_PREFIX}/refresh`, {})
    return decodeApiResponse(response, mapSession)
  },

  async login(email: string, password: string): Promise<AdminLoginResult> {
    const normalizedEmail = normalizeEmail(email)
    const response = await apiClient.post<AuthContextPayload | AdminTOTPChallengePayload>(`${AUTH_PREFIX}/login`, {
      email: normalizedEmail,
      password,
    })
    const result = decodeApiResponse(response, mapLoginResult)
    setStoredLastLoginEmail(
      result.kind === 'authenticated' ? result.adminUser.email : normalizedEmail,
    )
    return result
  },

  async verifyTotp(challengeToken: string, code: string): Promise<AuthSession> {
    const response = await apiClient.post<AuthContextPayload>(`${AUTH_PREFIX}/totp/verify`, {
      challenge_token: challengeToken,
      code,
    })
    return decodeApiResponse(response, mapSession)
  },

  async logout(): Promise<void> {
    await apiClient.post(`${AUTH_PREFIX}/logout`, {})
  },

  async logoutAll(): Promise<boolean> {
    const response = await apiClient.post<LogoutResponse>(`${AUTH_PREFIX}/logout-all`, {})
    return decodeApiResponse(response, (data) => data?.status === 'logged_out')
  },

  async listSessions(signal?: AbortSignal): Promise<AdminAuthSessionItem[]> {
    const response = await apiClient.get<AuthSessionsResponse>(`${AUTH_PREFIX}/sessions`, {
      signal,
    })
    return decodeApiResponse(response, (data) => (
      Array.isArray(data?.sessions) ? data.sessions.map(mapAuthSessionItem) : []
    ))
  },

  async revokeSession(sessionId: string): Promise<AdminSessionRevocationResult> {
    const response = await apiClient.delete<AuthSessionRevocationResponse>(`${AUTH_PREFIX}/sessions/${sessionId}`)
    return decodeApiResponse(response, (data) => ({
      sessionId,
      revoked: data?.status === 'revoked' && Number(data?.revoked_sessions ?? 0) > 0,
      current: false,
    }))
  },

  async confirmPasswordSetup(token: string, password: string): Promise<boolean> {
    const response = await apiClient.post<PasswordSetupConfirmResponse>(`${AUTH_PREFIX}/password-setup/confirm`, {
      token,
      new_password: password,
    })
    return decodeApiResponse(response, (data) => data?.status === 'password_setup_completed')
  },

  async requestPasswordReset(email: string, _localeCode: string): Promise<boolean> {
    const response = await apiClient.post<PasswordResetRequestResponse>(`${AUTH_PREFIX}/password-reset/request`, {
      email: normalizeEmail(email),
    })
    return decodeApiResponse(response, (data) => data?.status === 'password_reset_requested')
  },

  async confirmPasswordReset(token: string, password: string): Promise<{ passwordReset: boolean; sessionsRevoked: boolean }> {
    const response = await apiClient.post<PasswordResetConfirmResponse>(`${AUTH_PREFIX}/password-reset/confirm`, {
      token,
      new_password: password,
    })
    return decodeApiResponse(response, (data) => ({
      passwordReset: data?.status === 'password_reset_completed',
      sessionsRevoked: Number(data?.revoked_sessions ?? 0) > 0,
    }))
  },
}

export function readAuthErrorMessage(error: unknown, fallback: string, t: (key: string) => string) {
  return getLocalizedApiErrorMessage(error, t, fallback)
}
