import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { I18nProvider } from '@/core/i18n/I18nProvider'
import { ThemeProvider } from '@/core/theme/ThemeProvider'
import { LoginPage } from '@/app/pages/LoginPage'

const loginMock = vi.fn()
const verifyTotpMock = vi.fn()
let authStatus: 'loading' | 'authenticated' | 'anonymous' = 'anonymous'

vi.mock('@/core/auth/useAuth', () => ({
  useAuth: () => ({
    status: authStatus,
    login: (...args: unknown[]) => loginMock(...args),
    verifyTotp: (...args: unknown[]) => verifyTotpMock(...args),
  }),
}))

vi.mock('@/core/auth/authService', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/core/auth/authService')>()
  return {
    ...actual,
    authService: {
      ...actual.authService,
      getLastLoginEmail: vi.fn().mockReturnValue(''),
    },
  }
})

const routerFutureConfig = {
  v7_startTransition: true,
  v7_relativeSplatPath: true,
} as const

function LocationProbe() {
  const location = useLocation()
  return <output data-testid="location">{`${location.pathname}${location.search}`}</output>
}

function renderPage(
  initialRoute: string | {
    pathname: string
    state: { from: { pathname: string; search?: string } }
  } = '/login',
) {
  return render(
    <ThemeProvider>
      <I18nProvider>
        <MemoryRouter initialEntries={[initialRoute]} future={routerFutureConfig}>
          <Routes>
            <Route path="/login" element={<LoginPage />} />
            <Route path="*" element={<LocationProbe />} />
          </Routes>
        </MemoryRouter>
      </I18nProvider>
    </ThemeProvider>,
  )
}

describe('LoginPage', () => {
  beforeEach(() => {
    authStatus = 'anonymous'
    loginMock.mockReset()
    verifyTotpMock.mockReset()
    loginMock.mockResolvedValue({
      kind: 'authenticated',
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
  })

  it('renders local login form', () => {
    renderPage('/login')

    expect(screen.getByText('OTC Desk Admin')).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Sign in' })).toBeInTheDocument()
    expect(screen.queryByText('Sign in to the internal AI administration workspace.')).not.toBeInTheDocument()
    expect(screen.getByLabelText('Email')).toBeInTheDocument()
    expect(screen.getByLabelText('Password')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Show password' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Sign in' })).toBeInTheDocument()
  })

  it('shows password setup success from query params', () => {
    renderPage('/login?password_setup=success')

    expect(screen.getByText('Password was set. Sign in with your new password.')).toBeInTheDocument()
  })

  it('preserves the protected destination when authenticated state wins the login race', async () => {
    authStatus = 'authenticated'
    renderPage({
      pathname: '/login',
      state: { from: { pathname: '/settings', search: '?tab=security' } },
    })

    await waitFor(() => {
      expect(screen.getByTestId('location')).toHaveTextContent('/settings?tab=security')
    })
  })

  it('validates required credentials before submit', async () => {
    const user = userEvent.setup()

    renderPage('/login')

    await user.click(screen.getByLabelText('Email'))
    await user.tab()
    await user.click(screen.getByLabelText('Password'))
    await user.tab()

    expect(screen.getByText('Enter a valid email.')).toBeInTheDocument()
    const password = screen.getByLabelText(/^Password$/)
    expect(password).toHaveAccessibleName('Password')
    expect(password).toHaveAccessibleDescription('Enter your password.')
    expect(password).toHaveAttribute('aria-invalid', 'true')
    expect(screen.getByText('Enter your password.')).toHaveAttribute('role', 'alert')
    expect(screen.getByRole('button', { name: 'Sign in' })).toBeDisabled()
    expect(loginMock).not.toHaveBeenCalled()
  })

  it('toggles password visibility', async () => {
    const user = userEvent.setup()

    renderPage('/login')

    const passwordInput = screen.getByLabelText('Password') as HTMLInputElement
    expect(passwordInput.type).toBe('password')

    await user.click(screen.getByRole('button', { name: 'Show password' }))

    expect(passwordInput.type).toBe('text')
    expect(screen.getByRole('button', { name: 'Hide password' })).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Hide password' }))

    expect(passwordInput.type).toBe('password')
  })

  it('submits credentials through auth context', async () => {
    const user = userEvent.setup()

    renderPage('/login')

    await user.type(screen.getByLabelText('Email'), 'admin@example.test')
    await user.type(screen.getByLabelText('Password'), 'Secret123!')
    await user.click(screen.getByRole('button', { name: 'Sign in' }))

    await waitFor(() => {
      expect(loginMock).toHaveBeenCalledWith('admin@example.test', 'Secret123!')
    })
  })

  it('clears password and completes an inline memory-only TOTP challenge', async () => {
    const user = userEvent.setup()
    loginMock.mockResolvedValue({
      kind: 'totp_required',
      challengeToken: 'opaque-admin-challenge-token',
      expiresAt: '2030-01-01T00:00:00Z',
    })
    verifyTotpMock.mockResolvedValue(undefined)

    renderPage('/login')

    await user.type(screen.getByLabelText('Email'), 'admin@example.test')
    await user.type(screen.getByLabelText('Password'), 'Secret123!')
    await user.click(screen.getByRole('button', { name: 'Sign in' }))

    const code = await screen.findByLabelText('Authenticator code')
    expect(screen.queryByLabelText('Password')).not.toBeInTheDocument()
    expect(code).toHaveFocus()
    const persistedStorage = Array.from(
      { length: window.localStorage.length },
      (_, index) => {
        const key = window.localStorage.key(index) ?? ''
        return `${key}:${window.localStorage.getItem(key) ?? ''}`
      },
    ).join('|')
    expect(persistedStorage).not.toContain('opaque-admin-challenge-token')

    await user.type(code, '123456')
    await user.click(screen.getByRole('button', { name: 'Verify' }))

    await waitFor(() => {
      expect(verifyTotpMock).toHaveBeenCalledWith(
        'opaque-admin-challenge-token',
        '123456',
      )
    })
  })

  it('keeps challenge after a wrong code and clears it after terminal failure', async () => {
    const user = userEvent.setup()
    loginMock.mockResolvedValue({
      kind: 'totp_required',
      challengeToken: 'opaque-admin-challenge-token',
      expiresAt: '2030-01-01T00:00:00Z',
    })
    verifyTotpMock
      .mockRejectedValueOnce({ kind: 'validation', status: 400, code: 'admin_totp_code_invalid' })
      .mockRejectedValueOnce({ kind: 'unauthorized', status: 401, code: 'admin_login_challenge_expired' })

    renderPage('/login')
    await user.type(screen.getByLabelText('Email'), 'admin@example.test')
    await user.type(screen.getByLabelText('Password'), 'Secret123!')
    await user.click(screen.getByRole('button', { name: 'Sign in' }))

    await user.type(await screen.findByLabelText('Authenticator code'), '111111')
    await user.click(screen.getByRole('button', { name: 'Verify' }))
    expect(await screen.findByText('The authenticator code is invalid.')).toBeInTheDocument()
    expect(screen.getByLabelText('Authenticator code')).toHaveValue('')

    await user.type(screen.getByLabelText('Authenticator code'), '222222')
    await user.click(screen.getByRole('button', { name: 'Verify' }))
    const password = await screen.findByLabelText(/^Password$/)
    expect(password).toHaveValue('')
    expect(password).toHaveFocus()
    expect(password).toHaveAccessibleName('Password')
    expect(password).not.toHaveAccessibleDescription()
    expect(password).not.toHaveAttribute('aria-invalid')
    expect(screen.queryByText('Enter your password.')).not.toBeInTheDocument()
    expect(screen.queryByLabelText('Authenticator code')).not.toBeInTheDocument()
    expect(screen.getByText('The sign-in verification expired. Enter your password again.')).toBeInTheDocument()
  })

  it('clears an inline challenge when returning to the password step', async () => {
    const user = userEvent.setup()
    loginMock.mockResolvedValue({
      kind: 'totp_required',
      challengeToken: 'opaque-admin-challenge-token',
      expiresAt: '2030-01-01T00:00:00Z',
    })
    renderPage('/login')
    await user.type(screen.getByLabelText('Email'), 'admin@example.test')
    await user.type(screen.getByLabelText('Password'), 'Secret123!')
    await user.click(screen.getByRole('button', { name: 'Sign in' }))
    await user.click(await screen.findByRole('button', { name: 'Back' }))

    const password = screen.getByLabelText(/^Password$/)
    expect(password).toHaveValue('')
    expect(password).toHaveFocus()
    expect(password).toHaveAccessibleName('Password')
    expect(password).not.toHaveAccessibleDescription()
    expect(password).not.toHaveAttribute('aria-invalid')
    expect(screen.queryByText('Enter your password.')).not.toBeInTheDocument()
    expect(screen.queryByLabelText('Authenticator code')).not.toBeInTheDocument()
  })

  it('shows a safe error when login fails', async () => {
    const user = userEvent.setup()
    loginMock.mockRejectedValue(new Error('backend secret'))

    renderPage('/login')

    await user.type(screen.getByLabelText('Email'), 'admin@example.test')
    await user.type(screen.getByLabelText('Password'), 'Secret123!')
    await user.click(screen.getByRole('button', { name: 'Sign in' }))

    expect(await screen.findByText('Failed to sign in.')).toHaveAttribute('role', 'alert')
    expect(screen.queryByText('backend secret')).not.toBeInTheDocument()
  })

  it('shows credential error instead of session-expired text for login 401', async () => {
    const user = userEvent.setup()
    loginMock.mockRejectedValue({ kind: 'unauthorized', status: 401 })

    renderPage('/login')

    await user.type(screen.getByLabelText('Email'), 'admin@example.test')
    await user.type(screen.getByLabelText('Password'), 'Secret123!')
    await user.click(screen.getByRole('button', { name: 'Sign in' }))

    expect(await screen.findByText('Could not sign in. Check the email and password.')).toBeInTheDocument()
    expect(screen.queryByText('The session expired. Sign in again.')).not.toBeInTheDocument()
  })

  it('renders an approved login code without trusting a hostile message', async () => {
    const user = userEvent.setup()
    loginMock.mockRejectedValue({
      kind: 'unauthorized',
      status: 401,
      code: 'authentication_failed',
      message: 'LOGIN_SENTINEL_SECRET',
    })
    renderPage('/login')

    await user.type(screen.getByLabelText('Email'), 'admin@example.test')
    await user.type(screen.getByLabelText('Password'), 'Secret123!')
    await user.click(screen.getByRole('button', { name: 'Sign in' }))

    expect(await screen.findByText('Could not sign in. Check the email and password.')).toBeInTheDocument()
    expect(screen.queryByText('LOGIN_SENTINEL_SECRET')).not.toBeInTheDocument()
  })
})
