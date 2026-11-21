import { act, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { DocumentUpload, hasAnyDocumentWork } from './DocumentUpload'
const api = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }))
vi.mock('@/core/api/apiClient', () => ({ apiClient: api }))
vi.mock('@/core/auth/useAuth', () => ({ useAuth: () => ({ user: { clientAccountId: 'a', userId: 'u' } }) }))
const card = {
  term_id: 44,
  company: 'Компания',
  inn: null,
  source_chat: 'Чат',
  date: '2026-11-20',
  offer_type: 'company',
  terms: {},
  client_fields: {},
  unknown: [],
  match: 'full',
  version: 'v1',
  documents: [{ id: 4, name: 'Есть.txt', intact: true, status: 'unverified', share_selected: false }],
  company_documents: [],
}
test('stale card freezes upload and sharing but permits discarding selected files', async () => {
  sessionStorage.clear()
  api.post.mockReset()
  const view = render(<DocumentUpload card={card} onUpdated={vi.fn()} />)
  await userEvent.upload(screen.getByLabelText('Файлы компании'), new File(['x'], 'Новый.txt'))
  expect(hasAnyDocumentWork('a:u')).toBe(true)
  view.rerender(<DocumentUpload card={card} onUpdated={vi.fn()} paused />)
  expect(screen.getByRole('button', { name: 'Загрузить файлы' })).toBeDisabled()
  expect(screen.getByRole('checkbox', { name: 'Для отправки: Есть.txt' })).toBeDisabled()
  await userEvent.click(screen.getByRole('button', { name: 'Сбросить выбранные файлы' }))
  expect(hasAnyDocumentWork('a:u')).toBe(false)
  expect(api.post).not.toHaveBeenCalled()
})
test('reopening during file hashing does not allow another selection or write until the old attempt ends', async () => {
  let finish!: (value: ArrayBuffer) => void
  const digest = vi.fn(
    () =>
      new Promise<ArrayBuffer>((resolve) => {
        finish = resolve
      }),
  )
  Object.defineProperty(crypto, 'subtle', { value: { digest }, configurable: true })
  sessionStorage.clear()
  api.post.mockReset()
  const view = render(<DocumentUpload card={card} onUpdated={vi.fn()} />)
  await userEvent.upload(screen.getByLabelText('Файлы компании'), new File(['x'], 'Новый.txt'))
  await userEvent.click(screen.getByRole('button', { name: 'Загрузить файлы' }))
  await vi.waitFor(() => expect(digest).toHaveBeenCalled())
  view.unmount()
  render(<DocumentUpload card={card} onUpdated={vi.fn()} />)
  expect(screen.getByLabelText('Файлы компании')).toBeDisabled()
  expect(screen.getByRole('checkbox', { name: 'Для отправки: Есть.txt' })).toBeDisabled()
  await act(async () => {
    finish(new Uint8Array(32).buffer)
  })
  await vi.waitFor(() => expect(screen.getByLabelText('Файлы компании')).toBeEnabled())
  expect(api.post).not.toHaveBeenCalled()
})
