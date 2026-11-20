import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('@/core/api/apiClient', () => ({
  apiClient: {
    get: vi.fn(),
    post: vi.fn(),
  },
}))

import { apiClient } from '@/core/api/apiClient'
import { messages } from '@/core/i18n/messages'
import {
  archiveAdmin,
  blockAdmin,
  createAdmin,
  getAdmin,
  listAdmins,
  readApiErrorMessage,
  revokeAdminSessions,
} from '@/modules/Admins/api/adminsApi'

const t = (key: string) => messages.en[key] ?? key
const getMock = apiClient.get as unknown as ReturnType<typeof vi.fn>
const postMock = apiClient.post as unknown as ReturnType<typeof vi.fn>

const adminPayload = {
  id: 'admin-1',
  email: 'admin@example.test',
  role: 'platform_admin',
  status: 'active',
  created_at: '2026-08-28T10:00:00Z',
  updated_at: '2026-08-28T11:00:00Z',
  last_login_at: null,
}

const mappedAdmin = {
  id: 'admin-1',
  email: 'admin@example.test',
  role: 'platform_admin',
  status: 'active',
  createdAt: '2026-08-28T10:00:00Z',
  updatedAt: '2026-08-28T11:00:00Z',
  lastLoginAt: null,
}

describe('Admins safe error compatibility', () => {
  beforeEach(() => {
    getMock.mockReset()
    postMock.mockReset()
  })

  it('uses localized code, kind, and fallback without trusting message', () => {
    const sentinel = 'ADMINS_API_SENTINEL_SECRET'

    expect(readApiErrorMessage({ code: 'admin_not_found', kind: 'not_found', message: sentinel }, 'fallback', t))
      .toBe('The administrator was not found.')
    expect(readApiErrorMessage({ kind: 'network', message: sentinel }, 'fallback', t))
      .toBe('Network error. Check the connection to the server.')
    expect(readApiErrorMessage({ message: sentinel }, 'fallback', t)).toBe('fallback')
  })

  it('maps list and detail through the exact Admin endpoints', async () => {
    const signal = new AbortController().signal
    getMock
      .mockResolvedValueOnce({ data: { admins: [adminPayload] } })
      .mockResolvedValueOnce({ data: { admin: adminPayload } })

    await expect(listAdmins(signal)).resolves.toEqual([{
      id: mappedAdmin.id,
      email: mappedAdmin.email,
      role: mappedAdmin.role,
      status: mappedAdmin.status,
      lastLoginAt: null,
    }])
    await expect(getAdmin('admin-1', signal)).resolves.toEqual(mappedAdmin)
    expect(getMock).toHaveBeenNthCalledWith(1, '/api/admin/v1/admins', { signal })
    expect(getMock).toHaveBeenNthCalledWith(2, '/api/admin/v1/admins/admin-1', { signal })
  })

  it('returns an empty list for an absent list payload and maps optional timestamps', async () => {
    getMock
      .mockResolvedValueOnce({ data: {} })
      .mockResolvedValueOnce({ data: { admins: [{ ...adminPayload, last_login_at: '2026-08-28T12:00:00Z' }] } })

    await expect(listAdmins()).resolves.toEqual([])
    await expect(listAdmins()).resolves.toMatchObject([{ lastLoginAt: '2026-08-28T12:00:00Z' }])
  })

  it('creates admins with and without the optional explicit role', async () => {
    postMock.mockResolvedValue({ data: { admin: adminPayload } })

    await expect(createAdmin({
      email: 'admin@example.test',
      password: 'CreateSecret1',
      role: 'platform_admin',
    })).resolves.toEqual(mappedAdmin)
    await expect(createAdmin({
      email: 'second@example.test',
      password: 'CreateSecret2',
    })).resolves.toEqual(mappedAdmin)

    expect(postMock).toHaveBeenNthCalledWith(1, '/api/admin/v1/admins', {
      email: 'admin@example.test',
      password: 'CreateSecret1',
      role: 'platform_admin',
    })
    expect(postMock).toHaveBeenNthCalledWith(2, '/api/admin/v1/admins', {
      email: 'second@example.test',
      password: 'CreateSecret2',
    })
  })

  it.each([
    ['block', blockAdmin, '/api/admin/v1/admins/admin-1/block'],
    ['archive', archiveAdmin, '/api/admin/v1/admins/admin-1/archive'],
  ] as const)('maps the %s lifecycle command', async (_name, command, path) => {
    postMock.mockResolvedValue({
      data: {
        admin: {
          id: adminPayload.id,
          email: adminPayload.email,
          role: adminPayload.role,
          status: 'blocked',
        },
      },
    })

    await expect(command('admin-1')).resolves.toEqual({
      id: adminPayload.id,
      email: adminPayload.email,
      role: adminPayload.role,
      status: 'blocked',
    })
    expect(postMock).toHaveBeenCalledWith(path, {})
  })

  it('maps session revocation without retaining the response body', async () => {
    postMock
      .mockResolvedValueOnce({ data: { admin_id: 'admin-1', sessions_revoked: true } })
      .mockResolvedValueOnce({ data: { admin_id: 'admin-1', sessions_revoked: false } })

    await expect(revokeAdminSessions('admin-1')).resolves.toEqual({
      adminId: 'admin-1',
      sessionsRevoked: true,
    })
    await expect(revokeAdminSessions('admin-1')).resolves.toEqual({
      adminId: 'admin-1',
      sessionsRevoked: false,
    })
    expect(postMock).toHaveBeenCalledWith('/api/admin/v1/admins/admin-1/revoke-sessions', {})
  })

  it('rejects absent and malformed required response fields', async () => {
    getMock
      .mockResolvedValueOnce({ data: {} })
      .mockResolvedValueOnce({ data: { admin: { ...adminPayload, id: ' ' } } })
    postMock
      .mockResolvedValueOnce({ data: {} })
      .mockResolvedValueOnce({ data: {} })
      .mockResolvedValueOnce({ data: { admin_id: '', sessions_revoked: true } })

    await expect(getAdmin('admin-1')).rejects.toMatchObject({ code: 'api_response_contract_invalid' })
    await expect(getAdmin('admin-1')).rejects.toMatchObject({ code: 'api_response_contract_invalid' })
    await expect(createAdmin({ email: 'a@example.test', password: 'CreateSecret1' }))
      .rejects.toMatchObject({ code: 'api_response_contract_invalid' })
    await expect(blockAdmin('admin-1')).rejects.toMatchObject({ code: 'api_response_contract_invalid' })
    await expect(revokeAdminSessions('admin-1')).rejects.toMatchObject({ code: 'api_response_contract_invalid' })
  })

  it('projects malformed successful responses for every Admins decoder without native Error carriers', async () => {
    const sentinel = 'ADMINS_DECODER_SENTINEL_SECRET'
    const response = (data: unknown) => ({
      data,
      status: 200,
      headers: { 'x-request-id': 'req-admins-contract' },
    })
    const probes = [
      async () => {
        getMock.mockResolvedValueOnce(response({ admins: [{ ...adminPayload, id: '' }] }))
        return listAdmins()
      },
      async () => {
        getMock.mockResolvedValueOnce(response({ admin: { ...adminPayload, id: '' } }))
        return getAdmin('admin-1')
      },
      async () => {
        postMock.mockResolvedValueOnce(response({ admin: { ...adminPayload, email: '' } }))
        return createAdmin({ email: 'admin@example.test', password: sentinel })
      },
      async () => {
        postMock.mockResolvedValueOnce(response({ admin: { ...adminPayload, status: '' } }))
        return blockAdmin('admin-1')
      },
      async () => {
        postMock.mockResolvedValueOnce(response({ admin_id: '', sessions_revoked: true }))
        return revokeAdminSessions('admin-1')
      },
    ]

    for (const probe of probes) {
      const rejection = await probe().catch((error) => error)
      expect(rejection).toEqual({
        kind: 'unknown',
        status: 200,
        code: 'api_response_contract_invalid',
        requestId: 'req-admins-contract',
      })
      expect(Reflect.ownKeys(rejection).sort()).toEqual(['code', 'kind', 'requestId', 'status'])
      expect(rejection).not.toHaveProperty('message')
      expect(rejection).not.toHaveProperty('stack')
      expect(rejection).not.toHaveProperty('cause')
      expect(JSON.stringify(rejection)).not.toContain(sentinel)
    }
  })
})
