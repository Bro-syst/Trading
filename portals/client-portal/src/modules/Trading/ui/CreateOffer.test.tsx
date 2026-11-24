import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClientProvider } from '@tanstack/react-query'
import { createPortalQueryClient } from '@/core/query/createPortalQueryClient'
import { CreateOffer } from './CreateOffer'
const identity = vi.hoisted(() => ({ userId: 'user-a', clientAccountId: 'account-a' }))
vi.mock('@/core/auth/useAuth', () => ({ useAuth: () => ({ user: identity }) }))
const api = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }))
vi.mock('@/core/api/apiClient', () => ({ apiClient: api }))
const item = {
  term_id: 10,
  company: 'Пример',
  inn: null,
  source_chat: 'Чат',
  date: '2026-11-20',
  offer_type: 'company',
  terms: {},
  client_fields: {},
  unknown: [],
  match: 'full',
}
function mount(onCreated = vi.fn()) {
  return render(
    <QueryClientProvider client={createPortalQueryClient()}>
      <CreateOffer date="2026-11-20" onCreated={onCreated} />
    </QueryClientProvider>,
  )
}
beforeEach(() => {
  identity.userId = 'user-a'
  identity.clientAccountId = 'account-a'
  sessionStorage.clear()
  api.get.mockReset()
  api.post.mockReset()
  api.get.mockImplementation((url: string) =>
    Promise.resolve({
      data: url.includes('chat-directory')
        ? {
            chats: [
              { id: 1, name: 'Чат', hidden: false },
              { id: 2, name: 'Скрыт', hidden: true },
            ],
          }
        : url.includes('product-groups')
          ? { groups: ['Группа'] }
          : url.includes('vat-options')
            ? { values: ['не указан', 'НДС 10%'] }
            : { companies: [{ id: 3, name: 'Компания', inn: '1234567890' }] },
    }),
  )
})
async function fill() {
  await screen.findByRole('option', { name: 'Чат' })
  await userEvent.selectOptions(screen.getByLabelText('Тип предложения'), 'company')
  await userEvent.selectOptions(screen.getByLabelText('Чат-источник'), '1')
  await userEvent.type(screen.getByLabelText('Название компании'), 'Пример')
}
test('creates a company offer with the catalog and renders returned card through callback', async () => {
  const done = vi.fn()
  api.post.mockResolvedValue({ data: { item, term_id: item.term_id, invoice_id: null, duplicate: false } })
  mount(done)
  await fill()
  expect(screen.queryByRole('option', { name: 'Скрыт' })).not.toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Найти компанию' }))
  await screen.findByRole('option', { name: /Компания · ИНН/ })
  await userEvent.selectOptions(screen.getByLabelText('Компания из справочника'), '3')
  await userEvent.type(screen.getByLabelText('Исходная ставка, %'), '10')
  await userEvent.click(screen.getByRole('checkbox', { name: 'Группа' }))
  await userEvent.click(screen.getByRole('button', { name: 'Создать предложение' }))
  await waitFor(() => expect(done).toHaveBeenCalledWith('2026-11-20', item))
  expect(api.post).toHaveBeenCalledWith(
    '/api/client/v1/trading/offers/create',
    expect.objectContaining({
      company: { id: 3, name: 'Компания', inn: '1234567890' },
      source_rate: '10',
      groups: ['Группа'],
      invoice: null,
      vat_condition: 'не указан',
      operation_id: expect.any(String),
    }),
  )
  expect(sessionStorage.getItem('trading-create-pending-v2:account-a:user-a')).toBeNull()
})
test('the request type is the first field of the form: receive payment by default, send payment when chosen', async () => {
  api.post.mockResolvedValue({ data: { item, term_id: item.term_id, invoice_id: null, duplicate: false } })
  mount(vi.fn())
  const select = screen.getByLabelText('Тип запроса')
  expect(select).toHaveValue('receive_payment')
  expect(select.closest('form')!.querySelector('select, input')).toBe(select)
  await fill()
  await userEvent.click(screen.getByRole('button', { name: 'Создать предложение' }))
  await waitFor(() => expect(api.post).toHaveBeenCalledTimes(1))
  expect(api.post.mock.calls[0][1]).toEqual(expect.objectContaining({ request_type: 'receive_payment' }))
})
test('a chosen send payment type is sent with the new offer', async () => {
  api.post.mockResolvedValue({ data: { item, term_id: item.term_id, invoice_id: null, duplicate: false } })
  mount(vi.fn())
  await userEvent.selectOptions(screen.getByLabelText('Тип запроса'), 'send_payment')
  await fill()
  await userEvent.click(screen.getByRole('button', { name: 'Создать предложение' }))
  await waitFor(() => expect(api.post).toHaveBeenCalledTimes(1))
  expect(api.post.mock.calls[0][1]).toEqual(expect.objectContaining({ request_type: 'send_payment' }))
})
test('retries the identical operation after unknown outcome, including after remount', async () => {
  api.post
    .mockRejectedValueOnce({ kind: 'network' })
    .mockResolvedValueOnce({ data: { item, term_id: item.term_id, invoice_id: null, duplicate: true } })
  const done = vi.fn()
  const view = mount(done)
  await fill()
  await userEvent.click(screen.getByRole('button', { name: 'Создать предложение' }))
  expect(await screen.findByRole('alert')).toBeInTheDocument()
  const payload = api.post.mock.calls[0][1]
  view.unmount()
  mount(done)
  expect(screen.getByLabelText('Название компании')).toHaveValue('Пример')
  expect(screen.getByLabelText('Название компании')).toBeDisabled()
  await userEvent.click(screen.getByRole('button', { name: 'Повторить создание' }))
  await waitFor(() => expect(done).toHaveBeenCalled())
  expect(api.post.mock.calls[1][1]).toEqual(payload)
})
test('definite rejection preserves editable form and corrected submission uses a new key', async () => {
  api.post
    .mockRejectedValueOnce({ status: 409 })
    .mockResolvedValueOnce({ data: { item, term_id: item.term_id, invoice_id: null, duplicate: false } })
  const done = vi.fn()
  mount(done)
  await fill()
  await userEvent.click(screen.getByRole('button', { name: 'Создать предложение' }))
  expect(await screen.findByText(/ввод сохранён/)).toBeInTheDocument()
  expect(screen.getByLabelText('Название компании')).toHaveValue('Пример')
  await userEvent.type(screen.getByLabelText('Название компании'), ' 2')
  await userEvent.click(screen.getByRole('button', { name: 'Создать предложение' }))
  await waitFor(() => expect(done).toHaveBeenCalled())
  expect(api.post.mock.calls[1][1].operation_id).not.toEqual(api.post.mock.calls[0][1].operation_id)
})
test('prevents simultaneous submissions and retains the payload after server failure', async () => {
  let reject!: (error: unknown) => void
  api.post.mockImplementationOnce(
    () =>
      new Promise((_resolve, rejectRequest) => {
        reject = rejectRequest
      }),
  )
  mount()
  await fill()
  const button = screen.getByRole('button', { name: 'Создать предложение' })
  await userEvent.dblClick(button)
  expect(api.post).toHaveBeenCalledTimes(1)
  reject({ status: 503 })
  expect(await screen.findByRole('alert')).toBeInTheDocument()
  expect(screen.getByLabelText('Название компании')).toBeDisabled()
  expect(sessionStorage.getItem('trading-create-pending-v2:account-a:user-a')).not.toBeNull()
})
test('rejects invalid bank and identity data before posting', async () => {
  mount()
  await fill()
  await userEvent.type(screen.getByLabelText('БИК'), '123')
  await userEvent.click(screen.getByRole('button', { name: 'Создать предложение' }))
  expect(screen.getByRole('alert')).toHaveTextContent('БИК')
  expect(api.post).not.toHaveBeenCalled()
})
test('restores a draft and selected company without exposing it to another user', async () => {
  const view = mount()
  await fill()
  await userEvent.click(screen.getByRole('button', { name: 'Найти компанию' }))
  await screen.findByRole('option', { name: /Компания · ИНН/ })
  await userEvent.selectOptions(screen.getByLabelText('Компания из справочника'), '3')
  view.unmount()
  identity.userId = 'user-b'
  const other = mount()
  expect(screen.getByLabelText('Название компании')).toHaveValue('')
  other.unmount()
  identity.userId = 'user-a'
  mount()
  expect(screen.getByLabelText('Название компании')).toHaveValue('Компания')
  expect(screen.getByLabelText('Компания из справочника')).toHaveValue('3')
  expect(screen.getByRole('option', { name: /ID 3/ })).toBeInTheDocument()
})
test('keeps the original snapshot locked after an ambiguous attempt followed by 409', async () => {
  api.post.mockRejectedValueOnce({ kind: 'network' }).mockRejectedValueOnce({ status: 409 })
  mount()
  await fill()
  await userEvent.click(screen.getByRole('button', { name: 'Создать предложение' }))
  await screen.findByRole('alert')
  const original = sessionStorage.getItem('trading-create-pending-v2:account-a:user-a')
  await userEvent.click(screen.getByRole('button', { name: 'Повторить создание' }))
  await waitFor(() => expect(api.post).toHaveBeenCalledTimes(2))
  expect(sessionStorage.getItem('trading-create-pending-v2:account-a:user-a')).toBe(original)
  expect(screen.getByLabelText('Название компании')).toBeDisabled()
  expect(api.post.mock.calls[1][1]).toEqual(api.post.mock.calls[0][1])
})

test('catalogue failures block submission and can be retried independently', async () => {
  api.get.mockRejectedValue(new Error('offline'))
  mount()
  expect(await screen.findByText(/Не удалось загрузить чаты/)).toBeInTheDocument()
  expect(await screen.findByText(/Не удалось загрузить группы/)).toBeInTheDocument()
  expect(await screen.findByText(/Не удалось загрузить НДС/)).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Создать предложение' })).toBeDisabled()
  api.get.mockImplementation((url: string) =>
    Promise.resolve({
      data: url.includes('chat-directory')
        ? { chats: [{ id: 1, name: 'Чат', hidden: false }] }
        : url.includes('product-groups')
          ? { groups: ['Группа'] }
          : { values: ['не указан'] },
    }),
  )
  await userEvent.click(screen.getByRole('button', { name: 'Повторить чаты' }))
  await userEvent.click(screen.getByRole('button', { name: 'Повторить группы' }))
  await userEvent.click(screen.getByRole('button', { name: 'Повторить НДС' }))
  expect(await screen.findByRole('option', { name: 'Чат' })).toBeInTheDocument()
  await waitFor(() => expect(screen.getByRole('button', { name: 'Создать предложение' })).toBeEnabled())
})
test('company lookup reports missing input, errors and empty results', async () => {
  mount()
  await userEvent.click(screen.getByRole('button', { name: 'Найти компанию' }))
  expect(screen.getByText('Введите название или ИНН для поиска.')).toBeInTheDocument()
  await userEvent.type(screen.getByLabelText('ИНН'), '1234567890')
  api.get.mockRejectedValueOnce(new Error('offline'))
  await userEvent.click(screen.getByRole('button', { name: 'Найти компанию' }))
  expect(await screen.findByText('Не удалось загрузить компании. Повторите поиск.')).toBeInTheDocument()
  api.get.mockResolvedValueOnce({ data: { companies: [] } })
  await userEvent.click(screen.getByRole('button', { name: 'Найти компанию' }))
  expect(await screen.findByText('Совпадений не найдено.')).toBeInTheDocument()
})
test('persists edited fields and group removal, then restores them', async () => {
  const view = mount()
  await fill()
  await userEvent.type(screen.getByLabelText('Назначение'), 'Запчасти')
  await userEvent.type(screen.getByLabelText('Наценка, п.п.'), '2')
  await userEvent.type(screen.getByLabelText('Цена для передачи, %'), '12')
  await userEvent.type(screen.getByLabelText('Расчётный счёт'), '12345678901234567890')
  await userEvent.selectOptions(screen.getByLabelText('Выдача'), 'Через день')
  await userEvent.selectOptions(screen.getByLabelText('НДС компании'), 'НДС 10%')
  await userEvent.selectOptions(screen.getByLabelText('НДС предложения'), 'НДС 10%')
  await userEvent.selectOptions(screen.getByLabelText('Светофор'), 'red')
  await userEvent.click(screen.getByRole('checkbox', { name: 'Группа' }))
  await userEvent.click(screen.getByRole('checkbox', { name: 'Группа' }))
  await userEvent.type(screen.getByLabelText('Исходное сообщение'), 'Источник')
  await userEvent.type(screen.getByLabelText('Комментарий для клиента'), 'Комментарий')
  view.unmount()
  mount()
  expect(screen.getByLabelText('Назначение')).toHaveValue('Запчасти')
  expect(screen.getByLabelText('Комментарий для клиента')).toHaveValue('Комментарий')
  expect(screen.getByLabelText('Выдача')).toHaveValue('Через день')
  expect(await screen.findByRole('checkbox', { name: 'Группа' })).not.toBeChecked()
})
test('invalid INN and account do not submit', async () => {
  mount()
  await fill()
  await userEvent.type(screen.getByLabelText('ИНН'), '123')
  await userEvent.click(screen.getByRole('button', { name: 'Создать предложение' }))
  expect(screen.getByRole('alert')).toHaveTextContent('ИНН')
  await userEvent.clear(screen.getByLabelText('ИНН'))
  await userEvent.type(screen.getByLabelText('Расчётный счёт'), '12')
  await userEvent.click(screen.getByRole('button', { name: 'Создать предложение' }))
  expect(screen.getByRole('alert')).toHaveTextContent('расчётный счёт')
  expect(api.post).not.toHaveBeenCalled()
})
