import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { I18nProvider } from '@/core/i18n/I18nProvider'
import { AppSettingsProvider } from '@/core/settings/AppSettingsProvider'
import { AdminSessionsPanel } from '@/modules/Settings/ui/AdminSessionsPanel'
import { createPortalQueryClient } from '@/core/query/createPortalQueryClient'

const supportErrorMock = vi.hoisted(() => vi.fn())

vi.mock('@/shared/ui/ErrorSupportDetails', () => ({
  ErrorSupportDetails: ({ error }: { error: unknown }) => {
    supportErrorMock(error)
    return <div data-testid="support-error-state">{JSON.stringify(error)}</div>
  },
}))

const listSessionsMock = vi.fn()
const revokeSessionMock = vi.fn()
const logoutAllMock = vi.fn()
const emitAuthUnauthorizedMock = vi.fn()

vi.mock('@/core/auth/authService', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/core/auth/authService')>()
  return {
    ...actual,
    authService: {
      ...actual.authService,
      listSessions: (...args: unknown[]) => listSessionsMock(...args),
      revokeSession: (...args: unknown[]) => revokeSessionMock(...args),
      logoutAll: (...args: unknown[]) => logoutAllMock(...args),
    },
  }
})

vi.mock('@/core/auth/authEvents', () => ({
  emitAuthUnauthorized: () => emitAuthUnauthorizedMock(),
}))

function renderPanel() {
  return render(
    <QueryClientProvider client={createPortalQueryClient()}>
      <I18nProvider>
        <AppSettingsProvider>
          <AdminSessionsPanel />
        </AppSettingsProvider>
      </I18nProvider>
    </QueryClientProvider>,
  )
}

describe('AdminSessionsPanel', () => {
  beforeEach(() => {
    window.localStorage.clear()
    listSessionsMock.mockReset()
    revokeSessionMock.mockReset()
    logoutAllMock.mockReset()
    emitAuthUnauthorizedMock.mockReset()
    supportErrorMock.mockReset()
  })

  it('renders active sessions with current badge and fallbacks', async () => {
    listSessionsMock.mockResolvedValue([
      {
        id: 'sess_current',
        createdAt: '2026-03-26T09:00:00Z',
        lastSeenAt: '2026-03-26T10:30:00Z',
        expiresAt: '2026-03-27T09:00:00Z',
        idleExpiresAt: '2026-03-26T11:00:00Z',
        ipAddress: '127.0.0.1',
        userAgent: 'Mozilla/5.0',
        current: true,
      },
      {
        id: 'sess_other',
        createdAt: '2026-03-26T08:00:00Z',
        lastSeenAt: null,
        expiresAt: '2026-03-27T08:00:00Z',
        idleExpiresAt: '2026-03-26T10:00:00Z',
        ipAddress: null,
        userAgent: null,
        current: false,
      },
    ])

    renderPanel()

    expect(screen.getByText('Active sessions')).toBeInTheDocument()
    expect(await screen.findByText('Current session')).toBeInTheDocument()
    expect(screen.getByText('Mozilla/5.0')).toBeInTheDocument()
    expect(screen.getByText('Unknown browser')).toBeInTheDocument()
    expect(screen.getByText('Unknown IP')).toBeInTheDocument()
    expect(screen.getByText('Never')).toBeInTheDocument()
    expect(screen.getAllByText('Created at')).toHaveLength(2)
    expect(screen.getAllByText('Idle expires at')).toHaveLength(2)
  })

  it('revokes a non-current session and reloads the list', async () => {
    const user = userEvent.setup()

    listSessionsMock
      .mockResolvedValueOnce([
        {
          id: 'sess_current',
          createdAt: '2026-03-26T09:00:00Z',
          lastSeenAt: '2026-03-26T10:30:00Z',
          expiresAt: '2026-03-27T09:00:00Z',
          idleExpiresAt: '2026-03-26T11:00:00Z',
          ipAddress: '127.0.0.1',
          userAgent: 'Mozilla/5.0',
          current: true,
        },
        {
          id: 'sess_other',
          createdAt: '2026-03-26T08:00:00Z',
          lastSeenAt: '2026-03-26T09:30:00Z',
          expiresAt: '2026-03-27T08:00:00Z',
          idleExpiresAt: '2026-03-26T10:00:00Z',
          ipAddress: '10.0.0.1',
          userAgent: 'Second Browser',
          current: false,
        },
      ])
      .mockResolvedValueOnce([
        {
          id: 'sess_current',
          createdAt: '2026-03-26T09:00:00Z',
          lastSeenAt: '2026-03-26T10:30:00Z',
          expiresAt: '2026-03-27T09:00:00Z',
          idleExpiresAt: '2026-03-26T11:00:00Z',
          ipAddress: '127.0.0.1',
          userAgent: 'Mozilla/5.0',
          current: true,
        },
      ])
    revokeSessionMock.mockResolvedValue({
      sessionId: 'sess_other',
      revoked: true,
      current: false,
    })

    renderPanel()

    const sessionCard = (await screen.findByText('Second Browser')).closest('article')
    expect(sessionCard).not.toBeNull()

    await user.click(within(sessionCard as HTMLElement).getByRole('button', { name: 'Revoke' }))
    const dialog = screen.getByRole('dialog')
    expect(within(dialog).getByText('Revoke this active session?')).toBeInTheDocument()
    await user.click(within(dialog).getByRole('button', { name: 'Revoke' }))

    await waitFor(() => {
      expect(revokeSessionMock).toHaveBeenCalledWith('sess_other')
      expect(listSessionsMock).toHaveBeenCalledTimes(2)
    })

    expect(await screen.findByText('Session was revoked.')).toBeInTheDocument()
  })

  it('emits unauthorized when current session is revoked', async () => {
    const user = userEvent.setup()

    listSessionsMock.mockResolvedValue([
      {
        id: 'sess_current',
        createdAt: '2026-03-26T09:00:00Z',
        lastSeenAt: '2026-03-26T10:30:00Z',
        expiresAt: '2026-03-27T09:00:00Z',
        idleExpiresAt: '2026-03-26T11:00:00Z',
        ipAddress: '127.0.0.1',
        userAgent: 'Mozilla/5.0',
        current: true,
      },
    ])
    revokeSessionMock.mockResolvedValue({
      sessionId: 'sess_current',
      revoked: true,
      current: false,
    })

    renderPanel()

    const sessionCard = (await screen.findByText('Mozilla/5.0')).closest('article')
    expect(sessionCard).not.toBeNull()

    await user.click(within(sessionCard as HTMLElement).getByRole('button', { name: 'Revoke' }))
    const dialog = screen.getByRole('dialog')
    expect(
      within(dialog).getByText('Revoke the current session and sign out this browser immediately?'),
    ).toBeInTheDocument()
    await user.click(within(dialog).getByRole('button', { name: 'Revoke' }))

    await waitFor(() => {
      expect(revokeSessionMock).toHaveBeenCalledWith('sess_current')
      expect(emitAuthUnauthorizedMock).toHaveBeenCalledTimes(1)
    })
  })

  it('logs out all sessions and emits unauthorized', async () => {
    const user = userEvent.setup()

    listSessionsMock.mockResolvedValue([
      {
        id: 'sess_current',
        createdAt: '2026-03-26T09:00:00Z',
        lastSeenAt: '2026-03-26T10:30:00Z',
        expiresAt: '2026-03-27T09:00:00Z',
        idleExpiresAt: '2026-03-26T11:00:00Z',
        ipAddress: '127.0.0.1',
        userAgent: 'Mozilla/5.0',
        current: true,
      },
    ])
    logoutAllMock.mockResolvedValue(true)

    renderPanel()

    await screen.findByText('Active sessions')
    await user.click(screen.getByRole('button', { name: 'Log out all sessions' }))
    const dialog = screen.getByRole('dialog')
    expect(
      within(dialog).getByText('Log out all active sessions for this administrator account, including this browser?'),
    ).toBeInTheDocument()
    await user.click(within(dialog).getByRole('button', { name: 'Log out all sessions' }))

    await waitFor(() => {
      expect(logoutAllMock).toHaveBeenCalledTimes(1)
      expect(emitAuthUnauthorizedMock).toHaveBeenCalledTimes(1)
    })
  })

  it('renders localized session errors and safe support details without hostile messages', async () => {
    const hostile = {
      kind: 'unauthorized',
      code: 'admin_session_expired',
      requestId: 'req-session-safe',
    } as Record<PropertyKey, unknown>
    Object.defineProperty(hostile, 'message', { value: 'SESSIONS_SENTINEL_SECRET', enumerable: false })
    hostile[Symbol('hostile')] = 'SESSIONS_SENTINEL_SECRET'
    listSessionsMock.mockRejectedValue(hostile)

    renderPanel()

    expect(await screen.findByText('The administrator session expired. Sign in again.')).toBeInTheDocument()
    expect(screen.getByTestId('support-error-state')).toHaveTextContent('req-session-safe')
    expect(screen.queryByText('SESSIONS_SENTINEL_SECRET')).not.toBeInTheDocument()
    expect(supportErrorMock).toHaveBeenLastCalledWith({
      kind: 'unauthorized',
      code: 'admin_session_expired',
      requestId: 'req-session-safe',
    })
  })

  it('projects logout-all errors before retaining support state', async () => {
    const user = userEvent.setup()
    listSessionsMock.mockResolvedValue([{
      id: 'sess_current',
      createdAt: '2026-03-26T09:00:00Z',
      lastSeenAt: null,
      expiresAt: '2026-03-27T09:00:00Z',
      idleExpiresAt: '2026-03-26T11:00:00Z',
      ipAddress: null,
      userAgent: 'Browser',
      current: true,
    }])
    logoutAllMock.mockRejectedValue({
      kind: 'unknown',
      code: 'api_response_contract_invalid',
      requestId: 'req-logout-contract',
      message: 'LOGOUT_STATE_SENTINEL_SECRET',
    })
    renderPanel()
    await screen.findByText('Browser')
    await user.click(screen.getByRole('button', { name: 'Log out all sessions' }))
    await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Log out all sessions' }))

    await waitFor(() => expect(supportErrorMock).toHaveBeenLastCalledWith({
      kind: 'unknown',
      code: 'api_response_contract_invalid',
      requestId: 'req-logout-contract',
    }))
    expect(screen.queryByText('LOGOUT_STATE_SENTINEL_SECRET')).not.toBeInTheDocument()
  })

  it('projects revoke errors before retaining support state', async () => {
    const user = userEvent.setup()
    listSessionsMock.mockResolvedValue([{
      id: 'sess_other',
      createdAt: '2026-03-26T09:00:00Z',
      lastSeenAt: null,
      expiresAt: '2026-03-27T09:00:00Z',
      idleExpiresAt: '2026-03-26T11:00:00Z',
      ipAddress: null,
      userAgent: 'Other Browser',
      current: false,
    }])
    revokeSessionMock.mockRejectedValue({
      kind: 'unknown',
      code: 'api_response_contract_invalid',
      requestId: 'req-revoke-contract',
      message: 'REVOKE_STATE_SENTINEL_SECRET',
    })
    renderPanel()
    const sessionCard = (await screen.findByText('Other Browser')).closest('article') as HTMLElement
    await user.click(within(sessionCard).getByRole('button', { name: 'Revoke' }))
    await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Revoke' }))

    await waitFor(() => expect(supportErrorMock).toHaveBeenLastCalledWith({
      kind: 'unknown',
      code: 'api_response_contract_invalid',
      requestId: 'req-revoke-contract',
    }))
    expect(screen.queryByText('REVOKE_STATE_SENTINEL_SECRET')).not.toBeInTheDocument()
  })
})
