import type { AxiosRequestConfig } from 'axios'
import { z } from 'zod'
import { apiClient } from '@/core/api/apiClient'
import { decodeApiResponse } from '@/core/api/errors/decodeApiResponse'
import type {
  AddClientUserInput,
  ClientUser,
  ClientUserAction,
  LifecycleResult,
  Page,
  PasswordReplacementResult,
} from '@/modules/Clients/model/types'

const uuidSchema = z.string().uuid()
const timestampSchema = z.string().datetime({ offset: true })
const clientStatusSchema = z.enum(['active', 'blocked', 'archived'])
const clientRoleSchema = z.enum(['client_admin', 'client_user'])

const clientUserPayloadSchema = z
  .object({
    id: uuidSchema,
    email: z.string().min(1),
    role_code: clientRoleSchema,
    status: clientStatusSchema,
    totp_enabled: z.boolean(),
    last_login_at: timestampSchema.nullable(),
    created_at: timestampSchema,
    updated_at: timestampSchema,
  })
  .strict()

const pageFieldsSchema = {
  total: z.number().int().nonnegative(),
  limit: z.number().int().min(1).max(200),
  offset: z.number().int().nonnegative(),
}

const pagedUsersPayloadSchema = z.object({ items: z.array(clientUserPayloadSchema), ...pageFieldsSchema }).strict()
const clientUserResponseSchema = z.object({ user: clientUserPayloadSchema }).strict()
const lifecycleResultSchema = z
  .object({
    target_type: z.enum(['client_account', 'client_user']),
    id: uuidSchema,
    status: clientStatusSchema,
    revoked_sessions: z.number().int().nonnegative(),
  })
  .strict()
const passwordReplacementResultSchema = z
  .object({
    target_type: z.literal('client_user'),
    id: uuidSchema,
    result: z.literal('password_replaced'),
    revoked_sessions: z.number().int().nonnegative(),
  })
  .strict()

function mapClientUser(payload: z.infer<typeof clientUserPayloadSchema>): ClientUser {
  return {
    id: payload.id,
    email: payload.email,
    roleCode: payload.role_code,
    status: payload.status,
    totpEnabled: payload.totp_enabled,
    lastLoginAt: payload.last_login_at,
    createdAt: payload.created_at,
    updatedAt: payload.updated_at,
  }
}

function mapLifecycleResult(payload: z.infer<typeof lifecycleResultSchema>): LifecycleResult {
  return {
    targetType: payload.target_type,
    id: payload.id,
    status: payload.status,
    revokedSessions: payload.revoked_sessions,
  }
}

function parseUuid(value: string) {
  return uuidSchema.parse(value)
}

function encodedUuid(value: string) {
  return encodeURIComponent(parseUuid(value))
}

export async function listClientUsers(
  limit: number,
  offset: number,
  signal?: AbortSignal,
): Promise<Page<ClientUser>> {
  const response = await apiClient.get('/api/admin/v1/staff', {
    params: { limit, offset },
    signal,
  })
  return decodeApiResponse(response, (data) => {
    const payload = pagedUsersPayloadSchema.parse(data)
    return { ...payload, items: payload.items.map(mapClientUser) }
  })
}

export async function addClientUser(
  input: AddClientUserInput,
  idempotencyKey: string,
): Promise<ClientUser> {
  const response = await apiClient.post(
    '/api/admin/v1/staff',
    { email: input.email, password: input.password },
    { headers: { 'Idempotency-Key': idempotencyKey } },
  )
  return decodeApiResponse(response, (data) => mapClientUser(clientUserResponseSchema.parse(data).user))
}

async function runUserLifecycleCommand(clientUserId: string, action: ClientUserAction) {
  const response = await apiClient.post(
    `/api/admin/v1/client-users/${encodedUuid(clientUserId)}/${action}`,
    {},
  )
  return decodeApiResponse(response, (data) => mapLifecycleResult(lifecycleResultSchema.parse(data)))
}

export function blockClientUser(clientUserId: string) {
  return runUserLifecycleCommand(clientUserId, 'block')
}

export function unblockClientUser(clientUserId: string) {
  return runUserLifecycleCommand(clientUserId, 'unblock')
}

export function archiveClientUser(clientUserId: string) {
  return runUserLifecycleCommand(clientUserId, 'archive')
}

export function revokeClientUserSessions(clientUserId: string) {
  return runUserLifecycleCommand(clientUserId, 'revoke-sessions')
}

export function resetClientUserTotp(clientUserId: string) {
  return runUserLifecycleCommand(clientUserId, 'reset-totp')
}

export async function replaceClientUserPassword(
  clientUserId: string,
  newPassword: string,
): Promise<PasswordReplacementResult> {
  const noAutomaticRetry = { _retry: true } as AxiosRequestConfig & { _retry: true }
  const response = await apiClient.post(
    `/api/admin/v1/client-users/${encodedUuid(clientUserId)}/password`,
    { new_password: newPassword },
    noAutomaticRetry,
  )
  return decodeApiResponse(response, (data) => {
    const payload = passwordReplacementResultSchema.parse(data)
    return {
      targetType: payload.target_type,
      id: payload.id,
      result: payload.result,
      revokedSessions: payload.revoked_sessions,
    }
  })
}
