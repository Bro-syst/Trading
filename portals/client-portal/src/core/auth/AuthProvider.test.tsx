import { act, render as testingRender, screen, waitFor } from '@testing-library/react'
import type { ReactElement } from 'react'
import { QueryClientProvider } from '@tanstack/react-query'
import { createPortalQueryClient } from '@/core/query/createPortalQueryClient'
import { AuthProvider } from './AuthProvider'
import { useAuth } from './useAuth'
import { emitUnauthorized, getCsrfCookieName } from './authRuntime'

const api = vi.hoisted(() => ({
  current: vi.fn(),
  refresh: vi.fn(),
  login: vi.fn(),
  verifyTotp: vi.fn(),
  logout: vi.fn(),
  logoutAll: vi.fn(),
}))

vi.mock('@/core/api/clientApi', () => ({ clientApi: api }))

const session = {
  kind: 'authenticated' as const,
  user: { userId: 'u1', clientAccountId: 'a1', email: 'client@example.test', roleCode: 'client_admin' as const },
  csrfCookieName: 'runtime_client_csrf',
}

let latest: ReturnType<typeof useAuth>
function Probe() {
  latest = useAuth()
  return (
    <div>
      {latest.status}:{latest.user?.email ?? 'none'}
    </div>
  )
}

function render(ui: ReactElement) {
  const queryClient = createPortalQueryClient()
  const mounted = testingRender(<QueryClientProvider client={queryClient}>{ui}</QueryClientProvider>)
  return { ...mounted, queryClient }
}

describe('AuthProvider client session state', () => {
  beforeEach(() => {
    Object.values(api).forEach((mock) => mock.mockReset())
    api.current.mockRejectedValue({ kind: 'unauthorized', status: 401 })
  })

  test('bootstraps only from the backend and stores the runtime CSRF name in memory', async () => {
    api.current.mockResolvedValue(session)
    render(
      <AuthProvider>
        <Probe />
      </AuthProvider>,
    )
    expect(screen.getByText('loading:none')).toBeInTheDocument()
    await screen.findByText('authenticated:client@example.test')
    expect(getCsrfCookieName()).toBe('runtime_client_csrf')
    expect(localStorage.getItem('runtime_client_csrf')).toBeNull()
  })

  test('distinguishes anonymous, blocked and safely unavailable bootstrap states', async () => {
    const { unmount } = render(
      <AuthProvider>
        <Probe />
      </AuthProvider>,
    )
    await screen.findByText('anonymous:none')
    unmount()

    api.current.mockRejectedValue({ kind: 'locked', status: 423, code: 'client_login_temporarily_locked' })
    const blocked = render(
      <AuthProvider>
        <Probe />
      </AuthProvider>,
    )
    await screen.findByText('blocked:none')
    blocked.unmount()

    api.current.mockRejectedValue({ kind: 'network' })
    render(
      <AuthProvider>
        <Probe />
      </AuthProvider>,
    )
    await screen.findByText('unavailable:none')
  })

  test('does not authenticate on TOTP-required login and authenticates only after verify', async () => {
    const { queryClient } = render(
      <AuthProvider>
        <Probe />
      </AuthProvider>,
    )
    await screen.findByText('anonymous:none')
    queryClient.setQueryData(['private-client-state'], { secret: 'stale-browser-state' })
    api.login.mockResolvedValue({
      kind: 'totp_required',
      challengeToken: 'opaque-memory-token',
      expiresAt: '2030-01-01T00:00:00Z',
    })
    let result: Awaited<ReturnType<typeof latest.login>> | undefined
    await act(async () => {
      result = await latest.login('client@example.test', 'password')
    })
    expect(result).toMatchObject({ kind: 'totp_required' })
    expect(screen.getByText('anonymous:none')).toBeInTheDocument()
    expect(localStorage.length).toBe(1)
    expect(localStorage.getItem('otc_client_portal:last_login_email')).toBe('client@example.test')
    expect(JSON.stringify(localStorage)).not.toContain('opaque-memory-token')
    expect(queryClient.getQueryData(['private-client-state'])).toBeUndefined()

    api.verifyTotp.mockResolvedValue(session)
    await act(async () => {
      await latest.verifyTotp('opaque-memory-token', '123456')
    })
    expect(screen.getByText('authenticated:client@example.test')).toBeInTheDocument()
  })

  test('clears authenticated state on unauthorized and even when logout fails', async () => {
    api.current.mockResolvedValue(session)
    const { queryClient } = render(
      <AuthProvider>
        <Probe />
      </AuthProvider>,
    )
    await screen.findByText('authenticated:client@example.test')
    queryClient.setQueryData(['private-client-state'], { secret: 'must-be-removed' })
    act(() => emitUnauthorized())
    expect(screen.getByText('anonymous:none')).toBeInTheDocument()
    expect(queryClient.getQueryData(['private-client-state'])).toBeUndefined()

    api.login.mockResolvedValue(session)
    await act(async () => {
      await latest.login('client@example.test', 'password')
    })
    queryClient.setQueryData(['private-client-state'], { secret: 'must-also-be-removed' })
    api.logout.mockRejectedValue({ kind: 'network' })
    await act(async () => {
      await latest.logout()
    })
    expect(screen.getByText('anonymous:none')).toBeInTheDocument()
    expect(queryClient.getQueryData(['private-client-state'])).toBeUndefined()
  })

  test('clears private server state before accepting another client identity', async () => {
    api.current.mockResolvedValue(session)
    const { queryClient } = render(
      <AuthProvider>
        <Probe />
      </AuthProvider>,
    )
    await screen.findByText('authenticated:client@example.test')
    queryClient.setQueryData(['private-client-state'], { secret: 'first-user-only' })
    api.login.mockResolvedValue({
      ...session,
      user: { ...session.user, userId: 'u2', email: 'other@example.test' },
    })

    await act(async () => {
      await latest.login('other@example.test', 'password')
    })
    expect(screen.getByText('authenticated:other@example.test')).toBeInTheDocument()
    expect(queryClient.getQueryData(['private-client-state'])).toBeUndefined()
  })

  test('logout-all returns the count and clears the session', async () => {
    api.current.mockResolvedValue(session)
    api.logoutAll.mockResolvedValue(4)
    render(
      <AuthProvider>
        <Probe />
      </AuthProvider>,
    )
    await screen.findByText('authenticated:client@example.test')
    await act(async () => {
      await expect(latest.logoutAll()).resolves.toBe(4)
    })
    await waitFor(() => expect(screen.getByText('anonymous:none')).toBeInTheDocument())
  })

  test('supports direct authenticated login, retry bootstrap and safe rejected verification', async () => {
    api.current.mockRejectedValueOnce({ kind: 'network' }).mockResolvedValueOnce(session)
    render(
      <AuthProvider>
        <Probe />
      </AuthProvider>,
    )
    await screen.findByText('unavailable:none')
    await act(async () => {
      await latest.retryBootstrap()
    })
    expect(screen.getByText('authenticated:client@example.test')).toBeInTheDocument()

    api.login.mockResolvedValue(session)
    await act(async () => {
      await latest.login('client@example.test', 'password')
    })
    expect(screen.getByText('authenticated:client@example.test')).toBeInTheDocument()
    api.verifyTotp.mockRejectedValue({ kind: 'validation', code: 'totp_code_invalid' })
    await act(async () => {
      await expect(latest.verifyTotp('challenge', '000000')).rejects.toMatchObject({ code: 'totp_code_invalid' })
    })
    expect(screen.getByText('anonymous:none')).toBeInTheDocument()
  })

  test('fails a rejected login safely and ignores a superseded bootstrap result', async () => {
    let finishBootstrap: ((value: typeof session) => void) | undefined
    api.current.mockReturnValue(
      new Promise((resolve) => {
        finishBootstrap = resolve
      }),
    )
    api.login
      .mockRejectedValueOnce({ kind: 'unauthorized', code: 'invalid_credentials' })
      .mockResolvedValueOnce(session)
    render(
      <AuthProvider>
        <Probe />
      </AuthProvider>,
    )
    await act(async () => {
      await expect(latest.login('client@example.test', 'wrong')).rejects.toMatchObject({ code: 'invalid_credentials' })
    })
    expect(screen.getByText('anonymous:none')).toBeInTheDocument()
    await act(async () => {
      await latest.login('client@example.test', 'right')
    })
    act(() => finishBootstrap?.(session))
    expect(screen.getByText('authenticated:client@example.test')).toBeInTheDocument()
  })
})
