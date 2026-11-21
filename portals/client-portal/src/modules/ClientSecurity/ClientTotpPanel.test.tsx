import { render as testingRender, screen, waitFor } from '@testing-library/react'
import { QueryClientProvider } from '@tanstack/react-query'
import type { ReactElement } from 'react'
import userEvent from '@testing-library/user-event'
import { ClientTotpPanel } from './ClientTotpPanel'
import { I18nProvider } from '@/core/i18n/I18nProvider'
import { createPortalQueryClient } from '@/core/query/createPortalQueryClient'

const api = vi.hoisted(() => ({
  totpStatus: vi.fn(),
  beginTotpEnrollment: vi.fn(),
  confirmTotpEnrollment: vi.fn(),
  disableTotp: vi.fn(),
}))
vi.mock('@/core/api/clientApi', () => ({ clientApi: api }))

function render(ui: ReactElement) {
  return testingRender(
    <QueryClientProvider client={createPortalQueryClient()}>
      <I18nProvider>{ui}</I18nProvider>
    </QueryClientProvider>,
  )
}

describe('ClientTotpPanel secret lifecycle', () => {
  beforeEach(() => {
    window.localStorage.clear()
    Object.values(api).forEach((mock) => mock.mockReset())
  })

  test('loads disabled, keeps provisioning memory-only and clears it after confirmation', async () => {
    api.totpStatus.mockResolvedValue({ kind: 'disabled' })
    api.beginTotpEnrollment.mockResolvedValue({
      kind: 'pending',
      enrollmentId: 'e1',
      expiresAt: '2030-01-01T00:00:00Z',
      issuer: 'OTC Desk',
      accountLabel: 'client@example.test',
      provisioning: { uri: 'otpauth://secret-uri', manualKey: 'MANUAL-SECRET' },
    })
    api.confirmTotpEnrollment.mockResolvedValue({ kind: 'enabled' })
    render(<ClientTotpPanel />)
    await userEvent.click(await screen.findByRole('button', { name: 'Set up authenticator' }))
    expect(await screen.findByText('MANUAL-SECRET')).toBeInTheDocument()
    expect(JSON.stringify(localStorage)).not.toContain('MANUAL-SECRET')
    await userEvent.type(screen.getByLabelText('Confirmation code'), '123456')
    await userEvent.click(screen.getByRole('button', { name: 'Confirm authenticator' }))
    expect(await screen.findByText('Authenticator is enabled.')).toBeInTheDocument()
    expect(screen.queryByText('MANUAL-SECRET')).not.toBeInTheDocument()
  })

  test('pending summary requires explicit replacement to obtain setup material', async () => {
    api.totpStatus.mockResolvedValue({
      kind: 'pending',
      enrollmentId: 'e1',
      expiresAt: '2030-01-01T00:00:00Z',
      issuer: 'OTC Desk',
      accountLabel: 'client@example.test',
      provisioning: null,
    })
    api.beginTotpEnrollment.mockResolvedValue({
      kind: 'pending',
      enrollmentId: 'e2',
      expiresAt: '2030-01-02T00:00:00Z',
      issuer: 'OTC Desk',
      accountLabel: 'client@example.test',
      provisioning: { uri: 'otpauth://replacement', manualKey: 'REPLACEMENT-KEY' },
    })
    render(<ClientTotpPanel />)
    expect(await screen.findByText(/pending setup exists/i)).toBeInTheDocument()
    expect(screen.queryByLabelText('Confirmation code')).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Replace setup' }))
    expect(await screen.findByText('REPLACEMENT-KEY')).toBeInTheDocument()
  })

  test('clears provisioning material after the server rejects a terminal enrollment', async () => {
    api.totpStatus.mockResolvedValue({ kind: 'disabled' })
    api.beginTotpEnrollment.mockResolvedValue({
      kind: 'pending',
      enrollmentId: 'e1',
      expiresAt: '2030-01-01T00:00:00Z',
      issuer: 'OTC Desk',
      accountLabel: 'client@example.test',
      provisioning: { uri: 'otpauth://expired-secret', manualKey: 'EXPIRED-SECRET' },
    })
    api.confirmTotpEnrollment.mockRejectedValue({ kind: 'validation', code: 'totp_enrollment_invalid' })
    render(<ClientTotpPanel />)
    await userEvent.click(await screen.findByRole('button', { name: 'Set up authenticator' }))
    expect(await screen.findByText('EXPIRED-SECRET')).toBeInTheDocument()
    await userEvent.type(screen.getByLabelText('Confirmation code'), '123456')
    await userEvent.click(screen.getByRole('button', { name: 'Confirm authenticator' }))
    expect(await screen.findByRole('alert')).toBeInTheDocument()
    expect(screen.queryByText('EXPIRED-SECRET')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Retry authenticator status' })).toBeInTheDocument()
  })

  test('shows retry for load errors and safe invalid-code state', async () => {
    api.totpStatus.mockRejectedValueOnce({ kind: 'network' }).mockResolvedValueOnce({ kind: 'enabled' })
    api.disableTotp.mockRejectedValue({ kind: 'validation', code: 'totp_code_invalid' })
    render(<ClientTotpPanel />)
    expect(await screen.findByRole('alert')).toHaveTextContent('could not be reached')
    await userEvent.click(screen.getByRole('button', { name: 'Retry authenticator status' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Disable authenticator' }))
    await userEvent.type(screen.getByLabelText('Current authenticator code'), '000000')
    await userEvent.click(screen.getByRole('button', { name: 'Confirm disable' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('credentials or code')
  })

  test('disables an enabled authenticator after confirmation', async () => {
    api.totpStatus.mockResolvedValue({ kind: 'enabled' })
    api.disableTotp.mockResolvedValue({ kind: 'disabled' })
    render(<ClientTotpPanel />)
    await userEvent.click(await screen.findByRole('button', { name: 'Disable authenticator' }))
    const code = screen.getByLabelText('Current authenticator code')
    await waitFor(() => expect(code).toHaveFocus())
    await userEvent.type(code, '654321')
    await userEvent.click(screen.getByRole('button', { name: 'Confirm disable' }))
    expect(await screen.findByText('Authenticator is disabled.')).toBeInTheDocument()
  })

  test('aborts the owned status request when the screen unmounts', async () => {
    api.totpStatus.mockReturnValue(new Promise(() => undefined))
    const mounted = render(<ClientTotpPanel />)
    await waitFor(() => expect(api.totpStatus).toHaveBeenCalledTimes(1))
    const signal = api.totpStatus.mock.calls[0]?.[0] as AbortSignal

    expect(signal.aborted).toBe(false)
    mounted.unmount()
    expect(signal.aborted).toBe(true)
  })
})
