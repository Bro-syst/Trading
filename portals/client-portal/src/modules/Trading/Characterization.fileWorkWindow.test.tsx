// Characterization (step 0 of the Trading refactor): the chat-management window cannot be closed (neither by
// its own button nor by the toggle; since step 5 neither by Escape nor by a press on the backdrop, which use the
// button's handler) while document work exists. The queue cards are not rendered while the
// window is open, so a real selection cannot arise there; the guard is therefore driven through the same
// hasAnyDocumentWork seam that TradingPageSafetyExtra.test.tsx uses.
import { fireEvent, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClientProvider } from '@tanstack/react-query'
import { createPortalQueryClient } from '@/core/query/createPortalQueryClient'
import { RecipientQueue } from './ui/RecipientQueue'

const state = vi.hoisted(() => ({ work: false, get: vi.fn() }))
vi.mock('@/core/api/apiClient', () => ({ apiClient: { get: state.get, post: vi.fn() } }))
vi.mock('@/core/auth/useAuth', () => ({ useAuth: () => ({ user: { clientAccountId: 'a', userId: 'u' } }) }))
vi.mock('./ui/DocumentUpload', async (original) => ({
  ...(await original<typeof import('./ui/DocumentUpload')>()),
  hasAnyDocumentWork: () => state.work,
}))

const counts = { pending: 0, review: 0, sent: 0, excluded: 0, withdrawn: 0 }
beforeEach(() => {
  sessionStorage.clear()
  state.work = false
  state.get.mockReset()
  state.get.mockImplementation((url: string) =>
    Promise.resolve({
      data: url.endsWith('/chats')
        ? {
            chats: [{ id: 7, name: 'Получатель', recipient: true, hidden: false, platform: 'telegram', counts }],
            past_dates: [],
          }
        : url.includes('chat-directory')
          ? { chats: [{ id: 7, name: 'Получатель', recipient: true, hidden: false, platform: 'telegram' }] }
          : { tasks: [], coverage: '' },
    }),
  )
})

test('with document work neither the close button nor the toggle closes the open window; without it both do', async () => {
  render(
    <QueryClientProvider client={createPortalQueryClient()}>
      <RecipientQueue initialDate="2026-11-20" onWithdraw={vi.fn()} />
    </QueryClientProvider>,
  )
  await userEvent.click(await screen.findByRole('button', { name: 'Управление чатами' }))
  const heading = await screen.findByRole('heading', { name: 'Управление чатами', level: 3 })
  state.work = true
  await userEvent.click(screen.getByRole('button', { name: 'Закрыть' }))
  expect(heading).toBeInTheDocument()
  expect(
    screen.getByText('Завершите работу с выбранными файлами перед сменой очереди или вкладки.'),
  ).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Закрыть управление чатами' }))
  expect(heading).toBeInTheDocument()
  state.work = false
  await userEvent.click(screen.getByRole('button', { name: 'Закрыть' }))
  expect(screen.queryByRole('heading', { name: 'Управление чатами', level: 3 })).not.toBeInTheDocument()
  expect(
    screen.queryByText('Завершите работу с выбранными файлами перед сменой очереди или вкладки.'),
  ).not.toBeInTheDocument()
})

test('with document work neither Escape nor the backdrop closes the open window, with the same message; without it both do', async () => {
  render(
    <QueryClientProvider client={createPortalQueryClient()}>
      <RecipientQueue initialDate="2026-11-20" onWithdraw={vi.fn()} />
    </QueryClientProvider>,
  )
  const toggle = await screen.findByRole('button', { name: 'Управление чатами' })
  await userEvent.click(toggle)
  const dialog = await screen.findByRole('dialog', { name: 'Управление чатами' })
  const message = 'Завершите работу с выбранными файлами перед сменой очереди или вкладки.'
  state.work = true
  await userEvent.keyboard('{Escape}')
  expect(dialog).toBeInTheDocument()
  expect(screen.getByText(message)).toBeInTheDocument()
  fireEvent.mouseDown(dialog.parentElement!)
  expect(dialog).toBeInTheDocument()
  expect(document.body.style.overflow).toBe('hidden')
  state.work = false
  fireEvent.mouseDown(dialog.parentElement!)
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  expect(screen.queryByText(message)).not.toBeInTheDocument()
  expect(toggle).toHaveFocus()
  await userEvent.click(toggle)
  await screen.findByRole('dialog', { name: 'Управление чатами' })
  await userEvent.keyboard('{Escape}')
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
})
