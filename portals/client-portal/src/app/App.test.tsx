import { render, screen } from '@testing-library/react'
import { App } from './App'

const api = vi.hoisted(() => ({
  current: vi.fn(),
  refresh: vi.fn(),
  login: vi.fn(),
  verifyTotp: vi.fn(),
  logout: vi.fn(),
  logoutAll: vi.fn(),
  sessions: vi.fn(),
  revokeSession: vi.fn(),
  totpStatus: vi.fn(),
  beginTotpEnrollment: vi.fn(),
  confirmTotpEnrollment: vi.fn(),
  disableTotp: vi.fn(),
  setupPassword: vi.fn(),
  requestPasswordReset: vi.fn(),
  confirmPasswordReset: vi.fn(),
}))
vi.mock('@/core/api/clientApi', () => ({ clientApi: api }))

test('composes the standalone client application providers and route tree', async () => {
  history.replaceState({}, '', '/login')
  api.current.mockRejectedValue({ kind: 'unauthorized', status: 401 })
  render(<App />)
  expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeInTheDocument()
})
