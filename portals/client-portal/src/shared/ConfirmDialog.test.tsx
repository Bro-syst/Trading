import { useState } from 'react'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { I18nProvider } from '@/core/i18n/I18nProvider'
import { ConfirmDialog } from './ConfirmDialog'

function Harness({ submitting = false }: { submitting?: boolean }) {
  const [open, setOpen] = useState(false)
  return (
    <I18nProvider>
      <button type="button" onClick={() => setOpen(true)}>
        Open confirmation
      </button>
      <ConfirmDialog
        isOpen={open}
        title="Confirm security action"
        description="This changes the current security state."
        confirmLabel="Confirm action"
        isSubmitting={submitting}
        onConfirm={() => setOpen(false)}
        onCancel={() => setOpen(false)}
      >
        <label>
          Verification code
          <input disabled={submitting} />
        </label>
      </ConfirmDialog>
    </I18nProvider>
  )
}

describe('ConfirmDialog accessibility boundary', () => {
  test('labels the modal, traps focus, closes on Escape and restores focus', async () => {
    const user = userEvent.setup()
    render(<Harness />)
    const trigger = screen.getByRole('button', { name: 'Open confirmation' })
    await user.click(trigger)

    const dialog = screen.getByRole('dialog', { name: 'Confirm security action' })
    expect(dialog).toHaveAccessibleDescription('This changes the current security state.')
    expect(dialog).toHaveAttribute('aria-modal', 'true')
    expect(document.body.style.overflow).toBe('hidden')
    await waitFor(() => expect(screen.getByRole('button', { name: 'Cancel' })).toHaveFocus())

    await user.tab({ shift: true })
    expect(screen.getByRole('textbox', { name: 'Verification code' })).toHaveFocus()
    await user.tab({ shift: true })
    expect(screen.getByRole('button', { name: 'Confirm action' })).toHaveFocus()
    await user.tab()
    expect(screen.getByRole('textbox', { name: 'Verification code' })).toHaveFocus()

    trigger.focus()
    await user.tab()
    expect(screen.getByRole('textbox', { name: 'Verification code' })).toHaveFocus()

    await user.keyboard('{Escape}')
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(trigger).toHaveFocus()
    expect(document.body.style.overflow).toBe('')
  })

  test('does not dismiss or submit while the owning command is pending', async () => {
    const user = userEvent.setup()
    render(<Harness submitting />)
    await user.click(screen.getByRole('button', { name: 'Open confirmation' }))
    await user.keyboard('{Escape}')

    const dialog = screen.getByRole('dialog')
    await waitFor(() => expect(dialog).toHaveFocus())
    await user.tab()
    expect(dialog).toHaveFocus()
    expect(screen.getByRole('button', { name: 'Cancel' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Confirm action' })).toBeDisabled()
  })
})
