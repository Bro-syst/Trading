import { apiClient } from '@/core/api/apiClient'
import { decodeApiResponse } from '@/core/api/errors/decodeApiResponse'
import { getLocalizedApiErrorMessage } from '@/core/api/errors/getLocalizedApiErrorMessage'

export type AdminListItem = {
  id: string
  email: string
  role: string
  status: string
  lastLoginAt: string | null
}

export type AdminDetail = {
  id: string
  email: string
  role: string
  status: string
  createdAt: string
  updatedAt: string
  lastLoginAt: string | null
}

export type CreateAdminInput = {
  email: string
  password: string
  role?: string
}

export type AdminLifecycleResult = {
  id: string
  email: string
  role: string
  status: string
}

export type AdminSessionsRevokedResult = {
  adminId: string
  sessionsRevoked: boolean
}

type AdminListItemPayload = {
  id?: string
  email?: string
  role?: string
  status?: string
  last_login_at?: string | null
}

type AdminDetailPayload = {
  id?: string
  email?: string
  role?: string
  status?: string
  created_at?: string
  updated_at?: string
  last_login_at?: string | null
}

type AdminLifecyclePayload = {
  id?: string
  email?: string
  role?: string
  status?: string
}

type AdminListResponse = {
  admins?: AdminListItemPayload[]
}

type AdminResponse = {
  admin?: AdminDetailPayload
}

type AdminLifecycleResponse = {
  admin?: AdminLifecyclePayload
}

type AdminSessionsRevokedResponse = {
  admin_id?: string
  sessions_revoked?: boolean
}

function readRequiredString(value: unknown, field: string) {
  if (typeof value !== 'string' || !value.trim()) {
    throw new Error(`Invalid admin response: ${field}`)
  }
  return value
}

function readOptionalTimestamp(value: unknown) {
  return typeof value === 'string' && value.trim() ? value : null
}

function mapAdminListItem(payload: AdminListItemPayload): AdminListItem {
  return {
    id: readRequiredString(payload.id, 'id'),
    email: readRequiredString(payload.email, 'email'),
    role: readRequiredString(payload.role, 'role'),
    status: readRequiredString(payload.status, 'status'),
    lastLoginAt: readOptionalTimestamp(payload.last_login_at),
  }
}

function mapAdminDetail(payload: AdminDetailPayload): AdminDetail {
  return {
    id: readRequiredString(payload.id, 'id'),
    email: readRequiredString(payload.email, 'email'),
    role: readRequiredString(payload.role, 'role'),
    status: readRequiredString(payload.status, 'status'),
    createdAt: readRequiredString(payload.created_at, 'created_at'),
    updatedAt: readRequiredString(payload.updated_at, 'updated_at'),
    lastLoginAt: readOptionalTimestamp(payload.last_login_at),
  }
}

function mapAdminLifecycle(payload: AdminLifecyclePayload): AdminLifecycleResult {
  return {
    id: readRequiredString(payload.id, 'id'),
    email: readRequiredString(payload.email, 'email'),
    role: readRequiredString(payload.role, 'role'),
    status: readRequiredString(payload.status, 'status'),
  }
}

export function readApiErrorMessage(
  error: unknown,
  fallback: string,
  t: (key: string) => string,
) {
  return getLocalizedApiErrorMessage(error, t, fallback)
}

export async function listAdmins(signal?: AbortSignal): Promise<AdminListItem[]> {
  const response = await apiClient.get<AdminListResponse>('/api/admin/v1/admins', { signal })
  return decodeApiResponse(response, (data) => (
    Array.isArray(data?.admins) ? data.admins.map(mapAdminListItem) : []
  ))
}

export async function getAdmin(adminId: string, signal?: AbortSignal): Promise<AdminDetail> {
  const response = await apiClient.get<AdminResponse>(`/api/admin/v1/admins/${adminId}`, { signal })
  return decodeApiResponse(response, (data) => {
    if (!data?.admin) throw new Error('Invalid admin response')
    return mapAdminDetail(data.admin)
  })
}

export async function createAdmin(input: CreateAdminInput): Promise<AdminDetail> {
  const payload: CreateAdminInput = {
    email: input.email,
    password: input.password,
  }

  if (input.role) payload.role = input.role

  const response = await apiClient.post<AdminResponse>('/api/admin/v1/admins', payload)
  return decodeApiResponse(response, (data) => {
    if (!data?.admin) throw new Error('Invalid admin response')
    return mapAdminDetail(data.admin)
  })
}

export async function blockAdmin(adminId: string): Promise<AdminLifecycleResult> {
  const response = await apiClient.post<AdminLifecycleResponse>(`/api/admin/v1/admins/${adminId}/block`, {})
  return decodeApiResponse(response, (data) => {
    if (!data?.admin) throw new Error('Invalid admin lifecycle response')
    return mapAdminLifecycle(data.admin)
  })
}

export async function archiveAdmin(adminId: string): Promise<AdminLifecycleResult> {
  const response = await apiClient.post<AdminLifecycleResponse>(`/api/admin/v1/admins/${adminId}/archive`, {})
  return decodeApiResponse(response, (data) => {
    if (!data?.admin) throw new Error('Invalid admin lifecycle response')
    return mapAdminLifecycle(data.admin)
  })
}

export async function revokeAdminSessions(adminId: string): Promise<AdminSessionsRevokedResult> {
  const response = await apiClient.post<AdminSessionsRevokedResponse>(`/api/admin/v1/admins/${adminId}/revoke-sessions`, {})
  return decodeApiResponse(response, (data) => ({
    adminId: readRequiredString(data?.admin_id, 'admin_id'),
    sessionsRevoked: data?.sessions_revoked === true,
  }))
}
