import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { AuthProvider } from '@/core/auth/AuthProvider'
import { AppRoutes } from './AppRoutes'
import { I18nProvider } from '@/core/i18n/I18nProvider'
import { createPortalQueryClient } from '@/core/query/createPortalQueryClient'

const api = vi.hoisted(() => ({
  current: vi.fn(),
  refresh: vi.fn(),
  login: vi.fn(),
  verifyTotp: vi.fn(),
  logout: vi.fn(),
  logoutAll: vi.fn(),
  sessions: vi.fn(),
  revokeSession: vi.fn(),
  totpStatus: vi.fn(),
  beginTotpEnrollment: vi.fn(),
  confirmTotpEnrollment: vi.fn(),
  disableTotp: vi.fn(),
  setupPassword: vi.fn(),
  requestPasswordReset: vi.fn(),
  confirmPasswordReset: vi.fn(),
}))
vi.mock('@/core/api/clientApi', () => ({ clientApi: api }))
const tradingPage = vi.hoisted(() => ({ crash: false }))
vi.mock('@/modules/Trading', () => ({
  TradingPage: () => {
    if (tradingPage.crash) throw new Error('page crashed')
    return <h1>Trading workspace</h1>
  },
}))

vi.mock('@/modules/Deals', () => ({
  DealsPage: () => <h1>Deals workspace</h1>,
  DealPage: () => <h1>Deal detail</h1>,
  CreateDealPage: () => <h1>Create deal</h1>,
}))

const authenticated = {
  kind: 'authenticated',
  user: { userId: 'u1', clientAccountId: 'a1', email: 'client@example.test', roleCode: 'client_admin' },
  csrfCookieName: 'runtime_csrf',
}

function route(path: string) {
  return render(
    <QueryClientProvider client={createPortalQueryClient()}>
      <MemoryRouter initialEntries={[path]}>
        <I18nProvider>
          <AuthProvider>
            <AppRoutes />
          </AuthProvider>
        </I18nProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

describe('frozen client route tree and shell', () => {
  beforeEach(() => {
    Object.values(api).forEach((mock) => mock.mockReset())
    tradingPage.crash = false
    api.sessions.mockResolvedValue([])
    api.totpStatus.mockResolvedValue({ kind: 'disabled' })
  })

  test('preserves a protected deep link through full login', async () => {
    api.current.mockRejectedValue({ kind: 'unauthorized', status: 401 })
    api.login.mockResolvedValue(authenticated)
    route('/settings')
    await userEvent.type(await screen.findByLabelText('Email'), 'client@example.test')
    await userEvent.type(screen.getByLabelText('Password'), 'strong-password')
    await userEvent.click(screen.getByRole('button', { name: 'Sign in' }))
    expect(await screen.findByRole('heading', { name: 'Settings' })).toBeInTheDocument()
  })

  test.each(['client_admin', 'client_user'])(
    'protects a deal deep link and activates its navigation for %s',
    async (roleCode) => {
      api.current.mockResolvedValue({ ...authenticated, user: { ...authenticated.user, roleCode } })
      route('/deals/123')
      expect(await screen.findByRole('heading', { name: 'Deal detail' })).toBeInTheDocument()
      expect(screen.getByRole('link', { name: 'Deals' })).toHaveClass('active')
    },
  )

  test('returns to a deal deep link after login', async () => {
    api.current.mockRejectedValue({ kind: 'unauthorized', status: 401 })
    api.login.mockResolvedValue(authenticated)
    route('/deals/123')
    await userEvent.type(await screen.findByLabelText('Email'), 'client@example.test')
    await userEvent.type(screen.getByLabelText('Password'), 'strong-password')
    await userEvent.click(screen.getByRole('button', { name: 'Sign in' }))
    expect(await screen.findByRole('heading', { name: 'Deal detail' })).toBeInTheDocument()
  })

  test('protected root replace-redirects to the Trading home page', async () => {
    api.current.mockResolvedValue(authenticated)
    route('/')
    expect(await screen.findByRole('heading', { name: 'Trading workspace' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Offers' })).toHaveClass('active')
    expect(screen.getByRole('link', { name: 'Settings' })).not.toHaveClass('active')
  })

  test('anonymous user lands on Trading after login when no deep link was requested', async () => {
    api.current.mockRejectedValue({ kind: 'unauthorized', status: 401 })
    api.login.mockResolvedValue(authenticated)
    route('/login')
    await userEvent.type(await screen.findByLabelText('Email'), 'client@example.test')
    await userEvent.type(screen.getByLabelText('Password'), 'strong-password')
    await userEvent.click(screen.getByRole('button', { name: 'Sign in' }))
    expect(await screen.findByRole('heading', { name: 'Trading workspace' })).toBeInTheDocument()
  })

  test('protected pages share one layout: navigating keeps the single navigation landmark', async () => {
    api.current.mockResolvedValue(authenticated)
    route('/trading')
    await screen.findByRole('heading', { name: 'Trading workspace' })
    await userEvent.click(screen.getByRole('link', { name: 'Settings' }))
    expect(await screen.findByRole('heading', { name: 'Settings' })).toBeInTheDocument()
    expect(screen.getAllByRole('navigation')).toHaveLength(1)
    expect(screen.getByRole('link', { name: 'Settings' })).toHaveClass('active')
  })

  test('authenticated shell menu contains Trading, Deals, Company check, Settings and Logout', async () => {
    api.current.mockResolvedValue(authenticated)
    route('/settings')
    const navigation = await screen.findByRole('navigation', { name: 'Client navigation' })
    expect(navigation.querySelectorAll('a,button')).toHaveLength(5)
    expect(screen.getByRole('link', { name: 'Offers' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Deals' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Company check' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Settings' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Logout' })).toBeInTheDocument()
    expect(navigation).not.toHaveTextContent(/dashboard|admins|clients|requests|files|finance/i)
  })

  test.each(['/login', '/password/setup', '/password/reset', '/password/reset/confirm'])(
    'mounts exact public capability route %s',
    async (path) => {
      api.current.mockRejectedValue({ kind: 'unauthorized', status: 401 })
      route(path)
      const expectedHeading =
        path === '/login'
          ? 'Sign in'
          : path === '/password/setup'
            ? 'Set your password'
            : path === '/password/reset'
              ? 'Password access'
              : 'Reset your password'
      expect(await screen.findByRole('heading', { name: expectedHeading })).toBeInTheDocument()
    },
  )

  test('renders local NotFound without falling into another portal', async () => {
    api.current.mockRejectedValue({ kind: 'unauthorized', status: 401 })
    route('/not-a-client-route')
    expect(await screen.findByRole('heading', { name: 'Page not found' })).toBeInTheDocument()
  })

  test('renders blocked/unavailable protected states and retries unavailable bootstrap', async () => {
    api.current.mockRejectedValueOnce({ kind: 'network' }).mockResolvedValueOnce(authenticated)
    const unavailable = route('/settings')
    expect(await screen.findByRole('alert')).toHaveTextContent('temporarily unavailable')
    await userEvent.click(screen.getByRole('button', { name: 'Retry session' }))
    expect(await screen.findByRole('heading', { name: 'Settings' })).toBeInTheDocument()
    unavailable.unmount()

    api.current.mockRejectedValue({ kind: 'locked', status: 423 })
    route('/settings')
    expect(await screen.findByRole('alert')).toHaveTextContent('Contact your administrator')
  })

  test('shell logout clears state and replace-navigates to login even after server failure', async () => {
    api.current.mockResolvedValue(authenticated)
    api.logout.mockRejectedValue({ kind: 'network' })
    route('/settings')
    await userEvent.click(await screen.findByRole('button', { name: 'Logout' }))
    expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeInTheDocument()
  })

  test('a crashing page is contained inside the shell and navigation recovers', async () => {
    api.current.mockResolvedValue(authenticated)
    tradingPage.crash = true
    const consoleError = vi.spyOn(console, 'error').mockImplementation(() => undefined)
    route('/trading')
    expect(await screen.findByRole('alert')).toHaveTextContent('Client Portal could not continue')
    expect(screen.getByRole('navigation', { name: 'Client navigation' })).toBeInTheDocument()
    await userEvent.click(screen.getByRole('link', { name: 'Settings' }))
    expect(await screen.findByRole('heading', { name: 'Settings' })).toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    consoleError.mockRestore()
  })

  test('document title follows the current section and the page language follows the locale', async () => {
    api.current.mockResolvedValue(authenticated)
    route('/settings')
    await screen.findByRole('heading', { name: 'Settings' })
    expect(document.title).toBe('Settings · Mission Control')
    expect(document.documentElement.lang).toBe('en')
    await userEvent.click(screen.getByRole('link', { name: 'Offers' }))
    await screen.findByRole('heading', { name: 'Trading workspace' })
    expect(document.title).toBe('Offers · Mission Control')
  })
})
