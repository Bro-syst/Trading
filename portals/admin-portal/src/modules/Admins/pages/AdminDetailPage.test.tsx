import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { I18nProvider } from '@/core/i18n/I18nProvider'
import { AppSettingsProvider } from '@/core/settings/AppSettingsProvider'
import { AdminDetailPage } from '@/modules/Admins/pages/AdminDetailPage'

const blockAdminMock = vi.fn()
const reloadMock = vi.fn()

vi.mock('@/core/auth/useAuth', () => ({
  useAuth: () => ({
    adminUser: { id: 'current-admin', email: 'current@example.test' },
    logout: vi.fn(),
  }),
}))

vi.mock('@/modules/Admins/api/adminsApi', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/modules/Admins/api/adminsApi')>()
  return {
    ...actual,
    blockAdmin: (...args: unknown[]) => blockAdminMock(...args),
  }
})

vi.mock('@/modules/Admins/model/useAdminDetail', () => ({
  useAdminDetail: () => ({
    admin: {
      id: 'target-admin',
      email: 'target@example.test',
      role: 'platform_admin',
      status: 'active',
      createdAt: '2026-08-28T10:00:00Z',
      updatedAt: '2026-08-28T11:00:00Z',
      lastLoginAt: null,
    },
    error: null,
    errorDetails: null,
    status: 'ready',
    reload: reloadMock,
  }),
}))

describe('AdminDetailPage safe errors', () => {
  beforeEach(() => {
    blockAdminMock.mockReset()
    reloadMock.mockReset()
  })

  it('renders localized action error and safe support fields only', async () => {
    const user = userEvent.setup()
    blockAdminMock.mockRejectedValue({
      kind: 'validation',
      code: 'admin_self_action_forbidden',
      requestId: 'req-admin-action-safe',
      message: 'ADMIN_DETAIL_ACTION_SENTINEL_SECRET',
    })
    render(
      <I18nProvider>
        <AppSettingsProvider>
          <MemoryRouter initialEntries={['/admins/target-admin']}>
            <Routes>
              <Route path="/admins/:adminId" element={<AdminDetailPage />} />
            </Routes>
          </MemoryRouter>
        </AppSettingsProvider>
      </I18nProvider>,
    )

    await user.click(screen.getByRole('button', { name: 'Block' }))
    await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Block' }))

    expect(await screen.findByText('You cannot perform this action on your own account.')).toBeInTheDocument()
    expect(screen.getByText('req-admin-action-safe')).toBeInTheDocument()
    expect(screen.queryByText('ADMIN_DETAIL_ACTION_SENTINEL_SECRET')).not.toBeInTheDocument()
  })
})
