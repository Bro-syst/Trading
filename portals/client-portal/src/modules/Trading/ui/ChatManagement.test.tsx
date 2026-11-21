import { act, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { ChatManagement } from './ChatManagement'
const api = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }))
vi.mock('@/core/api/apiClient', () => ({ apiClient: api }))
const visible = { id: 1, name: 'Источник', recipient: false, hidden: false, platform: 'telegram' }
const hidden = { id: 2, name: 'Скрытый', recipient: true, hidden: true, platform: 'whatsapp' }
const owner = 'account:user'
const key = `trading-chat-management-v1:${owner}`
const mount = () => render(<ChatManagement owner={owner} date="2026-11-21" onUpdated={vi.fn()} />)
beforeEach(() => {
  sessionStorage.clear()
  api.get.mockReset()
  api.post.mockReset()
  api.get.mockResolvedValue({ data: { chats: [visible, hidden] } })
  api.post.mockResolvedValue({ data: {} })
})
test('creates only after selecting messenger and requires comparison', async () => {
  mount()
  await screen.findByText('Скрытый', { selector: 'strong' })
  expect(screen.getByRole('button', { name: 'Показать чат: Скрытый' })).toBeInTheDocument()
  await userEvent.type(screen.getByLabelText('Название нового чата'), 'Новый')
  expect(screen.getByRole('button', { name: 'Добавить чат' })).toBeDisabled()
  await userEvent.selectOptions(screen.getByLabelText('Мессенджер нового чата'), 'telegram')
  await userEvent.click(screen.getByRole('button', { name: 'Добавить чат' }))
  expect(api.post).toHaveBeenCalledWith(
    '/api/client/v1/trading/chat',
    { name: 'Новый', platform: 'telegram' },
    { skipAuthRefresh: true },
  )
  expect(await screen.findByText(/Проверяем список чатов/)).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Добавить чат' })).toBeDisabled()
  await userEvent.click(screen.getByRole('button', { name: 'Проверить ещё раз' }))
  await screen.findByRole('button', { name: 'Продолжить' })
  await userEvent.click(screen.getByRole('button', { name: 'Продолжить' }))
  expect(sessionStorage.getItem(key)).toBeNull()
})
test('a confirmed create reads the catalog at once and reports success without an alert', async () => {
  mount()
  await screen.findByText('Скрытый', { selector: 'strong' })
  const reads = api.get.mock.calls.length
  await userEvent.type(screen.getByLabelText('Название нового чата'), 'Новый')
  await userEvent.selectOptions(screen.getByLabelText('Мессенджер нового чата'), 'telegram')
  await userEvent.click(screen.getByRole('button', { name: 'Добавить чат' }))
  expect(await screen.findByRole('button', { name: 'Продолжить' })).toBeEnabled()
  expect(api.get.mock.calls.length).toBe(reads + 1)
  expect(api.post).toHaveBeenCalledTimes(1)
  expect(screen.getByText(/Сервер подтвердил запрос/).closest('[role]')).toHaveAttribute('role', 'status')
})
test('duplicate hidden name requires explicit restoration', async () => {
  mount()
  await screen.findByText('Скрытый', { selector: 'strong' })
  await userEvent.type(screen.getByLabelText('Название нового чата'), 'Скрытый')
  await userEvent.selectOptions(screen.getByLabelText('Мессенджер нового чата'), 'telegram')
  await userEvent.click(screen.getByRole('button', { name: 'Добавить чат' }))
  expect(screen.getByText(/Если он скрыт, сначала покажите его/)).toBeInTheDocument()
  expect(api.post).not.toHaveBeenCalled()
})
test.each([
  [
    'Назначить получателя: Источник',
    '/api/client/v1/trading/recipient',
    { chat_id: 1, enabled: true, reason: 'Решение пользователя в интерфейсе' },
  ],
  [
    'Показать чат: Скрытый',
    '/api/client/v1/trading/chat-visibility',
    { chat_id: 2, hidden: false, reason: 'Решение пользователя в интерфейсе' },
  ],
])('sends guarded change for %s', async (label, path, payload) => {
  mount()
  await screen.findByText('Источник', { selector: 'strong' })
  await userEvent.click(screen.getByRole('button', { name: label }))
  expect(api.post).toHaveBeenCalledWith(path, payload, { skipAuthRefresh: true })
  expect(await screen.findByText(/этого изменения не видно/)).toBeInTheDocument()
})
test('uncertain platform update is locked across remount and never retried', async () => {
  api.post.mockRejectedValueOnce({ kind: 'network' })
  const view = mount()
  await screen.findByText('Источник', { selector: 'strong' })
  await userEvent.selectOptions(screen.getByLabelText('Мессенджер Источник'), 'whatsapp')
  expect(api.post).toHaveBeenCalledWith(
    '/api/client/v1/trading/chat-platform',
    { chat_id: 1, platform: 'whatsapp', reason: 'Уточнение пользователя в интерфейсе' },
    { skipAuthRefresh: true },
  )
  expect(await screen.findByText(/Результат не подтверждён/)).toBeInTheDocument()
  view.unmount()
  mount()
  expect(await screen.findByText(/Незавершённая операция/)).toBeInTheDocument()
  expect(screen.getByLabelText('Мессенджер Источник')).toBeDisabled()
  expect(api.post).toHaveBeenCalledTimes(1)
})
test('failed comparison retains pending until explicit successful comparison', async () => {
  sessionStorage.setItem(
    key,
    JSON.stringify({ date: '2026-11-21', operation: { kind: 'recipient', chat_id: 1, enabled: true, reason: 'Тест' } }),
  )
  api.get
    .mockRejectedValueOnce(new Error('offline'))
    .mockRejectedValueOnce(new Error('offline'))
    .mockResolvedValueOnce({ data: { chats: [visible, hidden] } })
  mount()
  expect(await screen.findByText(/Не удалось загрузить список чатов/)).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Проверить ещё раз' }))
  expect(await screen.findByText(/Не удалось загрузить список чатов/)).toBeInTheDocument()
  expect(sessionStorage.getItem(key)).not.toBeNull()
  await userEvent.click(screen.getByRole('button', { name: 'Проверить ещё раз' }))
  await screen.findByRole('button', { name: 'Продолжить' })
  expect(sessionStorage.getItem(key)).not.toBeNull()
  await userEvent.click(screen.getByRole('button', { name: 'Продолжить' }))
  expect(sessionStorage.getItem(key)).toBeNull()
  expect(api.post).not.toHaveBeenCalled()
})
test('corrupt pending data blocks writes until comparison', async () => {
  sessionStorage.setItem(key, '{')
  mount()
  expect(await screen.findByText(/Сведения о попытке повреждены/)).toBeInTheDocument()
  expect(screen.getByLabelText('Название нового чата')).toBeDisabled()
  expect(screen.queryByRole('button', { name: 'Продолжить' })).not.toBeInTheDocument()
  expect(sessionStorage.getItem(key)).not.toBeNull()
})
test('in-flight request survives closing the panel and unlocks comparison only after settlement', async () => {
  let complete!: (value: unknown) => void
  api.post.mockImplementationOnce(
    () =>
      new Promise((resolve) => {
        complete = resolve
      }),
  )
  const view = mount()
  await screen.findByText('Источник', { selector: 'strong' })
  await userEvent.click(screen.getByRole('button', { name: 'Назначить получателя: Источник' }))
  view.unmount()
  mount()
  expect(screen.getByRole('button', { name: 'Проверить ещё раз' })).toBeDisabled()
  expect(api.post).toHaveBeenCalledTimes(1)
  await act(async () => {
    complete({ data: {} })
  })
  await vi.waitFor(() => expect(screen.getByRole('button', { name: 'Проверить ещё раз' })).toBeEnabled())
  await userEvent.click(screen.getByRole('button', { name: 'Проверить ещё раз' }))
  expect(await screen.findByRole('button', { name: 'Продолжить' })).toBeEnabled()
  expect(api.post).toHaveBeenCalledTimes(1)
})
test.each([
  [
    'Снять получателя: Скрытый',
    '/api/client/v1/trading/recipient',
    { chat_id: 2, enabled: false, reason: 'Решение пользователя в интерфейсе' },
  ],
  [
    'Скрыть чат: Источник',
    '/api/client/v1/trading/chat-visibility',
    { chat_id: 1, hidden: true, reason: 'Решение пользователя в интерфейсе' },
  ],
])('preserves history when changing %s', async (label, path, body) => {
  mount()
  await screen.findByText('Источник', { selector: 'strong' })
  await userEvent.click(screen.getByRole('button', { name: label }))
  expect(api.post).toHaveBeenCalledWith(path, body, { skipAuthRefresh: true })
})
test('unknown messenger remains unspecified until a user selects one', async () => {
  api.get.mockResolvedValue({ data: { chats: [{ ...visible, platform: null }] } })
  mount()
  await screen.findByText('Источник', { selector: 'strong' })
  expect(screen.getByLabelText('Мессенджер Источник')).toHaveValue('')
  await userEvent.selectOptions(screen.getByLabelText('Мессенджер Источник'), 'telegram')
  expect(api.post).toHaveBeenCalledWith(
    '/api/client/v1/trading/chat-platform',
    { chat_id: 1, platform: 'telegram', reason: 'Уточнение пользователя в интерфейсе' },
    { skipAuthRefresh: true },
  )
})
test('a confirmed create that the catalog already shows releases the intent without a click', async () => {
  mount()
  await screen.findByText('Скрытый', { selector: 'strong' })
  api.get.mockResolvedValue({
    data: { chats: [visible, hidden, { id: 3, name: 'Новый', recipient: false, hidden: false, platform: 'telegram' }] },
  })
  await userEvent.type(screen.getByLabelText('Название нового чата'), 'Новый')
  await userEvent.selectOptions(screen.getByLabelText('Мессенджер нового чата'), 'telegram')
  await userEvent.click(screen.getByRole('button', { name: 'Добавить чат' }))
  expect(await screen.findByText(/видно в списке чатов/)).toBeInTheDocument()
  expect(sessionStorage.getItem(key)).toBeNull()
  expect(screen.queryByRole('button', { name: 'Продолжить' })).not.toBeInTheDocument()
  expect(screen.getByLabelText('Название нового чата')).toBeEnabled()
  expect(api.post).toHaveBeenCalledTimes(1)
})
test('a confirmed create the catalog does not show keeps the manual comparison', async () => {
  mount()
  await screen.findByText('Скрытый', { selector: 'strong' })
  await userEvent.type(screen.getByLabelText('Название нового чата'), 'Новый')
  await userEvent.selectOptions(screen.getByLabelText('Мессенджер нового чата'), 'telegram')
  await userEvent.click(screen.getByRole('button', { name: 'Добавить чат' }))
  expect(await screen.findByText(/этого изменения не видно/)).toBeInTheDocument()
  expect(sessionStorage.getItem(key)).not.toBeNull()
  expect(screen.getByRole('button', { name: 'Продолжить' })).toBeEnabled()
})
test('a stored intent whose result the catalog already shows is released when the dialog opens', async () => {
  sessionStorage.setItem(
    key,
    JSON.stringify({ date: '2026-11-21', operation: { kind: 'create', name: 'Источник', platform: 'telegram' } }),
  )
  mount()
  expect(await screen.findByText(/Предыдущее изменение найдено в списке чатов/)).toBeInTheDocument()
  expect(sessionStorage.getItem(key)).toBeNull()
  expect(screen.queryByText(/Незавершённая операция/)).not.toBeInTheDocument()
  expect(screen.getByLabelText('Название нового чата')).toBeEnabled()
  expect(api.post).not.toHaveBeenCalled()
})
test('an unknown outcome is explained in plain words and the catalog is read at once', async () => {
  api.post.mockRejectedValueOnce({ kind: 'network' })
  mount()
  await screen.findByText('Источник', { selector: 'strong' })
  const reads = api.get.mock.calls.length
  await userEvent.type(screen.getByLabelText('Название нового чата'), 'Новый')
  await userEvent.selectOptions(screen.getByLabelText('Мессенджер нового чата'), 'telegram')
  await userEvent.click(screen.getByRole('button', { name: 'Добавить чат' }))
  expect(await screen.findByText(/Чтобы не создать дубль/, { selector: 'p:not([role])' })).toBeInTheDocument()
  expect(await screen.findByText(/этого изменения не видно/)).toBeInTheDocument()
  expect(api.get.mock.calls.length).toBe(reads + 1)
  expect(screen.getByRole('button', { name: 'Продолжить' })).toBeEnabled()
})
