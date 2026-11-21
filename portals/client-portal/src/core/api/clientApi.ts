import { z } from 'zod'
import { apiClient } from './apiClient'
import { decodeApiResponse } from './errors'

export const CLIENT_API_PREFIX = '/api/client/v1'
const AUTH = `${CLIENT_API_PREFIX}/auth`

const uuid = z.string().uuid()
const timestamp = z.string().datetime({ offset: true })

const authSchema = z
  .object({
    client_user: z
      .object({
        user_id: uuid,
        client_account_id: uuid,
        email: z.string().email(),
        role_code: z.enum(['client_admin', 'client_user']),
        auth_state: z.literal('authenticated'),
      })
      .strict(),
    auth_state: z.literal('authenticated'),
    csrf_cookie_name: z.string().min(1),
  })
  .strict()

const challengeSchema = z
  .object({
    auth_state: z.literal('totp_required'),
    challenge_token: z.string().min(1),
    expires_at: timestamp,
  })
  .strict()

const loginSchema = z.union([authSchema, challengeSchema])
const sessionSchema = z
  .object({
    id: uuid,
    issued_at: timestamp,
    last_seen_at: timestamp,
    expires_at: timestamp,
    idle_expires_at: timestamp,
    current: z.boolean(),
    status: z.enum(['active', 'revoked']),
    revoked_at: timestamp.nullable(),
    revocation_reason: z.string().max(64).nullable(),
  })
  .strict()

const nullFields = {
  enrollment_id: z.null(),
  expires_at: z.null(),
  issuer: z.null(),
  account_label: z.null(),
  otpauth_uri: z.null(),
  manual_setup_key: z.null(),
}
const disabledSchema = z.object({ status: z.literal('disabled'), ...nullFields }).strict()
const enabledSchema = z.object({ status: z.literal('enabled'), ...nullFields }).strict()
const pendingSummarySchema = z
  .object({
    status: z.literal('pending'),
    enrollment_id: uuid,
    expires_at: timestamp,
    issuer: z.string().min(1),
    account_label: z.string().min(1),
    otpauth_uri: z.null(),
    manual_setup_key: z.null(),
  })
  .strict()
const provisioningSchema = z
  .object({
    status: z.literal('pending'),
    enrollment_id: uuid,
    expires_at: timestamp,
    issuer: z.string().min(1),
    account_label: z.string().min(1),
    otpauth_uri: z.string().min(1),
    manual_setup_key: z.string().min(1),
  })
  .strict()

export type ClientUser = {
  userId: string
  clientAccountId: string
  email: string
  roleCode: 'client_admin' | 'client_user'
}
export type AuthenticatedSession = { kind: 'authenticated'; user: ClientUser; csrfCookieName: string }
export type TotpChallenge = { kind: 'totp_required'; challengeToken: string; expiresAt: string }
export type LoginResult = AuthenticatedSession | TotpChallenge
export type ClientSession = {
  id: string
  issuedAt: string
  lastSeenAt: string
  expiresAt: string
  idleExpiresAt: string
  current: boolean
  status: 'active' | 'revoked'
  revokedAt: string | null
  revocationReason: string | null
}
export type TotpState =
  | { kind: 'disabled' }
  | { kind: 'enabled' }
  | {
      kind: 'pending'
      enrollmentId: string
      expiresAt: string
      issuer: string
      accountLabel: string
      provisioning: null | { uri: string; manualKey: string }
    }

function mapAuth(data: z.infer<typeof authSchema>): AuthenticatedSession {
  return {
    kind: 'authenticated',
    user: {
      userId: data.client_user.user_id,
      clientAccountId: data.client_user.client_account_id,
      email: data.client_user.email,
      roleCode: data.client_user.role_code,
    },
    csrfCookieName: data.csrf_cookie_name,
  }
}

function decodeLogin(data: unknown): LoginResult {
  const parsed = loginSchema.parse(data)
  return parsed.auth_state === 'authenticated'
    ? mapAuth(parsed)
    : {
        kind: 'totp_required',
        challengeToken: parsed.challenge_token,
        expiresAt: parsed.expires_at,
      }
}

function mapTotp(
  data:
    | z.infer<typeof disabledSchema>
    | z.infer<typeof enabledSchema>
    | z.infer<typeof pendingSummarySchema>
    | z.infer<typeof provisioningSchema>,
): TotpState {
  if (data.status === 'disabled') return { kind: 'disabled' }
  if (data.status === 'enabled') return { kind: 'enabled' }
  return {
    kind: 'pending',
    enrollmentId: data.enrollment_id,
    expiresAt: data.expires_at,
    issuer: data.issuer,
    accountLabel: data.account_label,
    provisioning:
      data.otpauth_uri === null ? null : { uri: data.otpauth_uri, manualKey: data.manual_setup_key as string },
  }
}

export const clientApi = {
  async login(email: string, password: string) {
    const response = await apiClient.post(`${AUTH}/login`, { email: email.trim(), password }, { skipAuthRefresh: true })
    return decodeApiResponse(response, decodeLogin)
  },
  async verifyTotp(challengeToken: string, code: string) {
    const response = await apiClient.post(
      `${AUTH}/totp/verify`,
      { challenge_token: challengeToken, code },
      { skipAuthRefresh: true },
    )
    return decodeApiResponse(response, (data) => mapAuth(authSchema.parse(data)))
  },
  async current() {
    const response = await apiClient.get(`${CLIENT_API_PREFIX}/users/me`)
    return decodeApiResponse(response, (data) => mapAuth(authSchema.parse(data)))
  },
  async refresh() {
    const response = await apiClient.post(`${AUTH}/refresh`, {}, { skipAuthRefresh: true })
    return decodeApiResponse(response, (data) => mapAuth(authSchema.parse(data)))
  },
  async logout() {
    const response = await apiClient.post(`${AUTH}/logout`, {}, { skipAuthRefresh: true })
    decodeApiResponse(response, (data) =>
      z
        .object({ status: z.literal('logged_out') })
        .strict()
        .parse(data),
    )
  },
  async logoutAll() {
    const response = await apiClient.post(`${AUTH}/logout-all`, {}, { skipAuthRefresh: true })
    return decodeApiResponse(
      response,
      (data) =>
        z
          .object({ status: z.literal('logged_out'), revoked_sessions: z.number().int().nonnegative() })
          .strict()
          .parse(data).revoked_sessions,
    )
  },
  async sessions(signal?: AbortSignal) {
    const response = await apiClient.get(`${AUTH}/sessions`, { signal })
    return decodeApiResponse(response, (data): ClientSession[] =>
      z
        .object({ sessions: z.array(sessionSchema) })
        .strict()
        .parse(data)
        .sessions.map((item) => ({
          id: item.id,
          issuedAt: item.issued_at,
          lastSeenAt: item.last_seen_at,
          expiresAt: item.expires_at,
          idleExpiresAt: item.idle_expires_at,
          current: item.current,
          status: item.status,
          revokedAt: item.revoked_at,
          revocationReason: item.revocation_reason,
        })),
    )
  },
  async revokeSession(sessionId: string) {
    const response = await apiClient.delete(`${AUTH}/sessions/${encodeURIComponent(sessionId)}`, {
      skipAuthRefresh: true,
    })
    return decodeApiResponse(
      response,
      (data) =>
        z
          .object({ status: z.literal('revoked'), revoked_sessions: z.number().int().nonnegative() })
          .strict()
          .parse(data).revoked_sessions,
    )
  },
  async setupPassword(token: string, password: string) {
    const response = await apiClient.post(
      `${AUTH}/password-setup/confirm`,
      { token, new_password: password },
      { skipAuthRefresh: true },
    )
    decodeApiResponse(response, (data) =>
      z
        .object({ status: z.literal('password_setup_completed') })
        .strict()
        .parse(data),
    )
  },
  async requestPasswordReset(email: string) {
    const response = await apiClient.post(
      `${AUTH}/password-reset/request`,
      { email: email.trim() },
      { skipAuthRefresh: true },
    )
    decodeApiResponse(response, (data) =>
      z
        .object({ status: z.literal('password_reset_requested') })
        .strict()
        .parse(data),
    )
  },
  async confirmPasswordReset(token: string, password: string) {
    const response = await apiClient.post(
      `${AUTH}/password-reset/confirm`,
      { token, new_password: password },
      { skipAuthRefresh: true },
    )
    return decodeApiResponse(
      response,
      (data) =>
        z
          .object({ status: z.literal('password_reset_completed'), revoked_sessions: z.number().int().nonnegative() })
          .strict()
          .parse(data).revoked_sessions,
    )
  },
  async totpStatus(signal?: AbortSignal) {
    const response = await apiClient.get(`${AUTH}/totp`, { signal })
    return decodeApiResponse(response, (data) =>
      mapTotp(z.union([disabledSchema, enabledSchema, pendingSummarySchema]).parse(data)),
    )
  },
  async beginTotpEnrollment() {
    const response = await apiClient.post(`${AUTH}/totp/enrollment`, {}, { skipAuthRefresh: true })
    return decodeApiResponse(response, (data) => mapTotp(provisioningSchema.parse(data)))
  },
  async confirmTotpEnrollment(enrollmentId: string, code: string) {
    const response = await apiClient.post(
      `${AUTH}/totp/confirm`,
      { enrollment_id: enrollmentId, code },
      { skipAuthRefresh: true },
    )
    return decodeApiResponse(response, (data) => mapTotp(enabledSchema.parse(data)))
  },
  async disableTotp(code: string) {
    const response = await apiClient.post(`${AUTH}/totp/disable`, { code }, { skipAuthRefresh: true })
    return decodeApiResponse(response, (data) => mapTotp(disabledSchema.parse(data)))
  },
}
