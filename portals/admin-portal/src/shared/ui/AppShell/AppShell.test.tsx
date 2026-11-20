import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { I18nProvider } from '@/core/i18n/I18nProvider'
import { AppShell } from '@/shared/ui/AppShell/AppShell'

const logoutMock = vi.fn()

vi.mock('@/core/auth/useAuth', () => ({
  useAuth: () => ({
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
    logout: (...args: unknown[]) => logoutMock(...args),
  }),
}))

const routerFutureConfig = {
  v7_startTransition: true,
  v7_relativeSplatPath: true,
} as const

describe('AppShell navigation', () => {
  beforeEach(() => {
    logoutMock.mockReset()
    logoutMock.mockResolvedValue(undefined)
  })

  it('shows settings, administrators, staff and logout in desktop and mobile navigation', () => {
    render(
      <I18nProvider>
        <MemoryRouter initialEntries={['/settings']} future={routerFutureConfig}>
          <AppShell title="Settings">
            <div>page-content</div>
          </AppShell>
        </MemoryRouter>
      </I18nProvider>,
    )

    const navigation = screen.getAllByRole('navigation')[0]
    const settingsLink = screen.getAllByRole('link', { name: 'Settings' })[0]
    const usersLink = screen.getAllByRole('link', { name: 'Administrators' })[0]
    const staffLink = screen.getAllByRole('link', { name: 'Users' })[0]
    const logoutButton = screen.getAllByRole('button', { name: 'Log out' })[0]

    expect(navigation).toContainElement(settingsLink)
    expect(navigation).toContainElement(usersLink)
    expect(navigation).toContainElement(staffLink)
    expect(navigation).toContainElement(logoutButton)
    expect(settingsLink.compareDocumentPosition(usersLink) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(usersLink.compareDocumentPosition(staffLink) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(staffLink.compareDocumentPosition(logoutButton) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(screen.getAllByRole('link', { name: 'Users' })).toHaveLength(2)
    expect(screen.getAllByRole('button', { name: 'Log out' }).length).toBeGreaterThan(0)
    expect(screen.getByText('page-content')).toBeInTheDocument()
  })

  it('redirects to local login after logout action is triggered', async () => {
    const user = userEvent.setup()

    render(
      <I18nProvider>
        <MemoryRouter initialEntries={['/settings']} future={routerFutureConfig}>
          <Routes>
            <Route
              path="/settings"
              element={(
                <AppShell title="Settings">
                  <div>page-content</div>
                </AppShell>
              )}
            />
            <Route path="/login" element={<div>login-screen</div>} />
          </Routes>
        </MemoryRouter>
      </I18nProvider>,
    )

    const logoutButtons = screen.getAllByRole('button', { name: 'Log out' })
    await user.click(logoutButtons[0])

    await waitFor(() => {
      expect(logoutMock).toHaveBeenCalledTimes(1)
      expect(screen.getByText('login-screen')).toBeInTheDocument()
    })
  })

  it('persists desktop collapse/expand without hiding mobile Users navigation', async () => {
    const user = userEvent.setup()
    render(
      <I18nProvider>
        <MemoryRouter initialEntries={['/staff']} future={routerFutureConfig}>
          <AppShell title="Users"><div>page-content</div></AppShell>
        </MemoryRouter>
      </I18nProvider>,
    )

    await user.click(screen.getByRole('button', { name: 'Collapse sidebar' }))
    expect(window.localStorage.getItem('otc_admin_portal:sidebar.collapsed')).toBe('1')
    expect(screen.getByRole('button', { name: 'Expand sidebar' })).toBeInTheDocument()
    expect(screen.getAllByRole('link', { name: 'Users' }).length).toBeGreaterThan(0)
    await user.click(screen.getByRole('button', { name: 'Expand sidebar' }))
    expect(window.localStorage.getItem('otc_admin_portal:sidebar.collapsed')).toBe('0')
  })

  it('still navigates to login when logout transport fails', async () => {
    const user = userEvent.setup()
    logoutMock.mockRejectedValue(new Error('network'))
    render(
      <I18nProvider>
        <MemoryRouter initialEntries={['/settings']} future={routerFutureConfig}>
          <Routes>
            <Route path="/settings" element={<AppShell title="Settings"><div>page-content</div></AppShell>} />
            <Route path="/login" element={<div>login-screen</div>} />
          </Routes>
        </MemoryRouter>
      </I18nProvider>,
    )

    await user.click(screen.getAllByRole('button', { name: 'Log out' })[0])
    expect(await screen.findByText('login-screen')).toBeInTheDocument()
  })
})
