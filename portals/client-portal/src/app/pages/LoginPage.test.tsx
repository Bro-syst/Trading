import { render, screen, waitFor } from '@testing-library/react'
import { QueryClientProvider } from '@tanstack/react-query'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { AuthProvider } from '@/core/auth/AuthProvider'
import { I18nProvider } from '@/core/i18n/I18nProvider'
import { createPortalQueryClient } from '@/core/query/createPortalQueryClient'
import { LoginPage } from './LoginPage'
import { preferences } from '@/core/preferences'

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
  kind: 'authenticated',
  user: { userId: 'u1', clientAccountId: 'a1', email: 'client@example.test', roleCode: 'client_admin' },
  csrfCookieName: 'client_csrf_runtime',
}

function renderPage() {
  return render(
    <QueryClientProvider client={createPortalQueryClient()}>
      <MemoryRouter initialEntries={['/login']}>
        <I18nProvider>
          <AuthProvider>
            <LoginPage />
          </AuthProvider>
        </I18nProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

describe('LoginPage real TOTP flow', () => {
  beforeEach(() => {
    Object.values(api).forEach((mock) => mock.mockReset())
    api.current.mockRejectedValue({ kind: 'unauthorized', status: 401 })
  })

  test('validates credentials and does not advertise password reset delivery', async () => {
    renderPage()
    await screen.findByRole('button', { name: 'Sign in' })
    expect(screen.queryByRole('link', { name: /reset/i })).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Sign in' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Enter a valid email and password')
    expect(api.login).not.toHaveBeenCalled()
  })

  test('offers language and theme switches before sign-in', async () => {
    renderPage()
    await screen.findByRole('button', { name: 'Sign in' })
    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Language' }), 'ru')
    expect(await screen.findByRole('button', { name: 'Войти' })).toBeInTheDocument()
    expect(screen.getByRole('combobox', { name: /тем/i })).toBeInTheDocument()
  })

  test('clears password before inline TOTP and authenticates only after verification', async () => {
    api.login.mockResolvedValue({
      kind: 'totp_required',
      challengeToken: 'opaque-challenge',
      expiresAt: '2030-01-01T00:00:00Z',
    })
    api.verifyTotp.mockResolvedValue(session)
    renderPage()
    const password = await screen.findByLabelText('Password')
    await userEvent.type(screen.getByLabelText('Email'), 'client@example.test')
    await userEvent.type(password, 'very-secret-password')
    await userEvent.click(screen.getByRole('button', { name: 'Sign in' }))

    const code = await screen.findByLabelText('Authenticator code')
    expect(password).not.toBeInTheDocument()
    expect(code).toHaveFocus()
    expect(JSON.stringify(localStorage)).not.toContain('opaque-challenge')
    await userEvent.type(code, '123456')
    await userEvent.click(screen.getByRole('button', { name: 'Verify' }))
    await waitFor(() => expect(api.verifyTotp).toHaveBeenCalledWith('opaque-challenge', '123456'))
  })

  test('keeps a usable challenge for a wrong code and clears terminal challenge states', async () => {
    api.login.mockResolvedValue({
      kind: 'totp_required',
      challengeToken: 'opaque-challenge',
      expiresAt: '2030-01-01T00:00:00Z',
    })
    api.verifyTotp
      .mockRejectedValueOnce({ kind: 'validation', status: 400, code: 'totp_code_invalid' })
      .mockRejectedValueOnce({ kind: 'unauthorized', status: 401, code: 'client_login_challenge_expired' })
    renderPage()
    await userEvent.type(await screen.findByLabelText('Email'), 'client@example.test')
    await userEvent.type(screen.getByLabelText('Password'), 'very-secret-password')
    await userEvent.click(screen.getByRole('button', { name: 'Sign in' }))
    await userEvent.type(await screen.findByLabelText('Authenticator code'), '111111')
    await userEvent.click(screen.getByRole('button', { name: 'Verify' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('credentials or code')
    expect(screen.getByLabelText('Authenticator code')).toBeInTheDocument()
    await userEvent.clear(screen.getByLabelText('Authenticator code'))
    await userEvent.type(screen.getByLabelText('Authenticator code'), '222222')
    await userEvent.click(screen.getByRole('button', { name: 'Verify' }))
    expect(await screen.findByLabelText('Password')).toBeInTheDocument()
    expect(screen.queryByLabelText('Authenticator code')).not.toBeInTheDocument()
  })

  test('Back clears the memory-only challenge', async () => {
    api.login.mockResolvedValue({
      kind: 'totp_required',
      challengeToken: 'opaque-challenge',
      expiresAt: '2030-01-01T00:00:00Z',
    })
    renderPage()
    await userEvent.type(await screen.findByLabelText('Email'), 'client@example.test')
    await userEvent.type(screen.getByLabelText('Password'), 'very-secret-password')
    await userEvent.click(screen.getByRole('button', { name: 'Sign in' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Back' }))
    expect(screen.getByLabelText('Password')).toBeInTheDocument()
    expect(screen.queryByLabelText('Authenticator code')).not.toBeInTheDocument()
  })

  test('handles credential transport failure and invalid TOTP form without leaking input', async () => {
    api.login.mockRejectedValue({ kind: 'network' })
    renderPage()
    await userEvent.type(await screen.findByLabelText('Email'), 'client@example.test')
    await userEvent.type(screen.getByLabelText('Password'), 'very-secret-password')
    await userEvent.click(screen.getByRole('button', { name: 'Sign in' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('credentials or code')
    expect(screen.getByLabelText('Password')).toHaveValue('')

    api.login.mockResolvedValue({
      kind: 'totp_required',
      challengeToken: 'opaque-challenge',
      expiresAt: '2030-01-01T00:00:00Z',
    })
    await userEvent.type(screen.getByLabelText('Password'), 'very-secret-password')
    await userEvent.click(screen.getByRole('button', { name: 'Sign in' }))
    await userEvent.type(await screen.findByLabelText('Authenticator code'), '12')
    await userEvent.click(screen.getByRole('button', { name: 'Verify' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('valid authenticator code')
    expect(api.verifyTotp).not.toHaveBeenCalled()
  })
})

test('password visibility toggles without submission and remains keyboard accessible', async () => {
  api.login.mockReset()
  api.current.mockRejectedValue({ kind: 'unauthorized', status: 401 })
  renderPage()
  const password = await screen.findByLabelText('Password')
  await userEvent.type(password, 'secret with spaces')
  expect(password).toHaveAttribute('type', 'password')
  expect(password).toHaveAttribute('autocomplete', 'current-password')
  const show = screen.getByRole('button', { name: 'Show password' })
  expect(show).toHaveAttribute('aria-pressed', 'false')
  await userEvent.click(show)
  expect(password).toHaveAttribute('type', 'text')
  expect(password).toHaveValue('secret with spaces')
  const hide = screen.getByRole('button', { name: 'Hide password' })
  expect(hide).toHaveFocus()
  expect(hide).toHaveAttribute('aria-pressed', 'true')
  await userEvent.keyboard('[Space]')
  expect(password).toHaveAttribute('type', 'password')
  expect(password).toHaveValue('secret with spaces')
  expect(screen.getByRole('button', { name: 'Show password' })).toHaveFocus()
  expect(api.login).not.toHaveBeenCalled()
})

test('visibility toggle is disabled while signing in and password is hidden after a failed attempt', async () => {
  api.current.mockRejectedValue({ kind: 'unauthorized', status: 401 })
  let reject!: (error: unknown) => void
  api.login.mockImplementation(
    () =>
      new Promise((_resolve, fail) => {
        reject = fail
      }),
  )
  renderPage()
  await userEvent.type(await screen.findByLabelText('Email'), 'client@example.test')
  await userEvent.type(screen.getByLabelText('Password'), 'secret')
  await userEvent.click(screen.getByRole('button', { name: 'Show password' }))
  await userEvent.click(screen.getByRole('button', { name: 'Sign in' }))
  expect(screen.getByRole('button', { name: 'Hide password' })).toBeDisabled()
  reject({ kind: 'network' })
  await screen.findByRole('alert')
  expect(screen.getByLabelText('Password')).toHaveAttribute('type', 'password')
  expect(screen.getByLabelText('Password')).toHaveValue('')
  expect(api.login).toHaveBeenCalledTimes(1)
})

test('password control uses the selected Russian language', async () => {
  preferences.setLocale('ru')
  api.current.mockRejectedValue({ kind: 'unauthorized', status: 401 })
  try {
    renderPage()
    const show = await screen.findByRole('button', { name: 'Показать пароль' })
    expect(show).toHaveAttribute('title', 'Показать пароль')
    await userEvent.click(show)
    expect(screen.getByRole('button', { name: 'Скрыть пароль' })).toHaveAttribute('title', 'Скрыть пароль')
  } finally {
    preferences.setLocale('en')
  }
})
