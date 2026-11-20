import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { I18nProvider } from '@/core/i18n/I18nProvider'
import { AdminActions, type AdminActionKind } from '@/modules/Admins/ui/AdminActions'

type ActionCallbacks = {
  onBlock: ReturnType<typeof vi.fn>
  onArchive: ReturnType<typeof vi.fn>
  onRevokeSessions: ReturnType<typeof vi.fn>
}

function renderActions({
  adminId = 'adm_target',
  adminStatus = 'active',
  currentAdminId = 'adm_current',
  pendingAction = null,
  callbacks,
}: {
  adminId?: string
  adminStatus?: string
  currentAdminId?: string | null
  pendingAction?: AdminActionKind | null
  callbacks: ActionCallbacks
}) {
  return render(
    <I18nProvider>
      <AdminActions
        adminId={adminId}
        adminEmail="target@example.test"
        adminStatus={adminStatus}
        currentAdminId={currentAdminId}
        pendingAction={pendingAction}
        onBlock={callbacks.onBlock}
        onArchive={callbacks.onArchive}
        onRevokeSessions={callbacks.onRevokeSessions}
      />
    </I18nProvider>,
  )
}

function createCallbacks(): ActionCallbacks {
  return {
    onBlock: vi.fn(),
    onArchive: vi.fn(),
    onRevokeSessions: vi.fn(),
  }
}

describe('AdminActions', () => {
  it.each([
    ['Block', 'Block this admin and revoke all active sessions?', 'onBlock'],
    ['Archive', 'Archive this admin and revoke all active sessions?', 'onArchive'],
    ['Revoke sessions', 'Revoke all active sessions for this admin?', 'onRevokeSessions'],
  ] as const)('confirms the %s action', async (label, description, callbackName) => {
    const user = userEvent.setup()
    const callbacks = createCallbacks()
    renderActions({ callbacks })

    await user.click(screen.getByRole('button', { name: label }))
    const dialog = screen.getByRole('dialog')
    expect(within(dialog).getByText(description)).toBeInTheDocument()

    await user.click(within(dialog).getByRole('button', { name: label }))

    expect(callbacks[callbackName]).toHaveBeenCalledOnce()
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  it('cancels an action without invoking its callback', async () => {
    const user = userEvent.setup()
    const callbacks = createCallbacks()
    renderActions({ callbacks })

    await user.click(screen.getByRole('button', { name: 'Block' }))
    await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Cancel' }))

    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(callbacks.onBlock).not.toHaveBeenCalled()
  })

  it('prevents lifecycle and session actions against the current administrator', () => {
    const callbacks = createCallbacks()
    renderActions({ adminId: 'adm_current', currentAdminId: 'adm_current', callbacks })

    for (const label of ['Block', 'Archive', 'Revoke sessions']) {
      const button = screen.getByRole('button', { name: label })
      expect(button).toBeDisabled()
      expect(button).toHaveAttribute('title', 'You cannot manage your own account from this section.')
    }
  })

  it('prevents repeated lifecycle actions for an archived administrator', () => {
    const callbacks = createCallbacks()
    renderActions({ adminStatus: 'archived', callbacks })

    for (const label of ['Block', 'Archive']) {
      const button = screen.getByRole('button', { name: label })
      expect(button).toBeDisabled()
      expect(button).toHaveAttribute('title', 'Archived admins cannot be blocked or archived again.')
    }
    expect(screen.getByRole('button', { name: 'Revoke sessions' })).toBeEnabled()
  })

  it('locks all actions and identifies the operation already in progress', () => {
    const callbacks = createCallbacks()
    renderActions({ pendingAction: 'block', callbacks })

    expect(screen.getByRole('button', { name: 'Working…' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Archive' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Revoke sessions' })).toBeDisabled()
  })
})
