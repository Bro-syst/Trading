import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, useLocation } from 'react-router-dom'
import { QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { I18nProvider } from '@/core/i18n/I18nProvider'
import { AppSettingsProvider } from '@/core/settings/AppSettingsProvider'
import { AdminsPage } from '@/modules/Admins/pages/AdminsPage'
import { createPortalQueryClient } from '@/core/query/createPortalQueryClient'

const listAdminsMock = vi.fn()
const createAdminMock = vi.fn()
const blockAdminMock = vi.fn()
const archiveAdminMock = vi.fn()
const revokeAdminSessionsMock = vi.fn()
const logoutMock = vi.fn()

vi.mock('@/core/auth/useAuth', () => ({
  useAuth: () => ({
    admin: {
      id: 'adm_current',
      email: 'current-admin@example.com',
      role: 'platform_admin',
      status: 'active',
      lastLoginAt: null,
    },
    logout: logoutMock,
  }),
}))

vi.mock('@/modules/Admins/api/adminsApi', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/modules/Admins/api/adminsApi')>()
  return {
    ...actual,
    listAdmins: (...args: unknown[]) => listAdminsMock(...args),
    createAdmin: (...args: unknown[]) => createAdminMock(...args),
    blockAdmin: (...args: unknown[]) => blockAdminMock(...args),
    archiveAdmin: (...args: unknown[]) => archiveAdminMock(...args),
    revokeAdminSessions: (...args: unknown[]) => revokeAdminSessionsMock(...args),
  }
})

const routerFutureConfig = {
  v7_startTransition: true,
  v7_relativeSplatPath: true,
} as const

function LocationDisplay() {
  const location = useLocation()
  return <div data-testid="location-display">{location.pathname}</div>
}

function renderPage() {
  return render(
    <QueryClientProvider client={createPortalQueryClient()}>
      <I18nProvider>
        <AppSettingsProvider>
          <MemoryRouter initialEntries={['/admins']} future={routerFutureConfig}>
            <LocationDisplay />
            <AdminsPage />
          </MemoryRouter>
        </AppSettingsProvider>
      </I18nProvider>
    </QueryClientProvider>,
  )
}

describe('AdminsPage', () => {
  beforeEach(() => {
    window.localStorage.clear()
    listAdminsMock.mockReset()
    createAdminMock.mockReset()
    blockAdminMock.mockReset()
    archiveAdminMock.mockReset()
    revokeAdminSessionsMock.mockReset()
    logoutMock.mockReset()
  })

  it('creates an internal admin with explicit platform role', async () => {
    const user = userEvent.setup()

    listAdminsMock.mockResolvedValue([])
    createAdminMock.mockResolvedValue({
      id: 'adm_created',
      email: 'new-admin@example.com',
      role: 'platform_admin',
      status: 'active',
      createdAt: '2026-04-01T09:00:00Z',
      updatedAt: '2026-04-01T09:00:00Z',
      lastLoginAt: null,
    })

    renderPage()

    expect(await screen.findByText('No admins found')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Create admin' }))

    expect(screen.getByDisplayValue('Platform admin')).toBeInTheDocument()
    expect(
      screen.getByText('Internal admin creation currently supports the platform admin role only.'),
    ).toBeInTheDocument()

    await user.type(screen.getByLabelText('Email'), 'new-admin@example.com')
    await user.type(screen.getByPlaceholderText('Password'), 'StrongPassword123!')
    await user.click(screen.getByRole('button', { name: 'Create admin' }))

    await waitFor(() => {
      expect(createAdminMock).toHaveBeenCalledWith({
        email: 'new-admin@example.com',
        password: 'StrongPassword123!',
        role: 'platform_admin',
      })
      expect(screen.getByTestId('location-display')).toHaveTextContent('/admins/adm_created')
    })
  })

  it('shows backend support details when admin creation fails', async () => {
    const user = userEvent.setup()

    listAdminsMock.mockResolvedValue([])
    createAdminMock.mockRejectedValue({
      message: 'ADMIN_CREATE_SENTINEL_SECRET',
      code: 'admin_email_exists',
      requestId: 'req-admin-create-1',
    })

    renderPage()

    expect(await screen.findByText('No admins found')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Create admin' }))
    await user.type(screen.getByLabelText('Email'), 'conflict-admin@example.com')
    await user.type(screen.getByPlaceholderText('Password'), 'StrongPassword123!')
    await user.click(screen.getByRole('button', { name: 'Create admin' }))

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'An administrator with this email already exists.',
    )
    expect(screen.queryByText('ADMIN_CREATE_SENTINEL_SECRET')).not.toBeInTheDocument()
    expect(screen.getByText('Support details')).toBeInTheDocument()
    expect(screen.getByText('admin_email_exists')).toBeInTheDocument()
    expect(screen.getByText('req-admin-create-1')).toBeInTheDocument()
  })

  it('cancels admin creation from the form without submitting data', async () => {
    const user = userEvent.setup()
    listAdminsMock.mockResolvedValue([])

    renderPage()

    expect(await screen.findByText('No admins found')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Create admin' }))

    const createHeading = screen.getByRole('heading', { name: 'Create new admin' })
    const createSection = createHeading.closest('section')
    expect(createSection).not.toBeNull()
    await user.click(within(createSection as HTMLElement).getByRole('button', { name: 'Cancel' }))

    expect(screen.queryByRole('heading', { name: 'Create new admin' })).not.toBeInTheDocument()
    expect(createAdminMock).not.toHaveBeenCalled()
  })
})
