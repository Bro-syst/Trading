import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClientProvider } from '@tanstack/react-query'
import { createPortalQueryClient } from '@/core/query/createPortalQueryClient'
import { SourceMessage } from './SourceMessage'
const get = vi.hoisted(() => vi.fn())
vi.mock('@/core/api/apiClient', () => ({ apiClient: { get } }))
const source = {
  id: 4,
  text: 'Исходный текст\n<без HTML>',
  date: '2026-11-20',
  time: null,
  author: null,
  chat: 'Чат А',
  platform: 'telegram',
}
function mount(id: unknown = 4) {
  return render(
    <QueryClientProvider client={createPortalQueryClient()}>
      <SourceMessage id={id} />
    </QueryClientProvider>,
  )
}
beforeEach(() => {
  get.mockReset()
  get.mockResolvedValue({ data: source })
})
test('loads authenticated source only on request and presents unmodified text and unknown metadata', async () => {
  mount()
  expect(get).not.toHaveBeenCalled()
  await userEvent.click(screen.getByRole('button', { name: 'Открыть исходное сообщение' }))
  expect(await screen.findByText(/Исходный текст/)).toHaveTextContent('<без HTML>')
  expect(screen.getByText('Чат: Чат А · Telegram')).toBeInTheDocument()
  expect(screen.getByText(/Время: не указано · Автор: не указан/)).toBeInTheDocument()
  expect(get).toHaveBeenCalledWith(
    '/api/client/v1/trading/messages/4',
    expect.objectContaining({ signal: expect.any(AbortSignal) }),
  )
})
test('reports inaccessible or changed source and retries', async () => {
  get
    .mockRejectedValueOnce({ status: 409 })
    .mockResolvedValueOnce({ data: { ...source, platform: 'whatsapp', time: '12:30', author: 'Оператор' } })
  mount()
  await userEvent.click(screen.getByRole('button', { name: 'Открыть исходное сообщение' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('недоступно или изменено')
  await userEvent.click(screen.getByRole('button', { name: 'Повторить загрузку сообщения' }))
  expect(await screen.findByText('Чат: Чат А · WhatsApp')).toBeInTheDocument()
  expect(screen.getByText(/12:30 · Автор: Оператор/)).toBeInTheDocument()
})
test.each([
  { ...source, id: 5 },
  { ...source, text: null },
])('rejects mismatched or malformed source', async (data) => {
  get.mockResolvedValue({ data })
  mount()
  await userEvent.click(screen.getByRole('button', { name: 'Открыть исходное сообщение' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Не удалось открыть')
})
test.each([null, 0, -1, '4', 2.5])('does not offer a request for invalid id %s', (id) => {
  mount(id)
  expect(screen.queryByRole('button')).not.toBeInTheDocument()
  expect(get).not.toHaveBeenCalled()
})
test('closing and reopening requests a fresh source and ignores the earlier response', async () => {
  let complete!: (value: unknown) => void
  get
    .mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          complete = resolve
        }),
    )
    .mockResolvedValueOnce({ data: { ...source, text: 'Новое содержимое', platform: null } })
  mount()
  await userEvent.click(screen.getByRole('button', { name: 'Открыть исходное сообщение' }))
  expect(await screen.findByRole('status')).toHaveTextContent('Загружаем')
  await userEvent.click(screen.getByRole('button', { name: 'Закрыть исходное сообщение' }))
  await userEvent.click(screen.getByRole('button', { name: 'Открыть исходное сообщение' }))
  expect(await screen.findByText('Новое содержимое')).toBeInTheDocument()
  complete({ data: source })
  await waitFor(() => expect(screen.queryByText(/Исходный текст/)).not.toBeInTheDocument())
  expect(screen.getByText('Чат: Чат А · Мессенджер не указан')).toBeInTheDocument()
  expect(get).toHaveBeenCalledTimes(2)
})
