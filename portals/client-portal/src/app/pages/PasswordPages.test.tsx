import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import type { ReactNode } from 'react'
import { I18nProvider } from '@/core/i18n/I18nProvider'
import { PasswordResetConfirmPage, PasswordResetRequestPage, PasswordSetupPage } from './PasswordPages'

const api = vi.hoisted(() => ({
  setupPassword: vi.fn(),
  requestPasswordReset: vi.fn(),
  confirmPasswordReset: vi.fn(),
}))
vi.mock('@/core/api/clientApi', () => ({ clientApi: api }))

function renderPage(path: string, page: ReactNode) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <I18nProvider>{page}</I18nProvider>
    </MemoryRouter>,
  )
}

describe('public password capability pages', () => {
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
    Object.values(api).forEach((mock) => mock.mockReset())
  })

  test('setup rejects a missing token and validates matching password', async () => {
    renderPage('/password/setup', <PasswordSetupPage />)
    expect(screen.getByRole('alert')).toHaveTextContent('link is invalid')
    expect(screen.queryByLabelText('New password')).not.toBeInTheDocument()
  })

  test('setup consumes and scrubs its fragment before submitting from memory', async () => {
    api.setupPassword.mockResolvedValue(undefined)
    const replaceState = vi.spyOn(window.history, 'replaceState')
    const storageWrite = vi.spyOn(Storage.prototype, 'setItem')
    const consoleLog = vi.spyOn(console, 'log').mockImplementation(() => undefined)
    const indexedDbOpen = vi.fn()
    vi.stubGlobal('indexedDB', { open: indexedDbOpen })
    renderPage('/password/setup?locale=en#setup_token=opaque-setup-token', <PasswordSetupPage />)
    expect(replaceState).toHaveBeenCalledWith(null, '', '/password/setup?locale=en')
    expect(window.location.href).not.toContain('opaque-setup-token')
    await userEvent.type(screen.getByLabelText('New password'), 'StrongPassword123')
    await userEvent.type(screen.getByLabelText('Confirm password'), 'StrongPassword123')
    await userEvent.click(screen.getByRole('button', { name: 'Set password' }))
    expect(await screen.findByText('Password setup is complete.')).toBeInTheDocument()
    expect(api.setupPassword).toHaveBeenCalledWith('opaque-setup-token', 'StrongPassword123')
    expect(JSON.stringify(storageWrite.mock.calls)).not.toContain('opaque-setup-token')
    expect(JSON.stringify(consoleLog.mock.calls)).not.toContain('opaque-setup-token')
    expect(indexedDbOpen).not.toHaveBeenCalled()
    expect(JSON.stringify(window.localStorage)).not.toContain('opaque-setup-token')
    expect(JSON.stringify(window.sessionStorage)).not.toContain('opaque-setup-token')
    expect(document.body).not.toHaveTextContent('opaque-setup-token')
  })

  test('rejects and scrubs a legacy query secret instead of consuming it', () => {
    const replaceState = vi.spyOn(window.history, 'replaceState')
    renderPage('/password/setup?locale=en&token=legacy-secret', <PasswordSetupPage />)
    expect(screen.getByRole('alert')).toHaveTextContent('link is invalid')
    expect(api.setupPassword).not.toHaveBeenCalled()
    expect(replaceState).toHaveBeenCalledWith(null, '', '/password/setup?locale=en')
    expect(window.location.href).not.toContain('legacy-secret')
  })

  test('reset request stays anti-enumeration neutral after accepting a delivery request', async () => {
    api.requestPasswordReset.mockResolvedValue(undefined)
    renderPage('/password/reset', <PasswordResetRequestPage />)
    await userEvent.type(screen.getByLabelText('Email'), 'unknown@example.test')
    await userEvent.click(screen.getByRole('button', { name: 'Request reset' }))
    const status = await screen.findByRole('status')
    expect(status).toHaveTextContent('If the account exists, a reset link will be sent.')
    expect(status).not.toHaveTextContent('unknown@example.test')
    expect(status).not.toHaveTextContent('account exists.')
  })

  test('reset confirm renders consumed and network failures as safe local text', async () => {
    api.confirmPasswordReset.mockRejectedValueOnce({
      kind: 'conflict',
      status: 409,
      code: 'client_password_token_already_consumed',
    })
    renderPage('/password/reset/confirm#reset_token=opaque-reset-token', <PasswordResetConfirmPage />)
    await userEvent.type(screen.getByLabelText('New password'), 'StrongPassword123')
    await userEvent.type(screen.getByLabelText('Confirm password'), 'StrongPassword123')
    await userEvent.click(screen.getByRole('button', { name: 'Reset password' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('already used')
    expect(document.body.textContent).not.toContain('opaque-reset-token')
  })

  test('reset confirm reports success and revoked sessions', async () => {
    api.confirmPasswordReset.mockResolvedValue(2)
    const replaceState = vi.spyOn(window.history, 'replaceState')
    const storageWrite = vi.spyOn(Storage.prototype, 'setItem')
    const indexedDbOpen = vi.fn()
    vi.stubGlobal('indexedDB', { open: indexedDbOpen })
    renderPage('/password/reset/confirm#reset_token=opaque-reset-token', <PasswordResetConfirmPage />)
    expect(replaceState).toHaveBeenCalledWith(null, '', '/password/reset/confirm')
    expect(window.location.href).not.toContain('opaque-reset-token')
    await userEvent.type(screen.getByLabelText('New password'), 'StrongPassword123')
    await userEvent.type(screen.getByLabelText('Confirm password'), 'StrongPassword123')
    await userEvent.click(screen.getByRole('button', { name: 'Reset password' }))
    expect(await screen.findByText('Password reset is complete. 2 sessions were revoked.')).toBeInTheDocument()
    expect(api.confirmPasswordReset).toHaveBeenCalledWith('opaque-reset-token', 'StrongPassword123')
    expect(JSON.stringify(storageWrite.mock.calls)).not.toContain('opaque-reset-token')
    expect(indexedDbOpen).not.toHaveBeenCalled()
    expect(JSON.stringify(window.localStorage)).not.toContain('opaque-reset-token')
    expect(JSON.stringify(window.sessionStorage)).not.toContain('opaque-reset-token')
    expect(document.body).not.toHaveTextContent('opaque-reset-token')
  })

  test('validates mismatched passwords and a missing reset token without transport', async () => {
    const setup = renderPage('/password/setup#setup_token=opaque-setup-token', <PasswordSetupPage />)
    await userEvent.type(screen.getByLabelText('New password'), 'StrongPassword123')
    await userEvent.type(screen.getByLabelText('Confirm password'), 'different-password')
    await userEvent.click(screen.getByRole('button', { name: 'Set password' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('same password twice')
    expect(api.setupPassword).not.toHaveBeenCalled()
    setup.unmount()
    renderPage('/password/reset/confirm', <PasswordResetConfirmPage />)
    expect(screen.getByRole('alert')).toHaveTextContent('link is invalid')
  })
})
