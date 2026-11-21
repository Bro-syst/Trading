import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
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
const tradingLoaded = vi.hoisted(() => vi.fn())
vi.mock('@/modules/Trading', () => {
  tradingLoaded()
  return { TradingPage: () => null }
})

test('composes the standalone client application providers and route tree', async () => {
  history.replaceState({}, '', '/login')
  api.current.mockRejectedValue({ kind: 'unauthorized', status: 401 })
  render(<App />)
  expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeInTheDocument()
})

describe('explicit sign-out clears the Trading drafts although the Trading page was never loaded', () => {
  const user = { userId: 'u:2', clientAccountId: 'acc/1', email: 'client@example.test', roleCode: 'client_user' }
  const owner = 'acc%2F1:u%3A2'
  const draft = `trading-card-draft-v1:${owner}:2026-11-20:1`
  const snapshot = `trading-upload-v1:${owner}:2026-11-20:1`
  const foreign = 'trading-card-draft-v1:acc%2F1:u%3A3:2026-11-20:1'
  const draftBody = JSON.stringify({ fields: {}, base: {}, blocked: false })
  beforeEach(() => {
    Object.values(api).forEach((mock) => mock.mockReset())
    sessionStorage.clear()
    localStorage.clear()
    history.replaceState({}, '', '/settings')
    api.current.mockResolvedValue({ kind: 'authenticated', user, csrfCookieName: 'csrf' })
    api.sessions.mockResolvedValue([])
    api.totpStatus.mockResolvedValue({ kind: 'disabled' })
    sessionStorage.setItem(draft, draftBody)
    sessionStorage.setItem(snapshot, '{"files":[]}')
    sessionStorage.setItem(foreign, draftBody)
    localStorage.setItem('otc_client_portal:theme', 'dark')
  })
  function expectOnlyDraftsGone() {
    expect(sessionStorage.getItem(draft)).toBeNull()
    expect(sessionStorage.getItem(snapshot)).toBe('{"files":[]}')
    expect(sessionStorage.getItem(foreign)).toBe(draftBody)
    expect(localStorage.getItem('otc_client_portal:theme')).toBe('dark')
    expect(tradingLoaded).not.toHaveBeenCalled()
  }

  test('the logout button, also when the logout request fails', async () => {
    tradingLoaded.mockClear()
    api.logout.mockRejectedValue({ kind: 'network' })
    render(<App />)
    await userEvent.click(await screen.findByRole('button', { name: 'Logout' }))
    expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeInTheDocument()
    expectOnlyDraftsGone()
  })

  test('"Log out all sessions"', async () => {
    tradingLoaded.mockClear()
    api.logoutAll.mockResolvedValue(1)
    render(<App />)
    await userEvent.click(await screen.findByRole('button', { name: 'Log out all sessions' }))
    await userEvent.click(screen.getByRole('button', { name: 'Confirm logout all' }))
    expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeInTheDocument()
    expectOnlyDraftsGone()
  })

  test('an expired session (401 on bootstrap) keeps everything', async () => {
    tradingLoaded.mockClear()
    api.current.mockRejectedValue({ kind: 'unauthorized', status: 401 })
    render(<App />)
    expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeInTheDocument()
    expect(sessionStorage.getItem(draft)).toBe(draftBody)
    expect(sessionStorage.getItem(snapshot)).toBe('{"files":[]}')
  })
})
