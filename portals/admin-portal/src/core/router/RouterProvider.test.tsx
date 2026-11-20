import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { I18nProvider } from '@/core/i18n/I18nProvider'
import { RouterProvider } from '@/core/router/RouterProvider'

let authStatus: 'loading' | 'authenticated' | 'anonymous' = 'anonymous'

vi.mock('@/core/auth/useAuth', () => ({
  useAuth: () => ({
    status: authStatus,
    login: vi.fn(),
    adminUser: {
      id: 'admin_current',
      email: 'admin@example.com',
      role: 'platform_admin',
      status: 'active',
      lastLoginAt: null,
      authState: {
        authenticated: true,
        verificationRequired: false,
        criticalActionsAllowed: true,
      },
    },
    logout: vi.fn(),
  }),
}))

vi.mock('@/app/pages/LoginPage', () => ({
  LoginPage: () => <div>login-screen</div>,
}))

vi.mock('@/app/pages/PasswordAccessPages', () => ({
  PasswordSetupPage: () => <div>password-setup-screen</div>,
  PasswordResetRequestPage: () => <div>password-reset-request-screen</div>,
  PasswordResetConfirmPage: () => <div>password-reset-confirm-screen</div>,
}))

vi.mock('@/modules/Settings', () => ({
  SettingsPage: () => <div>settings-screen</div>,
}))

vi.mock('@/modules/Admins', () => ({
  AdminsPage: () => <div>admins-screen</div>,
  AdminDetailPage: () => <div>admin-detail-screen</div>,
}))

vi.mock('@/modules/Clients', () => ({
  StaffPage: () => <div>staff-screen</div>,
}))

const routerFutureConfig = {
  v7_startTransition: true,
  v7_relativeSplatPath: true,
} as const

function renderRouter(initialEntry = '/') {
  return render(
    <I18nProvider>
      <MemoryRouter initialEntries={[initialEntry]} future={routerFutureConfig}>
        <RouterProvider />
      </MemoryRouter>
    </I18nProvider>,
  )
}

describe('RouterProvider root landing', () => {
  beforeEach(() => {
    authStatus = 'anonymous'
  })

  it('redirects authenticated root route to admins', async () => {
    authStatus = 'authenticated'

    renderRouter('/')

    expect(await screen.findByText('admins-screen')).toBeInTheDocument()
  })

  it('redirects anonymous root route to local login', async () => {
    authStatus = 'anonymous'

    renderRouter('/')

    expect(await screen.findByText('login-screen')).toBeInTheDocument()
  })

  it('protects the Staff route', async () => {
    authStatus = 'anonymous'
    const first = renderRouter('/staff')
    expect(await screen.findByText('login-screen')).toBeInTheDocument()
    first.unmount()

    authStatus = 'authenticated'
    renderRouter('/staff')
    expect(await screen.findByText('staff-screen')).toBeInTheDocument()
  })

  it('supports backend mail alias for password setup links', async () => {
    renderRouter('/admin/password-setup#setup_token=setup-token')

    expect(await screen.findByText('password-setup-screen')).toBeInTheDocument()
  })

  it('supports backend mail alias for password reset links', async () => {
    renderRouter('/admin/password-reset#reset_token=reset-token')

    expect(await screen.findByText('password-reset-confirm-screen')).toBeInTheDocument()
  })
})
