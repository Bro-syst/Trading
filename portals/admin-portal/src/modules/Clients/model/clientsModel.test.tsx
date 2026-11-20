import { act, renderHook, waitFor } from '@testing-library/react'
import { AxiosError, AxiosHeaders } from 'axios'
import type { InternalAxiosRequestConfig } from 'axios'
import { QueryClientProvider } from '@tanstack/react-query'
import { useState, type PropsWithChildren } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('@/modules/Clients/api/clientsApi', () => ({
  listClientUsers: vi.fn(),
  addClientUser: vi.fn(),
  replaceClientUserPassword: vi.fn(),
}))

import {
  addClientUser,
  listClientUsers,
  replaceClientUserPassword,
} from '@/modules/Clients/api/clientsApi'
import {
  getClientPageRange,
  getLastClientPageOffset,
  hasNextClientPage,
  normalizeClientOffset,
} from '@/modules/Clients/model/pagination'
import { useClientCommands } from '@/modules/Clients/model/useClientCommands'
import { useClientUsers } from '@/modules/Clients/model/useClientDetail'
import { useAddClientUser } from '@/modules/Clients/model/useClientMutations'
import { createPortalQueryClient } from '@/core/query/createPortalQueryClient'

const listUsersMock = listClientUsers as unknown as ReturnType<typeof vi.fn>
const addUserMock = addClientUser as unknown as ReturnType<typeof vi.fn>
const replacePasswordMock = replaceClientUserPassword as unknown as ReturnType<typeof vi.fn>
const userId = '22222222-2222-4222-8222-222222222222'

function QueryWrapper({ children }: PropsWithChildren) {
  const [queryClient] = useState(createPortalQueryClient)
  return <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
}

function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (reason: unknown) => void
  const promise = new Promise<T>((resolvePromise, rejectPromise) => {
    resolve = resolvePromise
    reject = rejectPromise
  })
  return { promise, resolve, reject }
}

function passwordBearingTransportError({
  field,
  secret,
  timeout = false,
}: {
  field: 'password' | 'new_password'
  secret: string
  timeout?: boolean
}) {
  const config = {
    headers: new AxiosHeaders(),
    method: 'post',
    url: '/api/admin/v1/clients',
    data: JSON.stringify({ [field]: secret }),
  } as InternalAxiosRequestConfig
  return new AxiosError(
    timeout ? 'timeout' : 'Network Error',
    timeout ? 'ECONNABORTED' : 'ERR_NETWORK',
    config,
    { body: config.data },
  )
}

describe('Staff pagination model', () => {
  it.each([
    [null, 0],
    ['', 0],
    ['-50', 0],
    ['1', 0],
    ['50.0', 0],
    ['NaN', 0],
    ['9007199254741000', 0],
    ['0', 0],
    ['50', 50],
    ['150', 150],
  ])('normalizes offset %s to %d', (input, expected) => {
    expect(normalizeClientOffset(input)).toBe(expected)
  })

  it('calculates last page, visible range and next boundary', () => {
    expect(getLastClientPageOffset(0)).toBe(0)
    expect(getLastClientPageOffset(-1)).toBe(0)
    expect(getLastClientPageOffset(101)).toBe(100)
    expect(getClientPageRange(50, 0, 100)).toEqual({ first: 0, last: 0 })
    expect(getClientPageRange(50, 50, 120)).toEqual({ first: 51, last: 100 })
    expect(hasNextClientPage(50, 50, 101)).toBe(true)
    expect(hasNextClientPage(50, 50, 100)).toBe(false)
  })


})

describe('Clients resource hooks', () => {
  beforeEach(() => {
    listUsersMock.mockReset()
  })

  it('loads, retries and exposes a safe list error state', async () => {
    listUsersMock
      .mockRejectedValueOnce({ kind: 'network' })
      .mockResolvedValueOnce({ items: [], total: 0, limit: 50, offset: 0 })
    const { result } = renderHook(() => useClientUsers(0), { wrapper: QueryWrapper })

    await waitFor(() => expect(result.current.status).toBe('error'))
    expect(result.current.error).toEqual({ kind: 'network' })
    await act(async () => result.current.reload())
    await waitFor(() => expect(result.current.status).toBe('ready'))
    expect(result.current.page?.total).toBe(0)
  })

  it('ignores an older staff-page response after offset changes', async () => {
    const first = deferred<{ items: never[]; total: number; limit: number; offset: number }>()
    const second = deferred<{ items: never[]; total: number; limit: number; offset: number }>()
    listUsersMock.mockReturnValueOnce(first.promise).mockReturnValueOnce(second.promise)
    const { result, rerender } = renderHook(({ offset }) => useClientUsers(offset), {
      initialProps: { offset: 0 },
      wrapper: QueryWrapper,
    })

    await waitFor(() => expect(listUsersMock).toHaveBeenCalledTimes(1))
    const firstSignal = listUsersMock.mock.calls[0]?.[2] as AbortSignal
    rerender({ offset: 50 })
    await waitFor(() => expect(listUsersMock).toHaveBeenCalledTimes(2))
    expect(firstSignal.aborted).toBe(true)
    await act(async () => second.resolve({ items: [], total: 100, limit: 50, offset: 50 }))
    await waitFor(() => expect(result.current.page?.offset).toBe(50))
    await act(async () => first.resolve({ items: [], total: 1, limit: 50, offset: 0 }))
    expect(result.current.page?.offset).toBe(50)
  })

  it('loads users at the exact offset and ignores stale failures', async () => {
    const first = deferred<{ items: never[]; total: number; limit: number; offset: number }>()
    listUsersMock
      .mockReturnValueOnce(first.promise)
      .mockResolvedValueOnce({ items: [], total: 0, limit: 50, offset: 50 })
    const { result, rerender } = renderHook(({ offset }) => useClientUsers(offset), {
      initialProps: { offset: 0 },
      wrapper: QueryWrapper,
    })

    await waitFor(() => expect(listUsersMock).toHaveBeenCalledTimes(1))
    const firstSignal = listUsersMock.mock.calls[0]?.[2] as AbortSignal
    rerender({ offset: 50 })
    await waitFor(() => expect(listUsersMock).toHaveBeenCalledTimes(2))
    expect(firstSignal.aborted).toBe(true)
    await waitFor(() => expect(result.current.page?.offset).toBe(50))
    await act(async () => first.reject(new Error('stale failure')))
    expect(result.current.status).toBe('ready')
    expect(listUsersMock).toHaveBeenLastCalledWith(
      50,
      50,
      expect.any(AbortSignal),
    )
  })

})

describe('Clients mutation and command hooks', () => {
  beforeEach(() => {
    addUserMock.mockReset()
    replacePasswordMock.mockReset()
    vi.restoreAllMocks()
  })

  it('suppresses a duplicate add-user submit inside one in-flight intent', async () => {
    const pending = deferred<{ id: string }>()
    addUserMock.mockReturnValue(pending.promise)
    vi.spyOn(crypto, 'randomUUID').mockReturnValue('dddddddd-dddd-4ddd-8ddd-dddddddddddd')
    const { result } = renderHook(() => useAddClientUser())
    const input = { email: 'member@example.test', password: 'StrongPass1' }

    let firstPromise!: Promise<unknown>
    await act(async () => {
      firstPromise = result.current.run(input)
      await expect(result.current.run(input)).resolves.toBeNull()
    })
    await act(async () => pending.resolve({ id: userId }))
    await expect(firstPromise).resolves.toEqual({ id: userId })
    expect(addUserMock).toHaveBeenCalledTimes(1)
    expect(addUserMock).toHaveBeenCalledWith(
      input,
      'dddddddd-dddd-4ddd-8ddd-dddddddddddd',
    )
  })

  it('keeps no failed input, exposes safe error and can clear it', async () => {
    addUserMock.mockRejectedValue({ kind: 'conflict', code: 'client_user_email_exists' })
    vi.spyOn(crypto, 'randomUUID').mockReturnValue('bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb')
    const { result } = renderHook(() => useAddClientUser())

    await act(async () => {
      await result.current.run({ email: 'duplicate@example.test', password: 'StrongPass1' })
    })
    expect(result.current.error).toEqual({ kind: 'conflict', code: 'client_user_email_exists' })
    act(() => result.current.clearError())
    expect(result.current.error).toBeNull()
  })

  it('drops hostile diagnostic fields from final Clients hook state', async () => {
    const sentinel = 'CLIENT_STATE_SENTINEL_SECRET'
    addUserMock.mockRejectedValue({
      kind: 'conflict',
      code: sentinel,
      requestId: `${sentinel} invalid`,
      message: sentinel,
      detail: sentinel,
    })
    vi.spyOn(crypto, 'randomUUID').mockReturnValue('bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb')
    const { result } = renderHook(() => useAddClientUser())

    await act(async () => {
      await result.current.run({
        email: 'duplicate@example.test',
        password: 'StrongPass1',
      })
    })

    expect(result.current.error).toEqual({ kind: 'conflict' })
    expect(JSON.stringify(result.current)).not.toContain(sentinel)
  })

  it('retries a timed-out add-user response once with the same key and unchanged body', async () => {
    const input = { email: 'member@example.test', password: 'AddSecret1' }
    addUserMock
      .mockRejectedValueOnce(passwordBearingTransportError({
        field: 'password',
        secret: input.password,
        timeout: true,
      }))
      .mockResolvedValueOnce({ id: userId })
    vi.spyOn(crypto, 'randomUUID').mockReturnValue('bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb')
    const { result } = renderHook(() => useAddClientUser())

    await act(async () => {
      await expect(result.current.run(input)).resolves.toEqual({ id: userId })
    })

    expect(addUserMock).toHaveBeenCalledTimes(2)
    expect(addUserMock.mock.calls[0]).toEqual(addUserMock.mock.calls[1])
    expect(addUserMock.mock.calls[0]).toEqual([
      input,
      'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb',
    ])
    expect(JSON.stringify(result.current)).not.toContain(input.password)
    expect(JSON.stringify(result.current)).not.toContain('bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb')
  })

  it('does not retry a successful-response contract rejection as an ambiguous create transport failure', async () => {
    addUserMock.mockRejectedValue({
      kind: 'unknown',
      status: 201,
      code: 'api_response_contract_invalid',
      requestId: 'req-contract-create',
    })
    vi.spyOn(crypto, 'randomUUID').mockReturnValue('aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa')
    const { result } = renderHook(() => useAddClientUser())

    await act(async () => {
      await expect(result.current.run({
        email: 'client@example.test',
        password: 'ContractSecret1',
      })).resolves.toBeNull()
    })

    expect(addUserMock).toHaveBeenCalledTimes(1)
    expect(result.current.error).toEqual({
      kind: 'unknown',
      status: 201,
      code: 'api_response_contract_invalid',
      requestId: 'req-contract-create',
    })
    expect(JSON.stringify(result.current)).not.toContain('ContractSecret1')
  })

  it.each([
    ['create-account', 'CreateFinalSecret1'],
    ['add-user', 'AddFinalSecret1'],
  ] as const)('bounds %s transport attempts and stores no request carrier', async (flow, secret) => {
    const firstError = passwordBearingTransportError({ field: 'password', secret })
    const finalError = passwordBearingTransportError({ field: 'password', secret, timeout: true })
    vi.spyOn(crypto, 'randomUUID').mockReturnValue('cccccccc-cccc-4ccc-8ccc-cccccccccccc')

    if (flow === 'create-account') {
      addUserMock.mockRejectedValueOnce(firstError).mockRejectedValueOnce(finalError)
    } else {
      addUserMock.mockRejectedValueOnce(firstError).mockRejectedValueOnce(finalError)
    }
    const { result } = renderHook(() => {
      const createMutation = useAddClientUser()
      const addMutation = useAddClientUser()
      return flow === 'create-account' ? createMutation : addMutation
    })

    await act(async () => {
      await result.current.run({
        email: 'client@example.test',
        password: secret,
      } as never)
    })

    const submitMock = flow === 'create-account' ? addUserMock : addUserMock
    expect(submitMock).toHaveBeenCalledTimes(2)
    const serialized = JSON.stringify(result.current)
    expect(result.current.error).toEqual({ kind: 'timeout' })
    expect(serialized).not.toContain(secret)
    expect(serialized).not.toMatch(/config|data|request/i)
  })

  it('stores no password carrier and never retries a password replacement failure', async () => {
    const secret = 'ReplaceFinalSecret1'
    replacePasswordMock.mockRejectedValue(
      passwordBearingTransportError({ field: 'new_password', secret, timeout: true }),
    )
    const reload = vi.fn()
    const { result } = renderHook(() => useClientCommands(reload))

    await act(async () => {
      await expect(result.current.run(
        'user:password',
        () => replaceClientUserPassword(userId, secret),
        'Replaced',
      )).resolves.toBe(false)
    })

    expect(replacePasswordMock).toHaveBeenCalledTimes(1)
    expect(reload).not.toHaveBeenCalled()
    const serialized = JSON.stringify(result.current)
    expect(result.current.error).toEqual({ kind: 'timeout' })
    expect(serialized).not.toContain(secret)
    expect(serialized).not.toMatch(/new_password|config|data|request/i)
  })

  it('discards a successful add-user intent and uses a fresh UUID after input changes', async () => {
    addUserMock.mockResolvedValue({ id: userId })
    vi.spyOn(crypto, 'randomUUID')
      .mockReturnValueOnce('aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa')
      .mockReturnValueOnce('bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb')
    const { result } = renderHook(() => useAddClientUser())
    const firstInput = { email: 'first@example.test', password: 'StrongPass1' }
    const changedInput = { email: 'changed@example.test', password: 'ChangedPass1' }

    await act(async () => { await result.current.run(firstInput) })
    await act(async () => { await result.current.run(changedInput) })

    expect(addUserMock.mock.calls.map((call) => call[1])).toEqual([
      'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
      'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb',
    ])
    expect(addUserMock.mock.calls.map((call) => call[0])).toEqual([firstInput, changedInput])
  })

  it('fails closed when secure UUID generation is unavailable', async () => {
    const originalCrypto = globalThis.crypto
    vi.stubGlobal('crypto', {})
    const { result } = renderHook(() => useAddClientUser())

    await act(async () => {
      await expect(result.current.run({ email: 'client@example.test', password: 'StrongPass1' })).resolves.toBeNull()
    })
    expect(result.current.error).toEqual({ kind: 'unknown' })
    expect(addUserMock).not.toHaveBeenCalled()
    vi.stubGlobal('crypto', originalCrypto)
  })

  it('runs one command, reloads authoritative state and records success', async () => {
    const reload = vi.fn().mockResolvedValue(undefined)
    const command = vi.fn().mockResolvedValue(undefined)
    const { result } = renderHook(() => useClientCommands(reload))

    await act(async () => {
      await expect(result.current.run('user:block', command, 'Blocked')).resolves.toBe(true)
    })
    expect(command).toHaveBeenCalledTimes(1)
    expect(reload).toHaveBeenCalledTimes(1)
    expect(result.current.notice).toBe('Blocked')
    expect(result.current.pendingKey).toBeNull()
  })

  it('keeps committed success distinct from reload failure and retries reload only', async () => {
    const reload = vi.fn()
      .mockRejectedValueOnce(passwordBearingTransportError({
        field: 'password',
        secret: 'NeverStored1',
      }))
      .mockResolvedValueOnce(undefined)
    const command = vi.fn().mockResolvedValue({ revokedSessions: 1 })
    const { result } = renderHook(() => useClientCommands(reload))

    await act(async () => {
      await expect(result.current.run('user:reset-totp', command, 'Authenticator reset')).resolves.toBe(true)
    })

    expect(command).toHaveBeenCalledTimes(1)
    expect(reload).toHaveBeenCalledTimes(1)
    expect(result.current.notice).toBe('Authenticator reset')
    expect(result.current.error).toBeNull()
    expect(result.current.syncError).toEqual({ kind: 'network' })
    expect(JSON.stringify(result.current)).not.toContain('NeverStored1')

    await act(async () => {
      await expect(result.current.retryReload()).resolves.toBe(true)
    })
    expect(command).toHaveBeenCalledTimes(1)
    expect(reload).toHaveBeenCalledTimes(2)
    expect(result.current.notice).toBe('Authenticator reset')
    expect(result.current.syncError).toBeNull()
  })

  it('keeps committed success when reload-only retry also fails', async () => {
    const reload = vi.fn()
      .mockRejectedValueOnce({ kind: 'network', requestId: 'sync-first' })
      .mockRejectedValueOnce({ kind: 'timeout', requestId: 'sync-second' })
    const command = vi.fn().mockResolvedValue(undefined)
    const { result } = renderHook(() => useClientCommands(reload))

    await act(async () => {
      await expect(result.current.run('account:block', command, 'Blocked')).resolves.toBe(true)
      await expect(result.current.retryReload()).resolves.toBe(false)
    })

    expect(command).toHaveBeenCalledTimes(1)
    expect(reload).toHaveBeenCalledTimes(2)
    expect(result.current.notice).toBe('Blocked')
    expect(result.current.error).toBeNull()
    expect(result.current.syncError).toEqual({ kind: 'timeout', requestId: 'sync-second' })
  })

  it('does not mutate UI state on command failure and suppresses concurrency', async () => {
    const pending = deferred<void>()
    const reload = vi.fn()
    const command = vi.fn().mockReturnValue(pending.promise)
    const { result } = renderHook(() => useClientCommands(reload))

    let firstPromise!: Promise<boolean>
    await act(async () => {
      firstPromise = result.current.run('account:archive', command, 'Archived')
      await expect(result.current.run('account:block', command, 'Blocked')).resolves.toBe(false)
    })
    await act(async () => pending.reject({ kind: 'conflict' }))
    await expect(firstPromise).resolves.toBe(false)
    expect(reload).not.toHaveBeenCalled()
    expect(result.current.error).toEqual({ kind: 'conflict' })
    act(() => result.current.clearFeedback())
    expect(result.current.error).toBeNull()
  })
})
