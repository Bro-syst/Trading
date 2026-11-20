import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('@/core/api/apiClient', () => ({
  apiClient: {
    get: vi.fn(),
    post: vi.fn(),
  },
}))

import { apiClient } from '@/core/api/apiClient'
import {
  addClientUser,
  archiveClientUser,
  blockClientUser,
  listClientUsers,
  replaceClientUserPassword,
  resetClientUserTotp,
  revokeClientUserSessions,
  unblockClientUser,
} from '@/modules/Clients/api/clientsApi'

const getMock = apiClient.get as unknown as ReturnType<typeof vi.fn>
const postMock = apiClient.post as unknown as ReturnType<typeof vi.fn>

const userId = '22222222-2222-4222-8222-222222222222'
const createdAt = '2026-08-28T10:00:00+00:00'
const updatedAt = '2026-08-28T11:00:00+00:00'

const userPayload = {
  id: userId,
  email: 'client@example.test',
  role_code: 'client_admin',
  status: 'active',
  totp_enabled: true,
  last_login_at: null,
  created_at: createdAt,
  updated_at: updatedAt,
}

const mappedUser = {
  id: userId,
  email: 'client@example.test',
  roleCode: 'client_admin',
  status: 'active',
  totpEnabled: true,
  lastLoginAt: null,
  createdAt,
  updatedAt,
}

describe('Clients API contract', () => {
  beforeEach(() => {
    getMock.mockReset()
    postMock.mockReset()
  })

  it('maps users page and add-user body/idempotency contract', async () => {
    const signal = new AbortController().signal
    getMock.mockResolvedValue({ data: { items: [userPayload], total: 1, limit: 50, offset: 0 } })
    postMock.mockResolvedValue({ data: { user: userPayload } })

    await expect(listClientUsers(50, 0, signal)).resolves.toEqual({
      items: [mappedUser], total: 1, limit: 50, offset: 0,
    })
    await expect(addClientUser(
      { email: 'client@example.test', password: 'StrongPass1' },
      '22222222-aaaa-4bbb-8ccc-222222222222',
    )).resolves.toEqual(mappedUser)

    expect(getMock).toHaveBeenCalledWith('/api/admin/v1/staff', {
      params: { limit: 50, offset: 0 },
      signal,
    })
    expect(postMock).toHaveBeenCalledWith(
      '/api/admin/v1/staff',
      { email: 'client@example.test', password: 'StrongPass1' },
      { headers: { 'Idempotency-Key': '22222222-aaaa-4bbb-8ccc-222222222222' } },
    )
  })

  it.each([
    ['block user', blockClientUser, `/api/admin/v1/client-users/${userId}/block`, userId, 'client_user'],
    ['unblock user', unblockClientUser, `/api/admin/v1/client-users/${userId}/unblock`, userId, 'client_user'],
    ['archive user', archiveClientUser, `/api/admin/v1/client-users/${userId}/archive`, userId, 'client_user'],
    ['revoke user sessions', revokeClientUserSessions, `/api/admin/v1/client-users/${userId}/revoke-sessions`, userId, 'client_user'],
    ['reset user TOTP', resetClientUserTotp, `/api/admin/v1/client-users/${userId}/reset-totp`, userId, 'client_user'],
  ])('maps %s with an empty body and no feature-owned security headers', async (_name, command, path, id, targetType) => {
    postMock.mockResolvedValue({
      data: { target_type: targetType, id, status: 'blocked', revoked_sessions: 3 },
    })

    await expect(command(id)).resolves.toEqual({
      targetType,
      id,
      status: 'blocked',
      revokedSessions: 3,
    })
    expect(postMock).toHaveBeenCalledWith(path, {})
  })

  it('replaces a user password without retry metadata or returning the password', async () => {
    postMock.mockResolvedValue({
      data: { target_type: 'client_user', id: userId, result: 'password_replaced', revoked_sessions: 2 },
    })

    await expect(replaceClientUserPassword(userId, 'NewStrongPass1')).resolves.toEqual({
      targetType: 'client_user',
      id: userId,
      result: 'password_replaced',
      revokedSessions: 2,
    })
    expect(postMock).toHaveBeenCalledWith(
      `/api/admin/v1/client-users/${userId}/password`,
      { new_password: 'NewStrongPass1' },
      { _retry: true },
    )
  })

  it.each([
    { items: [userPayload], total: -1, limit: 50, offset: 0 },
    { items: [{ ...userPayload, role_code: 'owner' }], total: 1, limit: 50, offset: 0 },
    { items: [{ ...userPayload, totp_enabled: 'yes' }], total: 1, limit: 50, offset: 0 },
    { items: [{ ...userPayload, last_login_at: 7 }], total: 1, limit: 50, offset: 0 },
  ])('rejects malformed page/user payload %#', async (data) => {
    getMock.mockResolvedValue({ data })
    await expect(listClientUsers(50, 0)).rejects.toMatchObject({
      kind: 'unknown',
      code: 'api_response_contract_invalid',
    })
  })

  it('rejects invalid path identities before any HTTP request', async () => {
    await expect(blockClientUser('not-an-id')).rejects.toThrow()
    expect(getMock).not.toHaveBeenCalled()
    expect(postMock).not.toHaveBeenCalled()
  })

  it('rejects invalid result literals and negative revoke counts', async () => {
    postMock
      .mockResolvedValueOnce({ data: { target_type: 'client_user', id: userId, status: 'active', revoked_sessions: -1 } })
      .mockResolvedValueOnce({ data: { target_type: 'client_user', id: userId, result: 'changed', revoked_sessions: 0 } })

    await expect(blockClientUser(userId)).rejects.toMatchObject({ code: 'api_response_contract_invalid' })
    await expect(replaceClientUserPassword(userId, 'NewStrongPass1')).rejects.toMatchObject({
      code: 'api_response_contract_invalid',
    })
  })

  it('never targets the Client Portal namespace or trusted context headers', async () => {
    getMock.mockResolvedValue({ data: { items: [], total: 0, limit: 50, offset: 0 } })
    await listClientUsers(50, 0)
    const serialized = JSON.stringify([...getMock.mock.calls, ...postMock.mock.calls])
    expect(serialized).not.toContain('/api/client/v1')
    expect(serialized).not.toMatch(/x-(actor|account|client|project)-id/i)
  })

  it('projects malformed successful responses for every Clients decoder without raw carriers', async () => {
    const sentinel = 'CLIENTS_DECODER_SENTINEL_SECRET'
    const expected = {
      kind: 'unknown',
      status: 200,
      code: 'api_response_contract_invalid',
      requestId: 'req-clients-contract',
    }
    const response = (data: unknown) => ({
      data,
      status: 200,
      headers: { 'x-request-id': 'req-clients-contract' },
    })
    const probes = [
      async () => {
        getMock.mockResolvedValueOnce(response({ items: [{ ...userPayload, role_code: sentinel }], total: 1, limit: 50, offset: 0 }))
        return listClientUsers(50, 0)
      },
      async () => {
        postMock.mockResolvedValueOnce(response({ user: { ...userPayload, status: sentinel } }))
        return addClientUser({ email: 'client@example.test', password: 'StrongPass1' }, '22222222-aaaa-4bbb-8ccc-222222222222')
      },
      async () => {
        postMock.mockResolvedValueOnce(response({ target_type: 'client_user', id: userId, result: sentinel, revoked_sessions: 0 }))
        return replaceClientUserPassword(userId, 'NewStrongPass1')
      },
    ]

    for (const probe of probes) {
      const rejection = await probe().catch((error) => error)
      expect(rejection).toEqual(expected)
      expect(Reflect.ownKeys(rejection).sort()).toEqual(['code', 'kind', 'requestId', 'status'])
      expect(JSON.stringify(rejection)).not.toContain(sentinel)
      expect(rejection).not.toHaveProperty('issues')
      expect(rejection).not.toHaveProperty('message')
      expect(rejection).not.toHaveProperty('stack')
      expect(rejection).not.toHaveProperty('cause')
    }
  })
})
