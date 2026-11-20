import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { I18nProvider } from '@/core/i18n/I18nProvider'
import { RequireAuth } from '@/core/router/routeGuards'

let authStatus: 'loading' | 'authenticated' | 'anonymous' | 'blocked' | 'unavailable' = 'anonymous'
const retryBootstrapMock = vi.fn()

vi.mock('@/core/auth/useAuth', () => ({
  useAuth: () => ({
    status: authStatus,
    retryBootstrap: retryBootstrapMock,
  }),
}))

function renderGuarded() {
  return render(
    <I18nProvider>
      <MemoryRouter
        initialEntries={['/private']}
        future={{
          v7_startTransition: true,
          v7_relativeSplatPath: true,
        }}
      >
        <Routes>
          <Route
            path="/private"
            element={(
              <RequireAuth>
                <div>private-content</div>
              </RequireAuth>
            )}
          />
          <Route path="/login" element={<div>login-screen</div>} />
        </Routes>
      </MemoryRouter>
    </I18nProvider>,
  )
}

describe('RequireAuth', () => {
  beforeEach(() => {
    authStatus = 'anonymous'
    retryBootstrapMock.mockReset()
    retryBootstrapMock.mockResolvedValue(undefined)
  })

  it('shows loading state while auth is loading', () => {
    authStatus = 'loading'
    renderGuarded()
    expect(screen.getByRole('status')).toHaveTextContent('Checking administrator session…')
  })

  it('renders a distinct blocked state without redirecting to login', () => {
    authStatus = 'blocked'
    renderGuarded()

    expect(screen.getByRole('heading', { name: 'Administrator access unavailable' })).toBeInTheDocument()
    expect(screen.getByRole('alert')).toHaveTextContent('Contact your platform administrator')
    expect(screen.queryByText('login-screen')).not.toBeInTheDocument()
    expect(screen.queryByRole('button')).not.toBeInTheDocument()
  })

  it('renders an accessible unavailable fallback and retries without redirecting', async () => {
    const user = userEvent.setup()
    authStatus = 'unavailable'
    renderGuarded()

    expect(screen.getByRole('heading', { name: 'Admin Portal temporarily unavailable' })).toBeInTheDocument()
    expect(screen.getByRole('alert')).toHaveTextContent('Try again without signing in again')
    expect(screen.queryByText('login-screen')).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Retry session check' }))
    expect(retryBootstrapMock).toHaveBeenCalledTimes(1)
  })

  it('redirects anonymous user to local login', () => {
    authStatus = 'anonymous'
    renderGuarded()
    expect(screen.getByText('login-screen')).toBeInTheDocument()
  })

  it('renders private page for authenticated user', () => {
    authStatus = 'authenticated'
    renderGuarded()
    expect(screen.getByText('private-content')).toBeInTheDocument()
  })
})
