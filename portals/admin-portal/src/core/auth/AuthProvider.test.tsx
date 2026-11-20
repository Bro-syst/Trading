import { act, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { AuthProvider } from '@/core/auth/AuthProvider'
import { emitAuthUnauthorized } from '@/core/auth/authEvents'
import { useAuth } from '@/core/auth/useAuth'
import { createPortalQueryClient } from '@/core/query/createPortalQueryClient'

const getCurrentAdminUserMock = vi.fn()
const refreshMock = vi.fn()
const loginMock = vi.fn()
const verifyTotpMock = vi.fn()
const logoutMock = vi.fn()

vi.mock('@/core/auth/authService', () => ({
  authService: {
    getCurrentAdminUser: (...args: unknown[]) => getCurrentAdminUserMock(...args),
    refresh: (...args: unknown[]) => refreshMock(...args),
    login: (...args: unknown[]) => loginMock(...args),
    verifyTotp: (...args: unknown[]) => verifyTotpMock(...args),
    logout: (...args: unknown[]) => logoutMock(...args),
  },
}))

const routerFutureConfig = {
  v7_startTransition: true,
  v7_relativeSplatPath: true,
} as const

function Probe() {
  const { status, adminUser, login, verifyTotp, logout, retryBootstrap } = useAuth()
  return (
    <div>
      <span>{`${status}:${adminUser?.email ?? '-'}`}</span>
      <button type="button" onClick={() => { void login('admin@example.test', 'Secret123!') }}>login</button>
      <button type="button" onClick={() => { void verifyTotp('opaque-admin-challenge-token', '123456') }}>verify</button>
      <button type="button" onClick={() => { void retryBootstrap() }}>retry-bootstrap</button>
      <button type="button" onClick={() => { void logout().catch(() => undefined) }}>logout</button>
    </div>
  )
}

function renderProvider(route = '/') {
  const queryClient = createPortalQueryClient()
  const mounted = render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[route]} future={routerFutureConfig}>
        <AuthProvider>
          <Probe />
        </AuthProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return { ...mounted, queryClient }
}

describe('AuthProvider', () => {
  beforeEach(() => {
    getCurrentAdminUserMock.mockReset()
    refreshMock.mockReset()
    loginMock.mockReset()
    verifyTotpMock.mockReset()
    logoutMock.mockReset()
    getCurrentAdminUserMock.mockRejectedValue({ kind: 'unauthorized', status: 401 })
  })

  it('becomes anonymous only for a confirmed bootstrap 401', async () => {
    renderProvider('/')
    expect(await screen.findByText('anonymous:-')).toBeInTheDocument()
    expect(getCurrentAdminUserMock).toHaveBeenCalledTimes(1)
  })

  it.each([
    ['locked status', { kind: 'locked', status: 423, message: 'LOCKED_BACKEND_SECRET' }],
    ['inactive admin code', { kind: 'forbidden', status: 403, code: 'admin_account_inactive', message: 'INACTIVE_BACKEND_SECRET' }],
    ['inactive auth account code', { kind: 'forbidden', status: 403, code: 'admin_auth_account_inactive', message: 'AUTH_ACCOUNT_SECRET' }],
  ])('keeps %s bootstrap outcome distinct from anonymous', async (_caseName, error) => {
    getCurrentAdminUserMock.mockRejectedValue(error)
    renderProvider('/')

    expect(await screen.findByText('blocked:-')).toBeInTheDocument()
    expect(document.body).not.toHaveTextContent('BACKEND_SECRET')
    expect(document.body).not.toHaveTextContent('AUTH_ACCOUNT_SECRET')
  })

  it('lets the in-flight bootstrap classify a locked response despite the centralized auth event', async () => {
    getCurrentAdminUserMock.mockImplementation(async () => {
      emitAuthUnauthorized()
      throw { kind: 'locked', status: 423, code: 'account_locked', message: 'LOCK_EVENT_SECRET' }
    })

    renderProvider('/')

    expect(await screen.findByText('blocked:-')).toBeInTheDocument()
    expect(document.body).not.toHaveTextContent('LOCK_EVENT_SECRET')
  })

  it.each([
    ['network', { kind: 'network', message: 'NETWORK_BACKEND_SECRET' }],
    ['timeout', { kind: 'timeout', message: 'TIMEOUT_BACKEND_SECRET' }],
    ['server 500', { kind: 'server', status: 500, message: 'SERVER_BACKEND_SECRET' }],
    ['malformed response', new Error('MALFORMED_RESPONSE_SECRET')],
  ])('maps %s bootstrap failure to unavailable without leaking details', async (_caseName, error) => {
    getCurrentAdminUserMock.mockRejectedValue(error)
    renderProvider('/')

    expect(await screen.findByText('unavailable:-')).toBeInTheDocument()
    expect(document.body.textContent).not.toMatch(/BACKEND_SECRET|RESPONSE_SECRET/)
  })

  it('treats an unconfirmed session payload as unavailable instead of authenticated', async () => {
    getCurrentAdminUserMock.mockResolvedValue({
      adminUser: {
        id: 'admin_unconfirmed',
        email: 'unconfirmed@example.test',
        role: 'platform_admin',
        status: 'inactive',
        lastLoginAt: null,
      },
      authState: {
        authenticated: false,
        verificationRequired: true,
        criticalActionsAllowed: false,
      },
    })

    renderProvider('/')

    expect(await screen.findByText('unavailable:-')).toBeInTheDocument()
    expect(screen.queryByText(/authenticated:unconfirmed/)).not.toBeInTheDocument()
  })

  it('retries an unavailable bootstrap and restores the authoritative session', async () => {
    getCurrentAdminUserMock
      .mockRejectedValueOnce({ kind: 'timeout', message: 'RETRY_SECRET' })
      .mockResolvedValueOnce({
        adminUser: {
          id: 'admin_456',
          email: 'restored@example.test',
          role: 'platform_admin',
          status: 'active',
          lastLoginAt: null,
        },
        authState: {
          authenticated: true,
          verificationRequired: false,
          criticalActionsAllowed: true,
        },
      })

    const user = userEvent.setup()
    renderProvider('/')
    expect(await screen.findByText('unavailable:-')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'retry-bootstrap' }))

    expect(await screen.findByText('authenticated:restored@example.test')).toBeInTheDocument()
    expect(getCurrentAdminUserMock).toHaveBeenCalledTimes(2)
    expect(document.body).not.toHaveTextContent('RETRY_SECRET')
  })

  it('starts authenticated when current user bootstrap succeeds', async () => {
    getCurrentAdminUserMock.mockResolvedValue({
      adminUser: {
        id: 'admin_123',
        email: 'admin@example.test',
        role: 'platform_admin',
        status: 'active',
        lastLoginAt: null,
      },
      authState: {
        authenticated: true,
        verificationRequired: false,
        criticalActionsAllowed: true,
      },
    })

    renderProvider('/')
    expect(await screen.findByText('authenticated:admin@example.test')).toBeInTheDocument()
  })

  it('switches to anonymous on unauthorized event', async () => {
    getCurrentAdminUserMock.mockResolvedValue({
      adminUser: {
        id: 'admin_123',
        email: 'admin@example.test',
        role: 'platform_admin',
        status: 'active',
        lastLoginAt: null,
      },
      authState: {
        authenticated: true,
        verificationRequired: false,
        criticalActionsAllowed: true,
      },
    })

    renderProvider('/')
    expect(await screen.findByText('authenticated:admin@example.test')).toBeInTheDocument()

    act(() => {
      emitAuthUnauthorized()
    })

    await waitFor(() => {
      expect(screen.getByText('anonymous:-')).toBeInTheDocument()
    })
  })

  it('clears auth-owned identity when logout starts a new auth generation', async () => {
    getCurrentAdminUserMock.mockResolvedValue({
      adminUser: {
        id: 'admin_123',
        email: 'admin@example.test',
        role: 'platform_admin',
        status: 'active',
        lastLoginAt: null,
      },
      authState: {
        authenticated: true,
        verificationRequired: false,
        criticalActionsAllowed: true,
      },
    })
    logoutMock.mockRejectedValue(new Error('logout unavailable'))

    const user = userEvent.setup()
    const { queryClient } = renderProvider('/')
    expect(await screen.findByText('authenticated:admin@example.test')).toBeInTheDocument()
    queryClient.setQueryData(['private-admin-state'], { secret: 'must-be-removed' })
    await user.click(screen.getByRole('button', { name: 'logout' }))

    expect(await screen.findByText('anonymous:-')).toBeInTheDocument()
    expect(queryClient.getQueryData(['private-admin-state'])).toBeUndefined()
  })

  it('clears private server state before accepting a different administrator identity', async () => {
    getCurrentAdminUserMock.mockResolvedValue({
      adminUser: {
        id: 'admin_123',
        email: 'first@example.test',
        role: 'platform_admin',
        status: 'active',
        lastLoginAt: null,
      },
      authState: {
        authenticated: true,
        verificationRequired: false,
        criticalActionsAllowed: true,
      },
    })
    loginMock.mockResolvedValue({
      kind: 'authenticated',
      adminUser: {
        id: 'admin_456',
        email: 'second@example.test',
        role: 'platform_admin',
        status: 'active',
        lastLoginAt: null,
      },
      authState: {
        authenticated: true,
        verificationRequired: false,
        criticalActionsAllowed: true,
      },
    })

    const user = userEvent.setup()
    const { queryClient } = renderProvider('/')
    expect(await screen.findByText('authenticated:first@example.test')).toBeInTheDocument()
    queryClient.setQueryData(['private-admin-state'], { secret: 'first-admin-only' })
    await user.click(screen.getByRole('button', { name: 'login' }))

    expect(await screen.findByText('authenticated:second@example.test')).toBeInTheDocument()
    expect(queryClient.getQueryData(['private-admin-state'])).toBeUndefined()
  })

  it('stays anonymous for a TOTP challenge and authenticates only after verify', async () => {
    getCurrentAdminUserMock.mockRejectedValue({ kind: 'unauthorized', status: 401 })
    loginMock.mockResolvedValue({
      kind: 'totp_required',
      challengeToken: 'opaque-admin-challenge-token',
      expiresAt: '2030-01-01T00:00:00Z',
    })
    verifyTotpMock.mockResolvedValue({
      adminUser: {
        id: 'admin_123',
        email: 'admin@example.test',
        role: 'platform_admin',
        status: 'active',
        lastLoginAt: null,
      },
      authState: {
        authenticated: true,
        verificationRequired: false,
        criticalActionsAllowed: true,
      },
    })

    const user = userEvent.setup()
    renderProvider('/')
    expect(await screen.findByText('anonymous:-')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'login' }))
    expect(await screen.findByText('anonymous:-')).toBeInTheDocument()
    expect(loginMock).toHaveBeenCalledWith('admin@example.test', 'Secret123!')

    await user.click(screen.getByRole('button', { name: 'verify' }))
    expect(await screen.findByText('authenticated:admin@example.test')).toBeInTheDocument()
    expect(verifyTotpMock).toHaveBeenCalledWith(
      'opaque-admin-challenge-token',
      '123456',
    )
  })
})
