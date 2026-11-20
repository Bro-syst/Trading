import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { StrictMode, type ReactNode } from 'react'
import { QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes, useLocation, useNavigate } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { I18nProvider } from '@/core/i18n/I18nProvider'
import { StaffPage } from '@/modules/Clients/pages/StaffPage'
import { createPortalQueryClient } from '@/core/query/createPortalQueryClient'

vi.mock('@/core/auth/useAuth', () => ({
  useAuth: () => ({
    status: 'authenticated',
    adminUser: { id: 'admin', email: 'admin@example.test', status: 'active' },
    logout: vi.fn().mockResolvedValue(undefined),
  }),
}))

vi.mock('@/modules/Clients/api/clientsApi', () => ({
  listClientUsers: vi.fn(),
  addClientUser: vi.fn(),
  blockClientUser: vi.fn(),
  unblockClientUser: vi.fn(),
  archiveClientUser: vi.fn(),
  revokeClientUserSessions: vi.fn(),
  resetClientUserTotp: vi.fn(),
  replaceClientUserPassword: vi.fn(),
}))

import * as clientsApi from '@/modules/Clients/api/clientsApi'

const mocks = Object.fromEntries(
  Object.entries(clientsApi).map(([key, value]) => [key, value as unknown as ReturnType<typeof vi.fn>]),
) as Record<keyof typeof clientsApi, ReturnType<typeof vi.fn>>

const userId = '22222222-2222-4222-8222-222222222222'
const clientUser = {
  id: userId,
  email: 'member@example.test',
  roleCode: 'client_user' as const,
  status: 'active' as const,
  totpEnabled: true,
  lastLoginAt: null,
  createdAt: '2026-08-28T10:00:00+00:00',
  updatedAt: '2026-08-28T11:00:00+00:00',
}

const routerFutureConfig = { v7_startTransition: true, v7_relativeSplatPath: true } as const

function LocationDisplay() {
  const location = useLocation()
  const navigate = useNavigate()
  return (
    <>
      <output data-testid="location">{location.pathname}{location.search}</output>
      <button type="button" onClick={() => navigate(-1)}>browser-back</button>
      <button
        type="button"
        onClick={() => navigate(`${location.pathname}?offset=100`)}
      >push-users-100</button>
      <button
        type="button"
        onClick={() => navigate(`${location.pathname}?offset=150`)}
      >push-users-150</button>
      <button
        type="button"
        onClick={() => navigate(`${location.pathname}?offset=150`, { replace: true })}
      >replace-users-150</button>
    </>
  )
}

function maybeStrict(children: ReactNode, strict: boolean) {
  return strict ? <StrictMode>{children}</StrictMode> : children
}

function renderStaffPage(entry = `/staff?offset=0`, strict = false) {
  const queryClient = createPortalQueryClient()
  return render(
    maybeStrict(<QueryClientProvider client={queryClient}><I18nProvider>
      <MemoryRouter initialEntries={[entry]} future={routerFutureConfig}>
        <LocationDisplay />
        <Routes>
          <Route path="/staff" element={<StaffPage />} />
        </Routes>
      </MemoryRouter>
    </I18nProvider></QueryClientProvider>, strict),
  )
}

function renderClientsHistory(entries: string[], initialIndex: number, strict = false) {
  const queryClient = createPortalQueryClient()
  return render(
    maybeStrict(<QueryClientProvider client={queryClient}><I18nProvider>
      <MemoryRouter initialEntries={entries} initialIndex={initialIndex} future={routerFutureConfig}>
        <LocationDisplay />
        <Routes>
          <Route path="/staff" element={<StaffPage />} />
        </Routes>
      </MemoryRouter>
    </I18nProvider></QueryClientProvider>, strict),
  )
}

function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (reason?: unknown) => void
  const promise = new Promise<T>((resolvePromise, rejectPromise) => {
    resolve = resolvePromise
    reject = rejectPromise
  })
  return { promise, resolve, reject }
}

function last<T>(values: T[] | undefined) {
  return values?.[values.length - 1]
}

function userQueryCalls() {
  return mocks.listClientUsers.mock.calls.map(([limit, offset]) => [
    limit,
    offset,
  ])
}

function expectNoPaginationMutations() {
  const mutationNames = [
    'addClientUser',
    'blockClientUser',
    'unblockClientUser',
    'archiveClientUser',
    'revokeClientUserSessions',
    'resetClientUserTotp',
    'replaceClientUserPassword',
  ] as const
  for (const name of mutationNames) expect(mocks[name]).not.toHaveBeenCalled()
}

describe('StaffPage scenarios', () => {
  beforeEach(() => {
    Object.values(mocks).forEach((mock) => mock.mockReset())
    vi.restoreAllMocks()
    window.localStorage.clear()
    window.sessionStorage.clear()
    mocks.listClientUsers.mockResolvedValue({ items: [clientUser], total: 1, limit: 50, offset: 0 })
  })

  it('loads detail/users, preserves back offset and maps user state', async () => {
    renderStaffPage(`/staff?offset=0`)

    expect(await screen.findByText('member@example.test')).toBeInTheDocument()
    expect(mocks.listClientUsers).toHaveBeenCalledWith(50, 0, expect.any(AbortSignal))
    expect(screen.getByText('Authenticator enabled').nextElementSibling).toHaveTextContent('Yes')
    expect(screen.getByText('1–1 of 1')).toBeInTheDocument()
  })

  it('normalizes detail offsets and recovers an empty later user page', async () => {
    mocks.listClientUsers.mockImplementation(async (_limit: number, offset: number) => {
      if (offset === 100) return { items: [], total: 55, limit: 50, offset: 100 }
      return { items: [clientUser], total: 55, limit: 50, offset: 50 }
    })
    renderStaffPage(`/staff?offset=100&token=forbidden`)

    expect(await screen.findByText('member@example.test')).toBeInTheDocument()
    expect(userQueryCalls()).toEqual([[50, 100], [50, 50]])
    expect(screen.getByTestId('location')).toHaveTextContent(
      `/staff?offset=50`,
    )
    expect(screen.getByTestId('location')).not.toHaveTextContent('token')
  })

  it('stops alternating-total user correction after one hop per navigation episode', async () => {
    mocks.listClientUsers.mockImplementation(async (_limit: number, offset: number) => ({
      items: [],
      total: offset === 100 ? 75 : 125,
      limit: 50,
      offset,
    }))
    const user = userEvent.setup()
    renderStaffPage(`/staff?offset=100`)

    await waitFor(() => expect(userQueryCalls()).toEqual([
      [50, 100],
      [50, 50],
    ]))
    expect(screen.getByTestId('location')).toHaveTextContent('offset=50')
    expect(await screen.findByText('No users found')).toBeInTheDocument()
    await Promise.resolve()
    expect(mocks.listClientUsers).toHaveBeenCalledTimes(2)

    await user.click(screen.getByRole('button', { name: 'Next' }))
    await waitFor(() => expect(userQueryCalls()).toEqual([
      [50, 100],
      [50, 50],
      [50, 100],
      [50, 50],
    ]))
    expect(screen.getByTestId('location')).toHaveTextContent('offset=50')
  })

  it.each([
    ['PUSH', 'push-users-150'],
    ['REPLACE', 'replace-users-150'],
  ] as const)(
    'binds user correction to the current response before a direct %s episode',
    async (_navigationKind, navigationButton) => {
      const user = userEvent.setup()
      const requests = new Map<number, Array<ReturnType<typeof deferred<{
        items: Array<typeof clientUser>
        total: number
        limit: number
        offset: number
      }>>>>()
      mocks.listClientUsers.mockImplementation((_limit: number, requestedOffset: number) => {
        const request = deferred<{
          items: Array<typeof clientUser>
          total: number
          limit: number
          offset: number
        }>()
        requests.set(requestedOffset, [...(requests.get(requestedOffset) ?? []), request])
        return request.promise
      })
      renderStaffPage(`/staff?offset=50`)

      await waitFor(() => expect(userQueryCalls()).toEqual([[50, 50]]))
      requests.get(50)?.[0].resolve({ items: [], total: 125, limit: 50, offset: 50 })
      await waitFor(() => expect(userQueryCalls()).toEqual([
        [50, 50],
        [50, 100],
      ]))
      requests.get(100)?.[0].resolve({ items: [], total: 75, limit: 50, offset: 100 })
      expect(await screen.findByText('No users found')).toBeInTheDocument()

      await user.click(screen.getByRole('button', { name: navigationButton }))
      await waitFor(() => expect(userQueryCalls()).toEqual([
        [50, 50],
        [50, 100],
        [50, 150],
      ]))
      expect(screen.getByTestId('location')).toHaveTextContent('offset=150')
      expect(screen.queryByText('No users found')).not.toBeInTheDocument()
      await Promise.resolve()
      expect(mocks.listClientUsers).toHaveBeenCalledTimes(3)
      expectNoPaginationMutations()

      requests.get(150)?.[0].resolve({ items: [], total: 75, limit: 50, offset: 150 })
      await waitFor(() => expect(userQueryCalls()).toEqual([
        [50, 50],
        [50, 100],
        [50, 150],
        [50, 50],
      ]))
      requests.get(50)?.[1].resolve({ items: [], total: 125, limit: 50, offset: 50 })
      expect(await screen.findByText('No users found')).toBeInTheDocument()
      await Promise.resolve()
      expect(mocks.listClientUsers).toHaveBeenCalledTimes(4)
      expectNoPaginationMutations()
    },
  )

  it('holds pending user POP until its bound response and stops the new episode after one correction', async () => {
    const user = userEvent.setup()
    const requests = new Map<number, Array<ReturnType<typeof deferred<{
      items: Array<typeof clientUser>
      total: number
      limit: number
      offset: number
    }>>>>()
    mocks.listClientUsers.mockImplementation((_limit: number, requestedOffset: number) => {
      const request = deferred<{ items: Array<typeof clientUser>; total: number; limit: number; offset: number }>()
      requests.set(requestedOffset, [...(requests.get(requestedOffset) ?? []), request])
      return request.promise
    })
    renderClientsHistory([
      `/staff?offset=150`,
      `/staff?offset=50`,
    ], 1)

    await waitFor(() => expect(userQueryCalls()).toEqual([[50, 50]]))
    requests.get(50)?.[0].resolve({ items: [], total: 125, limit: 50, offset: 50 })
    await waitFor(() => expect(userQueryCalls()).toEqual([[50, 50], [50, 100]]))
    requests.get(100)?.[0].resolve({ items: [], total: 75, limit: 50, offset: 100 })
    expect(await screen.findByText('No users found')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'browser-back' }))
    await waitFor(() => expect(userQueryCalls()).toEqual([
      [50, 50],
      [50, 100],
      [50, 150],
    ]))
    expect(screen.getByTestId('location')).toHaveTextContent('offset=150')
    expect(screen.queryByText('No users found')).not.toBeInTheDocument()
    expectNoPaginationMutations()

    requests.get(150)?.[0].resolve({ items: [], total: 75, limit: 50, offset: 150 })
    await waitFor(() => expect(userQueryCalls()).toEqual([
      [50, 50],
      [50, 100],
      [50, 150],
      [50, 50],
    ]))
    requests.get(50)?.[1].resolve({ items: [], total: 125, limit: 50, offset: 50 })
    expect(await screen.findByText('No users found')).toBeInTheDocument()
    await Promise.resolve()
    expect(mocks.listClientUsers).toHaveBeenCalledTimes(4)
    expectNoPaginationMutations()
  })

  it('holds direct user navigation under StrictMode until the bound generation resolves', async () => {
    const user = userEvent.setup()
    const requests = new Map<number, Array<ReturnType<typeof deferred<{
      items: Array<typeof clientUser>
      total: number
      limit: number
      offset: number
    }>>>>()
    mocks.listClientUsers.mockImplementation((_limit: number, requestedOffset: number) => {
      const request = deferred<{ items: Array<typeof clientUser>; total: number; limit: number; offset: number }>()
      requests.set(requestedOffset, [...(requests.get(requestedOffset) ?? []), request])
      return request.promise
    })
    renderStaffPage(`/staff?offset=50`, true)

    await waitFor(() => expect((requests.get(50) ?? []).length).toBeGreaterThanOrEqual(2))
    last(requests.get(50))?.resolve({ items: [], total: 125, limit: 50, offset: 50 })
    await waitFor(() => expect(requests.get(100)).toHaveLength(1))
    requests.get(100)?.[0].resolve({ items: [], total: 75, limit: 50, offset: 100 })
    expect(await screen.findByText('No users found')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'push-users-150' }))
    await waitFor(() => expect(requests.get(150)).toHaveLength(1))
    const beforeBound = userQueryCalls().map((call) => call[1])
    expect(beforeBound.slice(-1)).toEqual([150])
    expect(screen.queryByText('No users found')).not.toBeInTheDocument()
    requests.get(50)?.[0].resolve({ items: [clientUser], total: 1, limit: 50, offset: 50 })
    await Promise.resolve()
    expect(userQueryCalls().map((call) => call[1])).toEqual(beforeBound)

    requests.get(150)?.[0].resolve({ items: [], total: 75, limit: 50, offset: 150 })
    await waitFor(() => expect((requests.get(50) ?? []).length).toBeGreaterThanOrEqual(3))
    last(requests.get(50))?.resolve({ items: [], total: 125, limit: 50, offset: 50 })
    expect(await screen.findByText('No users found')).toBeInTheDocument()
    expectNoPaginationMutations()
  })

  it.each([
    ['offset', { items: [clientUser], total: 1, limit: 50, offset: 50 }],
    ['limit', { items: [clientUser], total: 1, limit: 25, offset: 150 }],
  ] as const)('rejects a user page with mismatched echoed %s until explicit retry', async (_field, page) => {
    const user = userEvent.setup()
    mocks.listClientUsers
      .mockResolvedValueOnce(page)
      .mockResolvedValueOnce({ items: [clientUser], total: 151, limit: 50, offset: 150 })
    renderStaffPage(`/staff?offset=150`)

    expect(await screen.findByText('The server returned an invalid page. Retry the current page.')).toBeInTheDocument()
    expect(screen.queryByText('member@example.test')).not.toBeInTheDocument()
    expect(screen.getByTestId('location')).toHaveTextContent('offset=150')
    expect(mocks.listClientUsers).toHaveBeenCalledTimes(1)
    expectNoPaginationMutations()

    await user.click(screen.getByRole('button', { name: 'Retry' }))
    expect(await screen.findByText('member@example.test')).toBeInTheDocument()
    expect(userQueryCalls()).toEqual([
      [50, 150],
      [50, 150],
    ])
  })

  it('ignores out-of-order user generations after 50 to 100 to 150 PUSH navigation', async () => {
    const user = userEvent.setup()
    const request50 = deferred<{ items: Array<typeof clientUser>; total: number; limit: number; offset: number }>()
    const request100 = deferred<{ items: Array<typeof clientUser>; total: number; limit: number; offset: number }>()
    const request150 = deferred<{ items: Array<typeof clientUser>; total: number; limit: number; offset: number }>()
    mocks.listClientUsers.mockImplementation((_limit: number, requestedOffset: number) => {
      if (requestedOffset === 50) return request50.promise
      if (requestedOffset === 100) return request100.promise
      return request150.promise
    })
    renderStaffPage(`/staff?offset=50`)

    await waitFor(() => expect(mocks.listClientUsers).toHaveBeenCalledWith(50, 50, expect.any(AbortSignal)))
    await user.click(screen.getByRole('button', { name: 'push-users-100' }))
    await waitFor(() => expect(mocks.listClientUsers).toHaveBeenCalledWith(50, 100, expect.any(AbortSignal)))
    await user.click(screen.getByRole('button', { name: 'push-users-150' }))
    await waitFor(() => expect(mocks.listClientUsers).toHaveBeenCalledWith(50, 150, expect.any(AbortSignal)))

    request150.resolve({
      items: [{ ...clientUser, email: 'latest@example.test' }],
      total: 151,
      limit: 50,
      offset: 150,
    })
    expect(await screen.findByText('latest@example.test')).toBeInTheDocument()
    request100.reject({ kind: 'server', code: 'validation_error' })
    request50.resolve({ items: [clientUser], total: 75, limit: 50, offset: 50 })
    await Promise.resolve()

    expect(screen.getByTestId('location')).toHaveTextContent('offset=150')
    expect(screen.getByText('latest@example.test')).toBeInTheDocument()
    expect(screen.queryByText('member@example.test')).not.toBeInTheDocument()
    expect(mocks.listClientUsers).toHaveBeenCalledTimes(3)
    expectNoPaginationMutations()
  })

  it('keeps user correction bounded under StrictMode effect replay', async () => {
    mocks.listClientUsers.mockImplementation(async (_limit: number, requestedOffset: number) => ({
      items: [],
      total: requestedOffset === 100 ? 75 : 125,
      limit: 50,
      offset: requestedOffset,
    }))
    renderStaffPage(`/staff?offset=100`, true)

    await waitFor(() => expect(screen.getByTestId('location')).toHaveTextContent('offset=50'))
    await Promise.resolve()
    const offsets = userQueryCalls().map((call) => call[1])
    expect(offsets.filter((value) => value === 50)).toHaveLength(1)
    expect(offsets.length).toBeLessThanOrEqual(3)
    expectNoPaginationMutations()
  })

  it('canonicalizes an invalid offset and loads the first staff page', async () => {
    renderStaffPage('/staff?offset=invalid&accountId=obsolete')

    expect(await screen.findByText('member@example.test')).toBeInTheDocument()
    expect(screen.getByTestId('location')).toHaveTextContent('/staff?offset=0')
    expect(mocks.listClientUsers).toHaveBeenCalledWith(50, 0, expect.any(AbortSignal))
  })

  it('keeps the staff form open after rejected creation and clears the submitted password', async () => {
    const user = userEvent.setup()
    mocks.addClientUser.mockRejectedValue({
      kind: 'conflict',
      code: 'client_user_email_exists',
      requestId: 'req-add-staff',
    })
    renderStaffPage()

    await screen.findByText('member@example.test')
    await user.click(screen.getByRole('button', { name: 'Add user' }))
    await user.type(screen.getByRole('textbox', { name: 'Employee email' }), 'member@example.test')
    await user.type(screen.getByLabelText('Initial password'), 'StrongPass1')
    await user.type(screen.getByLabelText('Confirm password'), 'StrongPass1')
    await user.click(screen.getByRole('button', { name: 'Add user' }))

    expect(await screen.findByText('req-add-staff')).toBeInTheDocument()
    expect(screen.getByLabelText('Initial password')).toHaveValue('')
    expect(screen.getByRole('textbox', { name: 'Employee email' })).toHaveValue('member@example.test')
    expect(mocks.listClientUsers).toHaveBeenCalledTimes(1)
  })

  it('adds a user and resets userOffset to zero before the authoritative refetch', async () => {
    const user = userEvent.setup()
    mocks.listClientUsers.mockImplementation(async (_limit: number, offset: number) => ({
      items: offset === 50 ? [clientUser] : [{ ...clientUser, email: 'new@example.test' }],
      total: 51,
      limit: 50,
      offset,
    }))
    mocks.addClientUser.mockResolvedValue({ ...clientUser, email: 'new@example.test' })
    vi.spyOn(crypto, 'randomUUID').mockReturnValue('bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb')
    renderStaffPage(`/staff?offset=50`)

    await screen.findByText('member@example.test')
    await user.click(screen.getByRole('button', { name: 'Add user' }))
    await user.type(screen.getByRole('textbox', { name: 'Employee email' }), 'new@example.test')
    await user.type(screen.getByLabelText('Initial password'), 'StrongPass1')
    await user.type(screen.getByLabelText('Confirm password'), 'StrongPass1')
    await user.click(screen.getByRole('button', { name: 'Add user' }))

    expect(await screen.findByText('new@example.test')).toBeInTheDocument()
    expect(mocks.addClientUser).toHaveBeenCalledWith(
      { email: 'new@example.test', password: 'StrongPass1' },
      'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb',
    )
    expect(screen.getByTestId('location')).toHaveTextContent(
      `/staff?offset=0`,
    )
  })

  it('starts one fresh add-user episode when userOffset is already zero', async () => {
    const user = userEvent.setup()
    mocks.listClientUsers
      .mockResolvedValueOnce({ items: [clientUser], total: 1, limit: 50, offset: 0 })
      .mockResolvedValueOnce({
        items: [{ ...clientUser, email: 'new-zero@example.test' }],
        total: 1,
        limit: 50,
        offset: 0,
      })
    mocks.addClientUser.mockResolvedValue({ ...clientUser, email: 'new-zero@example.test' })
    renderStaffPage(`/staff?offset=0`)

    await screen.findByText('member@example.test')
    await user.click(screen.getByRole('button', { name: 'Add user' }))
    await user.type(screen.getByRole('textbox', { name: 'Employee email' }), 'new-zero@example.test')
    await user.type(screen.getByLabelText('Initial password'), 'StrongPass1')
    await user.type(screen.getByLabelText('Confirm password'), 'StrongPass1')
    await user.click(screen.getByRole('button', { name: 'Add user' }))

    expect(await screen.findByText('new-zero@example.test')).toBeInTheDocument()
    expect(userQueryCalls()).toEqual([
      [50, 0],
      [50, 0],
    ])
    expect(screen.getByTestId('location')).toHaveTextContent('offset=0')
  })

  it.each([
    ['block', 'active', 'Block', 'blockClientUser'],
    ['archive', 'active', 'Archive', 'archiveClientUser'],
    ['revoke-sessions', 'active', 'Revoke sessions', 'revokeClientUserSessions'],
    ['reset-totp', 'active', 'Reset authenticator', 'resetClientUserTotp'],
    ['unblock', 'blocked', 'Unblock', 'unblockClientUser'],
  ] as const)('dispatches confirmed user %s and refetches current detail', async (_action, status, label, mockName) => {
    const user = userEvent.setup()
    mocks.listClientUsers.mockResolvedValue({
      items: [{ ...clientUser, status }], total: 1, limit: 50, offset: 0,
    })
    mocks[mockName].mockResolvedValue({ targetType: 'client_user', id: userId, status, revokedSessions: 0 })
    renderStaffPage()

    const card = (await screen.findByText('member@example.test')).closest('article') as HTMLElement
    await user.click(within(card).getByRole('button', { name: label }))
    await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: label }))
    await waitFor(() => expect(mocks[mockName]).toHaveBeenCalledWith(userId))
    expect(mocks.listClientUsers).toHaveBeenCalledTimes(2)
  })

  it('replaces a user password as a fresh confirmed command and clears it before transport settles', async () => {
    const user = userEvent.setup()
    mocks.replaceClientUserPassword.mockResolvedValue({
      targetType: 'client_user', id: userId, result: 'password_replaced', revokedSessions: 1,
    })
    renderStaffPage()

    const card = (await screen.findByText('member@example.test')).closest('article') as HTMLElement
    await user.click(within(card).getByRole('button', { name: 'Replace password' }))
    const dialog = screen.getByRole('dialog')
    const newPassword = within(dialog).getByLabelText('New password')
    await waitFor(() => expect(newPassword).toHaveFocus())
    await user.type(newPassword, 'FreshStrong1')
    await user.type(within(dialog).getByLabelText('Confirm password'), 'FreshStrong1')
    await user.click(within(dialog).getByRole('button', { name: 'Replace password' }))

    await waitFor(() => expect(mocks.replaceClientUserPassword).toHaveBeenCalledWith(userId, 'FreshStrong1'))
    expect(await screen.findByText('Client user password was replaced and sessions were revoked.')).toBeInTheDocument()
    expect(JSON.stringify(window.localStorage)).not.toContain('FreshStrong1')
  })

  it.each([
    {
      flow: 'user session revoke',
      label: 'Revoke sessions',
      mockName: 'revokeClientUserSessions',
      notice: 'Client user sessions were revoked.',
      target: 'user',
    },
    {
      flow: 'user TOTP reset',
      label: 'Reset authenticator',
      mockName: 'resetClientUserTotp',
      notice: 'Client user authenticator state was reset and sessions were revoked.',
      target: 'user',
    },
    {
      flow: 'user password replacement',
      label: 'Replace password',
      mockName: 'replaceClientUserPassword',
      notice: 'Client user password was replaced and sessions were revoked.',
      target: 'password',
    },
  ] as const)('keeps committed $flow distinct when synchronization fails', async ({
    label,
    mockName,
    notice,
    target,
  }) => {
    const user = userEvent.setup()
    const page = { items: [clientUser], limit: 50, offset: 0, total: 1 }
    mocks.listClientUsers.mockReset().mockResolvedValueOnce(page)
      .mockRejectedValueOnce({ kind: 'network', requestId: 'sync-request-safe' })
      .mockResolvedValue(page)
    mocks[mockName].mockResolvedValue({
      targetType: 'client_user',
      id: userId,
      status: 'active',
      revokedSessions: 1,
      ...(target === 'password' ? { result: 'password_replaced' } : {}),
    })
    renderStaffPage()

    const card = (await screen.findByText('member@example.test')).closest('article') as HTMLElement
    const actionButton = within(card).getByRole('button', { name: label })
    await user.click(actionButton)
    const dialog = screen.getByRole('dialog')
    if (target === 'password') {
      await user.type(within(dialog).getByLabelText('New password'), 'FreshStrong1')
      await user.type(within(dialog).getByLabelText('Confirm password'), 'FreshStrong1')
    }
    await user.click(within(dialog).getByRole('button', { name: label }))

    expect(await screen.findByText(notice)).toBeInTheDocument()
    expect(screen.getByText(/command succeeded, but the latest server state could not be loaded/i)).toBeInTheDocument()
    expect(screen.getAllByText('sync-request-safe')).toHaveLength(2)
    expect(mocks[mockName]).toHaveBeenCalledTimes(1)

    await user.click(screen.getByRole('button', { name: 'Reload authoritative state' }))
    await waitFor(() => {
      expect(screen.queryByText(/command succeeded, but the latest server state could not be loaded/i)).not.toBeInTheDocument()
    })
    expect(mocks[mockName]).toHaveBeenCalledTimes(1)
    expect(mocks.listClientUsers).toHaveBeenCalledTimes(3)
  })

  it('cancels add-user and changes the users page through URL state', async () => {
    const user = userEvent.setup()
    mocks.listClientUsers.mockImplementation(async (_limit: number, offset: number) => ({
      items: [clientUser], total: 101, limit: 50, offset,
    }))
    renderStaffPage(`/staff?offset=50`)

    await screen.findByText('member@example.test')
    await user.click(screen.getByRole('button', { name: 'Add user' }))
    await user.type(screen.getByLabelText('Initial password'), 'StrongPass1')
    await user.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(screen.queryByText('Add client user')).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Next' }))
    await waitFor(() => expect(screen.getByTestId('location')).toHaveTextContent('offset=100'))
    expect(mocks.listClientUsers).toHaveBeenLastCalledWith(
      50,
      100,
      expect.any(AbortSignal),
    )
    await user.click(screen.getByRole('button', { name: 'browser-back' }))
    await waitFor(() => {
      expect(screen.getByTestId('location')).toHaveTextContent('offset=50')
      expect(mocks.listClientUsers).toHaveBeenLastCalledWith(
          50,
        50,
        expect.any(AbortSignal),
      )
    })
  })

  it('keeps authoritative UI on command conflict and offers explicit reload', async () => {
    const user = userEvent.setup()
    mocks.blockClientUser.mockRejectedValue({
      kind: 'conflict',
      code: 'client_invalid_status_transition',
      message: 'raw database state',
    })
    renderStaffPage()

    await screen.findByText('member@example.test')
    await user.click(screen.getAllByRole('button', { name: 'Block' })[0])
    await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Block' }))

    expect(await screen.findByText(/record changed or this status transition/i)).toBeInTheDocument()
    expect(screen.queryByText('raw database state')).not.toBeInTheDocument()
    expect(screen.getAllByRole('button', { name: 'Block' }).length).toBeGreaterThan(0)
    expect(screen.getByRole('button', { name: 'Reload authoritative state' })).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Reload authoritative state' }))
  })

  it('retries user collection errors and keeps support details safe', async () => {
    const user = userEvent.setup()
    mocks.listClientUsers
      .mockRejectedValueOnce({ kind: 'server', code: 'validation_error', requestId: 'safe-request' })
      .mockResolvedValueOnce({ items: [], total: 0, limit: 50, offset: 0 })
    renderStaffPage()

    expect(await screen.findByText('Could not load users')).toBeInTheDocument()
    expect(screen.getByText('safe-request')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Retry' }))
    expect(await screen.findByText('No users found')).toBeInTheDocument()
  })
})
