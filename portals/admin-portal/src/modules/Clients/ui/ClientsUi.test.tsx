import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { I18nProvider } from '@/core/i18n/I18nProvider'
import { AddClientUserForm } from '@/modules/Clients/ui/AddClientUserForm'
import { ClientUserActions } from '@/modules/Clients/ui/ClientActions'
import { ClientStatusBadge } from '@/modules/Clients/ui/ClientStatusBadge'
import { PaginationControls } from '@/modules/Clients/ui/PaginationControls'

const userId = '22222222-2222-4222-8222-222222222222'

function renderI18n(element: React.ReactElement) {
  return render(<I18nProvider>{element}</I18nProvider>)
}

describe('Clients forms', () => {
  beforeEach(() => {
    window.localStorage.clear()
    window.sessionStorage.clear()
  })

  it('submits an employee without a role selector and clears both password inputs', async () => {
    const user = userEvent.setup()
    const onSubmit = vi.fn()
    renderI18n(<AddClientUserForm isSubmitting={false} error={null} onCancel={vi.fn()} onSubmit={onSubmit} />)

    await user.type(screen.getByRole('textbox', { name: 'Employee email' }), 'member@example.test')
    expect(screen.queryByRole('combobox', { name: 'Role' })).not.toBeInTheDocument()
    const password = screen.getByLabelText('Initial password')
    const confirmation = screen.getByLabelText('Confirm password')
    await user.type(password, 'StrongPass1')
    await user.type(confirmation, 'StrongPass1')
    await user.click(screen.getByRole('button', { name: 'Add user' }))

    expect(onSubmit).toHaveBeenCalledWith({
      email: 'member@example.test',
      password: 'StrongPass1',
    })
    expect(password).toHaveValue('')
    expect(confirmation).toHaveValue('')
  })

  it('rejects mismatched passwords and blocks duplicate submits while saving', async () => {
    const user = userEvent.setup()
    const onSubmit = vi.fn()
    const onCancel = vi.fn()
    const { rerender } = renderI18n(
      <AddClientUserForm isSubmitting={false} error={null} onCancel={onCancel} onSubmit={onSubmit} />,
    )

    await user.type(screen.getByRole('textbox', { name: 'Employee email' }), 'member@example.test')
    await user.type(screen.getByLabelText('Initial password'), 'StrongPass1')
    const confirmation = screen.getByLabelText('Confirm password')
    await user.type(confirmation, 'Different1')
    const form = confirmation.closest('form')!
    fireEvent.submit(form)
    expect(screen.getByRole('alert')).toHaveTextContent(/match/i)
    expect(onSubmit).not.toHaveBeenCalled()

    await user.clear(confirmation)
    await user.type(confirmation, 'StrongPass1')
    rerender(
      <I18nProvider>
        <AddClientUserForm isSubmitting error={null} onCancel={onCancel} onSubmit={onSubmit} />
      </I18nProvider>,
    )
    expect(screen.getByRole('button', { name: 'Adding user…' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Cancel' })).toBeDisabled()
    fireEvent.submit(form)
    expect(onSubmit).not.toHaveBeenCalled()
  })

  it('renders add-user validation/error and clears secrets on cancel', async () => {
    const user = userEvent.setup()
    const onCancel = vi.fn()
    renderI18n(
      <AddClientUserForm
        isSubmitting={false}
        error={{ kind: 'conflict', code: 'client_user_email_exists' }}
        onCancel={onCancel}
        onSubmit={vi.fn()}
      />,
    )
    await user.type(screen.getByRole('textbox', { name: 'Employee email' }), 'invalid')
    const password = screen.getByLabelText('Initial password')
    await user.type(password, 'weak')
    await user.tab()
    expect(screen.getAllByRole('alert').map((alert) => alert.textContent)).toEqual(
      expect.arrayContaining([
        expect.stringContaining('Enter a valid email.'),
        expect.stringContaining('Password must contain at least 8 characters'),
        expect.stringContaining('Could not add the user.'),
      ]),
    )
    await user.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(onCancel).toHaveBeenCalledTimes(1)
    expect(password).toHaveValue('')
  })
})

describe('Clients pagination and status UI', () => {
  it('renders exact range and reachable previous/next controls', async () => {
    const user = userEvent.setup()
    const onOffsetChange = vi.fn()
    renderI18n(
      <PaginationControls offset={50} itemCount={50} total={120} disabled={false} onOffsetChange={onOffsetChange} />,
    )
    expect(screen.getByText('51–100 of 120')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Previous' }))
    await user.click(screen.getByRole('button', { name: 'Next' }))
    expect(onOffsetChange).toHaveBeenNthCalledWith(1, 0)
    expect(onOffsetChange).toHaveBeenNthCalledWith(2, 100)
  })

  it('disables pagination at boundaries and while loading', () => {
    const { rerender } = render(
      <I18nProvider>
        <PaginationControls offset={0} itemCount={50} total={50} disabled={false} onOffsetChange={vi.fn()} />
      </I18nProvider>,
    )
    expect(screen.getByRole('button', { name: 'Previous' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Next' })).toBeDisabled()
    rerender(
      <I18nProvider>
        <PaginationControls offset={50} itemCount={50} total={200} disabled onOffsetChange={vi.fn()} />
      </I18nProvider>,
    )
    expect(screen.getByRole('button', { name: 'Previous' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Next' })).toBeDisabled()
  })

  it.each(['active', 'blocked', 'archived'] as const)('renders %s status', (status) => {
    renderI18n(<ClientStatusBadge status={status} />)
    expect(screen.getByText(status[0].toUpperCase() + status.slice(1))).toBeInTheDocument()
  })
})

describe('Clients confirmed commands', () => {
  it('makes archived users read-only', () => {
    renderI18n(
      <>
        <ClientUserActions
          userId={userId}
          userEmail="user@example.test"
          status="archived"
          pendingKey={null}
          onAction={vi.fn()}
          onReplacePassword={vi.fn()}
        />
      </>,
    )
    expect(screen.getByText('Archived records are read-only.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Block' })).not.toBeInTheDocument()
  })

  it('confirms TOTP reset and clears password before dispatch without persistence', async () => {
    const user = userEvent.setup()
    const onAction = vi.fn()
    const onReplacePassword = vi.fn()
    renderI18n(
      <ClientUserActions
        userId={userId}
        userEmail="user@example.test"
        status="active"
        pendingKey={null}
        onAction={onAction}
        onReplacePassword={onReplacePassword}
      />,
    )

    await user.click(screen.getByRole('button', { name: 'Reset authenticator' }))
    expect(screen.getByRole('dialog')).toHaveTextContent('user@example.test')
    await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Reset authenticator' }))
    expect(onAction).toHaveBeenCalledWith('reset-totp')

    await user.click(screen.getByRole('button', { name: 'Replace password' }))
    const passwordDialog = screen.getByRole('dialog')
    const password = within(passwordDialog).getByLabelText('New password')
    const confirmation = within(passwordDialog).getByLabelText('Confirm password')
    await user.type(password, 'StrongPass1')
    await user.type(confirmation, 'StrongPass1')
    await user.click(within(passwordDialog).getByRole('button', { name: 'Replace password' }))
    await waitFor(() => expect(onReplacePassword).toHaveBeenCalledWith('StrongPass1'))
    expect(password).toHaveValue('')
    expect(confirmation).toHaveValue('')
    expect(JSON.stringify(window.localStorage)).not.toContain('StrongPass1')
    expect(JSON.stringify(window.sessionStorage)).not.toContain('StrongPass1')
  })

  it('shows password validation and clears values on cancel', async () => {
    const user = userEvent.setup()
    renderI18n(
      <ClientUserActions
        userId={userId}
        userEmail="user@example.test"
        status="blocked"
        pendingKey={null}
        onAction={vi.fn()}
        onReplacePassword={vi.fn()}
      />,
    )
    expect(screen.getByRole('button', { name: 'Unblock' })).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Replace password' }))
    const dialog = screen.getByRole('dialog')
    await user.type(within(dialog).getByLabelText('New password'), 'weak')
    await user.click(within(dialog).getByRole('button', { name: 'Replace password' }))
    expect(screen.getByRole('alert')).toHaveTextContent('Enter matching passwords that meet the password policy.')
    await user.click(within(dialog).getByRole('button', { name: 'Cancel' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })
})
