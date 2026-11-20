import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { ReactElement } from 'react'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { I18nProvider } from '@/core/i18n/I18nProvider'
import { ThemeProvider } from '@/core/theme/ThemeProvider'
import {
  PasswordResetConfirmPage,
  PasswordResetRequestPage,
  PasswordSetupPage,
} from '@/app/pages/PasswordAccessPages'

const confirmPasswordSetupMock = vi.fn()
const requestPasswordResetMock = vi.fn()
const confirmPasswordResetMock = vi.fn()
const getLastLoginEmailMock = vi.fn()
let authStatus: 'loading' | 'authenticated' | 'anonymous' = 'anonymous'

vi.mock('@/core/auth/useAuth', () => ({
  useAuth: () => ({
    status: authStatus,
  }),
}))

vi.mock('@/core/auth/authService', () => ({
  authService: {
    confirmPasswordSetup: (...args: unknown[]) => confirmPasswordSetupMock(...args),
    requestPasswordReset: (...args: unknown[]) => requestPasswordResetMock(...args),
    confirmPasswordReset: (...args: unknown[]) => confirmPasswordResetMock(...args),
    getLastLoginEmail: (...args: unknown[]) => getLastLoginEmailMock(...args),
  },
}))

function renderPage(element: ReactElement, initialRoute: string) {
  return render(
    <ThemeProvider>
      <I18nProvider>
        <MemoryRouter
          initialEntries={[initialRoute]}
          future={{
            v7_startTransition: true,
            v7_relativeSplatPath: true,
          }}
        >
          {element}
        </MemoryRouter>
      </I18nProvider>
    </ThemeProvider>,
  )
}

function LocationProbe() {
  const location = useLocation()
  return <div>{`login-screen:${location.pathname}${location.search}`}</div>
}

describe('PasswordAccessPages', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
    vi.restoreAllMocks()
  })

  beforeEach(() => {
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
    window.history.replaceState(null, '', '/')
    window.localStorage.clear()
    window.sessionStorage.clear()
    authStatus = 'anonymous'
    confirmPasswordSetupMock.mockReset()
    requestPasswordResetMock.mockReset()
    confirmPasswordResetMock.mockReset()
    getLastLoginEmailMock.mockReset()
    getLastLoginEmailMock.mockReturnValue('')
  })

  it('consumes and scrubs a setup fragment before submitting the secret from memory', async () => {
    const user = userEvent.setup()
    confirmPasswordSetupMock.mockResolvedValue(true)
    const replaceState = vi.spyOn(window.history, 'replaceState')
    const storageWrite = vi.spyOn(Storage.prototype, 'setItem')
    const consoleLog = vi.spyOn(console, 'log').mockImplementation(() => undefined)
    const indexedDbOpen = vi.fn()
    vi.stubGlobal('indexedDB', { open: indexedDbOpen })

    renderPage(<PasswordSetupPage />, '/password-setup?locale=en#setup_token=setup-token')

    expect(replaceState).toHaveBeenCalledWith(null, '', '/password-setup?locale=en')
    expect(window.location.href).not.toContain('setup-token')

    await user.type(screen.getByLabelText('New password'), 'StrongPassword123!')
    await user.type(screen.getByLabelText('Confirm password'), 'StrongPassword123!')
    await user.click(screen.getByRole('button', { name: 'Set password' }))

    await waitFor(() => {
      expect(confirmPasswordSetupMock).toHaveBeenCalledWith('setup-token', 'StrongPassword123!')
    })
    expect(JSON.stringify(storageWrite.mock.calls)).not.toContain('setup-token')
    expect(JSON.stringify(consoleLog.mock.calls)).not.toContain('setup-token')
    expect(indexedDbOpen).not.toHaveBeenCalled()
    expect(JSON.stringify(window.localStorage)).not.toContain('setup-token')
    expect(JSON.stringify(window.sessionStorage)).not.toContain('setup-token')
    expect(document.body).not.toHaveTextContent('setup-token')
    expect(await screen.findByText('Password was set. Sign in with your new password.')).toBeInTheDocument()
  })

  it('supports backend invite route alias and redirects to login without token after success', async () => {
    const user = userEvent.setup()
    confirmPasswordSetupMock.mockResolvedValue(true)

    renderPage(
      <Routes>
        <Route path="/auth/password-setup" element={<PasswordSetupPage />} />
        <Route path="/login" element={<LocationProbe />} />
      </Routes>,
      '/auth/password-setup?locale=ru#setup_token=setup-token',
    )

    expect(await screen.findByText('Установка пароля')).toBeInTheDocument()
    await user.type(screen.getByLabelText('Новый пароль'), 'StrongPassword123!')
    await user.type(screen.getByLabelText('Повторите пароль'), 'StrongPassword123!')
    await user.click(screen.getByRole('button', { name: 'Установить пароль' }))

    await waitFor(() => {
      expect(confirmPasswordSetupMock).toHaveBeenCalledWith('setup-token', 'StrongPassword123!')
    })
    expect(await screen.findByText('login-screen:/login?password_setup=success')).toBeInTheDocument()
  })

  it('blocks password setup when token is missing', async () => {
    renderPage(<PasswordSetupPage />, '/password-setup')

    expect(screen.getByText('Setup token is missing or invalid.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Set password' })).toBeDisabled()
  })

  it('rejects and scrubs a legacy query secret instead of consuming it', () => {
    const replaceState = vi.spyOn(window.history, 'replaceState')

    renderPage(<PasswordSetupPage />, '/password-setup?locale=en&token=legacy-secret')

    expect(screen.getByText('Setup token is missing or invalid.')).toBeInTheDocument()
    expect(confirmPasswordSetupMock).not.toHaveBeenCalled()
    expect(replaceState).toHaveBeenCalledWith(null, '', '/password-setup?locale=en')
    expect(window.location.href).not.toContain('legacy-secret')
  })

  it('renders an approved setup error without trusting a hostile message', async () => {
    const user = userEvent.setup()
    confirmPasswordSetupMock.mockRejectedValue({
      kind: 'unauthorized',
      code: 'admin_password_token_invalid',
      message: 'PASSWORD_ACCESS_SENTINEL_SECRET',
    })
    renderPage(<PasswordSetupPage />, '/password-setup#setup_token=setup-token')

    await user.type(screen.getByLabelText('New password'), 'StrongPassword123!')
    await user.type(screen.getByLabelText('Confirm password'), 'StrongPassword123!')
    await user.click(screen.getByRole('button', { name: 'Set password' }))

    expect(await screen.findByText('The password link is invalid.')).toBeInTheDocument()
    expect(screen.queryByText('PASSWORD_ACCESS_SENTINEL_SECRET')).not.toBeInTheDocument()
  })

  it('requests password reset with remembered email and current locale', async () => {
    const user = userEvent.setup()
    getLastLoginEmailMock.mockReturnValue('admin@example.test')
    requestPasswordResetMock.mockResolvedValue(true)

    renderPage(<PasswordResetRequestPage />, '/password-reset/request')

    expect(screen.getByLabelText('Email')).toHaveValue('admin@example.test')
    await user.click(screen.getByRole('button', { name: 'Send reset link' }))

    await waitFor(() => {
      expect(requestPasswordResetMock).toHaveBeenCalledWith('admin@example.test', 'en')
    })
    expect(await screen.findByText('If the account exists, a reset link will be sent.')).toBeInTheDocument()
  })

  it('sanitizes and validates reset email before rendering a safe request error', async () => {
    const user = userEvent.setup()
    requestPasswordResetMock.mockRejectedValue({
      code: 'unexpected_reset_failure',
      message: 'PASSWORD_RESET_REQUEST_SENTINEL_SECRET',
    })

    renderPage(<PasswordResetRequestPage />, '/password-reset/request')

    const emailInput = screen.getByLabelText('Email')
    await user.type(emailInput, ' inva lid<> ')
    expect(emailInput).toHaveValue('invalid')
    await user.tab()
    expect(screen.getByText('Enter a valid email.')).toBeInTheDocument()

    const submitButton = screen.getByRole('button', { name: 'Send reset link' })
    expect(submitButton).toBeDisabled()
    const form = submitButton.closest('form')
    expect(form).not.toBeNull()
    fireEvent.submit(form as HTMLFormElement)
    expect(requestPasswordResetMock).not.toHaveBeenCalled()

    await user.clear(emailInput)
    await user.type(emailInput, 'admin@example.test')
    await user.click(screen.getByRole('button', { name: 'Send reset link' }))

    expect(await screen.findByText('Failed to request password reset.')).toBeInTheDocument()
    expect(screen.queryByText('PASSWORD_RESET_REQUEST_SENTINEL_SECRET')).not.toBeInTheDocument()
    expect(requestPasswordResetMock).toHaveBeenCalledWith('admin@example.test', 'en')
  })

  it('shows policy and mismatch feedback without submitting invalid setup data', async () => {
    const user = userEvent.setup()
    renderPage(<PasswordSetupPage />, '/password-setup#setup_token=setup-token')

    await user.type(screen.getByLabelText('New password'), 'weak')
    await user.type(screen.getByLabelText('Confirm password'), 'different')
    await user.tab()

    const submitButton = screen.getByRole('button', { name: 'Set password' })
    expect(submitButton).toBeDisabled()
    const form = submitButton.closest('form')
    expect(form).not.toBeNull()
    fireEvent.submit(form as HTMLFormElement)

    expect(
      screen.getByText('Password must contain at least 8 characters, uppercase and lowercase letters, and a digit.'),
    ).toBeInTheDocument()
    expect(screen.getByText('Passwords do not match.')).toBeInTheDocument()
    expect(confirmPasswordSetupMock).not.toHaveBeenCalled()
  })

  it('confirms password reset and reports revoked sessions', async () => {
    const user = userEvent.setup()
    confirmPasswordResetMock.mockResolvedValue({ passwordReset: true, sessionsRevoked: true })

    const replaceState = vi.spyOn(window.history, 'replaceState')
    const storageWrite = vi.spyOn(Storage.prototype, 'setItem')
    const indexedDbOpen = vi.fn()
    vi.stubGlobal('indexedDB', { open: indexedDbOpen })
    renderPage(<PasswordResetConfirmPage />, '/password-reset/confirm#reset_token=reset-token')

    expect(replaceState).toHaveBeenCalledWith(null, '', '/password-reset/confirm')
    expect(window.location.href).not.toContain('reset-token')

    await user.type(screen.getByLabelText('New password'), 'StrongPassword123!')
    await user.type(screen.getByLabelText('Confirm password'), 'StrongPassword123!')
    await user.click(screen.getByRole('button', { name: 'Save new password' }))

    await waitFor(() => {
      expect(confirmPasswordResetMock).toHaveBeenCalledWith('reset-token', 'StrongPassword123!')
    })
    expect(JSON.stringify(storageWrite.mock.calls)).not.toContain('reset-token')
    expect(indexedDbOpen).not.toHaveBeenCalled()
    expect(JSON.stringify(window.localStorage)).not.toContain('reset-token')
    expect(JSON.stringify(window.sessionStorage)).not.toContain('reset-token')
    expect(document.body).not.toHaveTextContent('reset-token')
    expect(await screen.findByText('Password was reset. Active sessions were revoked.')).toBeInTheDocument()
  })

  it('blocks password reset confirmation when the fragment token is missing', () => {
    renderPage(<PasswordResetConfirmPage />, '/password-reset/confirm')

    expect(screen.getByText('Reset token is missing or invalid.')).toBeInTheDocument()
    expect(screen.getByLabelText('New password')).toBeDisabled()
    expect(screen.getByLabelText('Confirm password')).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Save new password' })).toBeDisabled()
  })

  it('renders an approved reset-confirm error without exposing a hostile message', async () => {
    const user = userEvent.setup()
    confirmPasswordResetMock.mockRejectedValue({
      code: 'unexpected_reset_failure',
      message: 'PASSWORD_RESET_CONFIRM_SENTINEL_SECRET',
    })
    renderPage(<PasswordResetConfirmPage />, '/password-reset/confirm#reset_token=reset-token')

    await user.type(screen.getByLabelText('New password'), 'StrongPassword123!')
    await user.type(screen.getByLabelText('Confirm password'), 'StrongPassword123!')
    await user.click(screen.getByRole('button', { name: 'Save new password' }))

    expect(await screen.findByText('Failed to reset password.')).toBeInTheDocument()
    expect(screen.queryByText('PASSWORD_RESET_CONFIRM_SENTINEL_SECRET')).not.toBeInTheDocument()
  })

  it.each([
    ['setup', '/password-setup', <PasswordSetupPage />],
    ['reset request', '/password-reset/request', <PasswordResetRequestPage />],
    ['reset confirmation', '/password-reset/confirm', <PasswordResetConfirmPage />],
  ] as const)('redirects an authenticated administrator away from %s', (_label, route, page) => {
    authStatus = 'authenticated'

    renderPage(
      <Routes>
        <Route path={route} element={page} />
        <Route path="/" element={<LocationProbe />} />
      </Routes>,
      route,
    )

    expect(screen.getByText('login-screen:/')).toBeInTheDocument()
  })
})
