import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { QueryClientProvider } from '@tanstack/react-query'
import { AuthProvider } from '@/core/auth/AuthProvider'
import { SettingsPage } from './SettingsPage'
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
}))
vi.mock('@/core/api/clientApi', () => ({ clientApi: api }))

const current = {
  kind: 'authenticated',
  user: { userId: 'u1', clientAccountId: 'account-1', email: 'client@example.test', roleCode: 'client_user' },
  csrfCookieName: 'runtime_csrf',
}

function renderPage() {
  return render(
    <QueryClientProvider client={createPortalQueryClient()}>
      <MemoryRouter>
        <I18nProvider>
          <AuthProvider>
            <SettingsPage />
          </AuthProvider>
        </I18nProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

describe('minimal Settings page', () => {
  beforeEach(() => {
    window.localStorage.clear()
    Object.values(api).forEach((mock) => mock.mockReset())
    api.current.mockResolvedValue(current)
    api.sessions.mockResolvedValue([
      {
        id: 'current-session',
        issuedAt: '2029-01-01T00:00:00Z',
        lastSeenAt: '2029-01-01T01:00:00Z',
        expiresAt: '2030-01-01T00:00:00Z',
        idleExpiresAt: '2029-01-01T02:00:00Z',
        current: true,
        status: 'active',
        revokedAt: null,
        revocationReason: null,
      },
      {
        id: 'other-session',
        issuedAt: '2029-02-01T00:00:00Z',
        lastSeenAt: '2029-02-01T01:00:00Z',
        expiresAt: '2030-02-01T00:00:00Z',
        idleExpiresAt: '2029-02-01T02:00:00Z',
        current: false,
        status: 'active',
        revokedAt: null,
        revocationReason: null,
      },
    ])
    api.totpStatus.mockResolvedValue({ kind: 'disabled' })
  })

  test('shows safe own profile and changes client-only theme/locale preferences', async () => {
    renderPage()
    expect(await screen.findByText('client@example.test')).toBeInTheDocument()
    expect(screen.queryByText('account-1')).not.toBeInTheDocument()
    expect(screen.getByText('Employee')).toBeInTheDocument()
    expect(screen.queryByRole('combobox', { name: /account/i })).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('switch', { name: 'Dark theme' }))
    expect(screen.getByRole('radio', { name: 'English' })).toBeChecked()
    await userEvent.click(screen.getByRole('radio', { name: 'Russian' }))
    expect(screen.getByRole('radio', { name: 'Русский' })).toBeChecked()
    expect(localStorage.getItem('otc_client_portal:theme')).toBe('dark')
    expect(localStorage.getItem('otc_client_portal:locale')).toBe('ru')
  })

  test('loads sessions, disables current revoke and confirms another-session revoke', async () => {
    api.revokeSession.mockResolvedValue(1)
    renderPage()
    expect(await screen.findByText('current-session')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Current session' })).toBeDisabled()
    await userEvent.click(screen.getByRole('button', { name: 'Revoke session other-session' }))
    expect(screen.getByRole('dialog')).toHaveTextContent('Revoke this session?')
    await userEvent.click(screen.getByRole('button', { name: 'Confirm revoke' }))
    expect(api.revokeSession).toHaveBeenCalledWith('other-session')
    expect(await screen.findByRole('status')).toHaveTextContent('Session revoked')
  })

  test('has retryable session failure and logout-all confirmation', async () => {
    api.sessions.mockRejectedValue({ kind: 'network' })
    api.logoutAll.mockResolvedValue(2)
    renderPage()
    expect(await screen.findByRole('alert')).toHaveTextContent('could not be reached')
    api.sessions.mockResolvedValue([])
    await userEvent.click(screen.getByRole('button', { name: 'Retry sessions' }))
    expect(await screen.findByText('No active sessions.')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Log out all sessions' }))
    await userEvent.click(screen.getByRole('button', { name: 'Confirm logout all' }))
    expect(api.logoutAll).toHaveBeenCalledTimes(1)
  })

  test('cancels scoped revoke/logout-all confirmations without executing commands', async () => {
    renderPage()
    await userEvent.click(await screen.findByRole('button', { name: 'Revoke session other-session' }))
    await userEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Log out all sessions' }))
    await userEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(api.revokeSession).not.toHaveBeenCalled()
    expect(api.logoutAll).not.toHaveBeenCalled()
  })
})
