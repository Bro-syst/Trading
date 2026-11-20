import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { I18nProvider } from '@/core/i18n/I18nProvider'
import { AdminTotpPanel } from '@/modules/AdminSecurity/ui/AdminTotpPanel'

const useAdminTotpManagerMock = vi.fn()

vi.mock('@/modules/AdminSecurity/model/useAdminTotpManager', () => ({
  useAdminTotpManager: () => useAdminTotpManagerMock(),
}))

function buildManagerState(overrides?: Record<string, unknown>) {
  return {
    status: 'ready',
    totp: {
      enabled: false,
      pendingEnrollment: false,
    },
    enrollment: null,
    loadError: null,
    loadErrorCause: null,
    notice: null,
    actionError: null,
    actionErrorCause: null,
    pendingAction: null,
    reload: vi.fn(),
    beginEnrollment: vi.fn(),
    confirmEnrollment: vi.fn(),
    disableTotp: vi.fn(),
    ...overrides,
  }
}

function renderPanel() {
  return render(
    <I18nProvider>
      <AdminTotpPanel />
    </I18nProvider>,
  )
}

const enrollment = {
  enrollmentId: 'enrollment_123',
  otpauthUri: 'otpauth://totp/AI%20Core%20Admin%20Portal%3Aadmin%40example.test',
  manualEntryKey: 'JBSWY3DPEHPK3PXP',
  issuer: 'Admin Portal',
  accountLabel: 'admin@example.test',
  expiresAt: '2026-05-04T12:15:00Z',
}

describe('AdminTotpPanel', () => {
  beforeEach(() => {
    useAdminTotpManagerMock.mockReset()
  })

  it('renders enabled TOTP state without offering a new enrollment', () => {
    useAdminTotpManagerMock.mockReturnValue(
      buildManagerState({
        totp: {
          enabled: true,
          pendingEnrollment: false,
        },
      }),
    )

    renderPanel()

    expect(screen.getByText('Enabled')).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Disable TOTP' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Start enrollment' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Get new setup data' })).not.toBeInTheDocument()
  })

  it('renders pending enrollment without payload as a QR reissue state without confirm form', () => {
    useAdminTotpManagerMock.mockReturnValue(
      buildManagerState({
        totp: {
          enabled: false,
          pendingEnrollment: true,
        },
      }),
    )

    renderPanel()

    expect(screen.getByText('Pending enrollment')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Get a new QR code' })).toBeInTheDocument()
    expect(screen.queryByText('2. Enter the current code')).not.toBeInTheDocument()
    expect(
      screen.getByText(
        'Setup data is no longer available in this session. Request a new QR code before you continue.',
      ),
    ).toBeInTheDocument()
  })

  it('renders QR-based provisioning when enrollment payload is available', () => {
    useAdminTotpManagerMock.mockReturnValue(
      buildManagerState({
        totp: {
          enabled: false,
          pendingEnrollment: true,
        },
        enrollment,
      }),
    )

    const { container } = renderPanel()

    expect(screen.getByText('1. Scan the QR code')).toBeInTheDocument()
    expect(
      screen.getByText(
        'Open your authenticator app and scan the QR code. If scanning is unavailable, use the manual setup key.',
      ),
    ).toBeInTheDocument()
    expect(screen.getByText('2. Enter the current code')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Get a new QR code' })).toBeInTheDocument()
    expect(screen.getByText('JBSWY3DPEHPK3PXP')).toBeInTheDocument()
    expect(container.querySelector('svg')).toBeTruthy()
  })

  it('renders disabled state with setup CTA and without confirm form', () => {
    useAdminTotpManagerMock.mockReturnValue(buildManagerState())

    renderPanel()

    expect(screen.getByText('Not enabled')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Get QR code' })).toBeInTheDocument()
    expect(screen.queryByText('2. Enter the current code')).not.toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: 'Disable TOTP' })).not.toBeInTheDocument()
  })

  it('retries a failed status load and renders safe operation feedback', async () => {
    const user = userEvent.setup()
    const reload = vi.fn()
    useAdminTotpManagerMock.mockReturnValue(
      buildManagerState({
        status: 'error',
        totp: null,
        loadError: 'TOTP status is temporarily unavailable.',
        notice: 'Previous operation completed.',
        actionError: 'Current operation failed.',
        reload,
      }),
    )

    renderPanel()

    expect(screen.getByRole('status')).toHaveTextContent('Previous operation completed.')
    expect(screen.getByRole('alert')).toHaveTextContent('Current operation failed.')
    expect(screen.getByText('TOTP status is temporarily unavailable.')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Retry' }))
    expect(reload).toHaveBeenCalledOnce()
  })

  it('starts and reissues enrollment from both recoverable setup states', async () => {
    const user = userEvent.setup()
    const beginEnrollment = vi.fn()
    useAdminTotpManagerMock.mockReturnValue(buildManagerState({ beginEnrollment }))
    const { rerender } = render(
      <I18nProvider>
        <AdminTotpPanel />
      </I18nProvider>,
    )
    await user.click(screen.getByRole('button', { name: 'Get QR code' }))

    useAdminTotpManagerMock.mockReturnValue(
      buildManagerState({
        totp: { enabled: false, pendingEnrollment: true },
        beginEnrollment,
      }),
    )
    rerender(
      <I18nProvider>
        <AdminTotpPanel />
      </I18nProvider>,
    )
    await user.click(screen.getByRole('button', { name: 'Get a new QR code' }))

    expect(beginEnrollment).toHaveBeenCalledTimes(2)
  })

  it('normalizes, validates, confirms, and reissues an enrollment code', async () => {
    const user = userEvent.setup()
    const beginEnrollment = vi.fn()
    const confirmEnrollment = vi.fn()
    useAdminTotpManagerMock.mockReturnValue(
      buildManagerState({
        totp: { enabled: false, pendingEnrollment: true },
        enrollment,
        beginEnrollment,
        confirmEnrollment,
      }),
    )

    renderPanel()

    await user.click(screen.getByRole('button', { name: 'Enable TOTP' }))
    expect(screen.getByText('Enter a six-digit code.')).toBeInTheDocument()
    expect(confirmEnrollment).not.toHaveBeenCalled()

    const codeInput = screen.getByPlaceholderText('123456')
    await user.type(codeInput, 'abc12-3456xyz')
    expect(codeInput).toHaveValue('123456')
    expect(screen.queryByText('Enter a six-digit code.')).not.toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Enable TOTP' }))
    await waitFor(() => expect(confirmEnrollment).toHaveBeenCalledWith('123456'))
    expect(codeInput).toHaveValue('')

    await user.click(screen.getByRole('button', { name: 'Get a new QR code' }))
    expect(beginEnrollment).toHaveBeenCalledOnce()
  })

  it('normalizes and validates the current code before disabling TOTP', async () => {
    const user = userEvent.setup()
    const disableTotp = vi.fn()
    useAdminTotpManagerMock.mockReturnValue(
      buildManagerState({
        totp: { enabled: true, pendingEnrollment: false },
        disableTotp,
      }),
    )

    renderPanel()

    await user.click(screen.getByRole('button', { name: 'Disable TOTP' }))
    expect(screen.getByText('Enter a six-digit code.')).toBeInTheDocument()
    expect(disableTotp).not.toHaveBeenCalled()

    const codeInput = screen.getByLabelText('Code')
    await user.type(codeInput, '98a76-54')
    expect(codeInput).toHaveValue('987654')
    expect(screen.queryByText('Enter a six-digit code.')).not.toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Disable TOTP' }))
    await waitFor(() => expect(disableTotp).toHaveBeenCalledWith('987654'))
    expect(codeInput).toHaveValue('')
  })
})
