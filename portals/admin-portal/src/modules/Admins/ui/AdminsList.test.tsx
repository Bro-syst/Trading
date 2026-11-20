import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'
import { I18nProvider } from '@/core/i18n/I18nProvider'
import type { AdminListItem } from '@/modules/Admins/api/adminsApi'
import { AdminsList } from '@/modules/Admins/ui/AdminsList'

vi.mock('@/modules/Admins/model/useAdminDateFormatter', () => ({
  useAdminDateFormatter: () => (value: string | null) => value ?? 'Never',
}))

const admins: AdminListItem[] = [
  {
    id: 'adm_known',
    email: 'known@example.test',
    role: 'platform_admin',
    status: 'active',
    lastLoginAt: '2026-08-28T10:00:00Z',
  },
  {
    id: 'adm_custom',
    email: 'custom@example.test',
    role: 'auditor_custom',
    status: 'external_state',
    lastLoginAt: null,
  },
]

const routerFutureConfig = {
  v7_startTransition: true,
  v7_relativeSplatPath: true,
} as const

function renderList({
  pendingActionKey,
  onBlock = vi.fn(),
  onArchive = vi.fn(),
  onRevokeSessions = vi.fn(),
}: {
  pendingActionKey: string | null
  onBlock?: ReturnType<typeof vi.fn>
  onArchive?: ReturnType<typeof vi.fn>
  onRevokeSessions?: ReturnType<typeof vi.fn>
}) {
  render(
    <I18nProvider>
      <MemoryRouter future={routerFutureConfig}>
        <AdminsList
          admins={admins}
          currentAdminId="adm_current"
          pendingActionKey={pendingActionKey}
          onBlock={onBlock}
          onArchive={onArchive}
          onRevokeSessions={onRevokeSessions}
        />
      </MemoryRouter>
    </I18nProvider>,
  )
}

describe('AdminsList', () => {
  it('renders translated and forward-compatible role/status values with a scoped pending action', () => {
    renderList({ pendingActionKey: 'block:adm_known' })

    expect(screen.getByText('Platform admin')).toBeInTheDocument()
    expect(screen.getByText('auditor_custom')).toBeInTheDocument()
    expect(screen.getByText('external_state')).toBeInTheDocument()
    expect(screen.getByText('2026-08-28T10:00:00Z')).toBeInTheDocument()
    expect(screen.getByText('Never')).toBeInTheDocument()

    const knownAdmin = screen.getByRole('link', { name: 'known@example.test' }).closest('article')
    const customAdmin = screen.getByRole('link', { name: 'custom@example.test' }).closest('article')
    expect(knownAdmin).not.toBeNull()
    expect(customAdmin).not.toBeNull()
    expect(within(knownAdmin as HTMLElement).getByRole('button', { name: 'Working…' })).toBeDisabled()
    expect(within(customAdmin as HTMLElement).getByRole('button', { name: 'Block' })).toBeEnabled()
  })

  it('forwards the selected administrator to action callbacks', async () => {
    const user = userEvent.setup()
    const onArchive = vi.fn()
    renderList({ pendingActionKey: null, onArchive })

    const customAdmin = screen.getByRole('link', { name: 'custom@example.test' }).closest('article')
    expect(customAdmin).not.toBeNull()
    await user.click(within(customAdmin as HTMLElement).getByRole('button', { name: 'Archive' }))
    await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Archive' }))

    expect(onArchive).toHaveBeenCalledWith(admins[1])
  })

  it('ignores unknown pending action kinds without locking the matching administrator', () => {
    renderList({ pendingActionKey: 'restore:adm_known' })

    const knownAdmin = screen.getByRole('link', { name: 'known@example.test' }).closest('article')
    expect(knownAdmin).not.toBeNull()
    expect(within(knownAdmin as HTMLElement).getByRole('button', { name: 'Block' })).toBeEnabled()
  })
})
