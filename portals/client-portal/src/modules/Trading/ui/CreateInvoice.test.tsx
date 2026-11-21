import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClientProvider } from '@tanstack/react-query'
import { createPortalQueryClient } from '@/core/query/createPortalQueryClient'
import { CreateOffer } from './CreateOffer'
const identity = vi.hoisted(() => ({ userId: 'invoice-user', clientAccountId: 'invoice-account' }))
const api = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }))
vi.mock('@/core/auth/useAuth', () => ({ useAuth: () => ({ user: identity }) }))
vi.mock('@/core/api/apiClient', () => ({ apiClient: api }))
const item = {
  term_id: 12,
  company: 'Поставщик',
  inn: null,
  source_chat: 'Чат',
  date: '2026-11-20',
  offer_type: 'invoice',
  terms: {},
  client_fields: {},
  unknown: [],
  match: 'possible',
  invoice: { id: 5, number: '123' },
}
function mount(done = vi.fn()) {
  return render(
    <QueryClientProvider client={createPortalQueryClient()}>
      <CreateOffer date="2026-11-20" onCreated={done} />
    </QueryClientProvider>,
  )
}
beforeEach(() => {
  sessionStorage.clear()
  api.get.mockReset()
  api.post.mockReset()
  api.get.mockImplementation((url: string) =>
    Promise.resolve({
      data: url.includes('chat-directory')
        ? { chats: [{ id: 1, name: 'Чат', hidden: false }] }
        : url.includes('product-groups')
          ? { groups: [] }
          : { values: ['не указан'] },
    }),
  )
})
async function fill() {
  await screen.findByRole('option', { name: 'Чат' })
  await userEvent.selectOptions(screen.getByLabelText('Чат-источник'), '1')
  await userEvent.type(screen.getByLabelText('Название компании'), 'Поставщик')
  await userEvent.selectOptions(screen.getByLabelText('Тип предложения'), 'invoice')
}
test('sends all invoice fields and retains the source text with the created card', async () => {
  const done = vi.fn()
  api.post.mockResolvedValue({ data: { item, term_id: 12, invoice_id: 5, duplicate: false } })
  mount(done)
  await fill()
  for (const [label, value] of [
    ['Номер счёта', ' 123 '],
    ['Дата счёта', '2026-11-19'],
    ['Сумма счёта', '1200,50'],
    ['Валюта счёта', 'RUB'],
    ['Оплатить до', '2026-11-30'],
    ['За что оплата', 'Материалы'],
    ['НДС счёта', '10%'],
    ['Описание счёта', 'Описание'],
  ])
    await userEvent.type(screen.getByLabelText(label), value)
  await userEvent.type(screen.getByLabelText('Исходное сообщение'), 'Сообщение источника')
  await userEvent.click(screen.getByRole('button', { name: 'Создать предложение' }))
  await waitFor(() => expect(done).toHaveBeenCalledWith('2026-11-20', item))
  expect(api.post.mock.calls[0][1]).toMatchObject({
    offer_type: 'invoice',
    source_text: 'Сообщение источника',
    operation_id: expect.any(String),
    invoice: {
      number: '123',
      date: '2026-11-19',
      amount: '1200,50',
      currency: 'RUB',
      due_date: '2026-11-30',
      subject: 'Материалы',
      vat: '10%',
      description: 'Описание',
    },
  })
})
test('persists draft across remount and sends unknown fields as null', async () => {
  api.post.mockResolvedValue({ data: { item, term_id: 12, invoice_id: 5, duplicate: false } })
  const view = mount()
  await fill()
  await userEvent.type(screen.getByLabelText('Номер счёта'), '123')
  view.unmount()
  mount()
  expect(screen.getByLabelText('Тип предложения')).toHaveValue('invoice')
  expect(screen.getByLabelText('Номер счёта')).toHaveValue('123')
  await screen.findByRole('option', { name: 'Чат' })
  await userEvent.click(screen.getByRole('button', { name: 'Создать предложение' }))
  await waitFor(() => expect(api.post).toHaveBeenCalled())
  expect(api.post.mock.calls[0][1].invoice).toEqual({
    number: '123',
    date: null,
    amount: null,
    currency: null,
    due_date: null,
    subject: null,
    vat: null,
    description: null,
  })
})
test('unknown outcome restores invoice and retries identical operation even after 409', async () => {
  api.post
    .mockRejectedValueOnce({ kind: 'network' })
    .mockRejectedValueOnce({ status: 409 })
    .mockResolvedValueOnce({ data: { item, term_id: 12, invoice_id: 5, duplicate: true } })
  const done = vi.fn()
  const view = mount(done)
  await fill()
  await userEvent.type(screen.getByLabelText('Сумма счёта'), '500')
  await userEvent.click(screen.getByRole('button', { name: 'Создать предложение' }))
  await screen.findByRole('alert')
  const payload = api.post.mock.calls[0][1]
  view.unmount()
  mount(done)
  expect(screen.getByLabelText('Сумма счёта')).toHaveValue('500')
  expect(screen.getByLabelText('Сумма счёта')).toBeDisabled()
  await userEvent.click(screen.getByRole('button', { name: 'Повторить создание' }))
  await waitFor(() => expect(api.post).toHaveBeenCalledTimes(2))
  expect(screen.getByLabelText('Тип предложения')).toBeDisabled()
  await userEvent.click(screen.getByRole('button', { name: 'Повторить создание' }))
  await waitFor(() => expect(done).toHaveBeenCalled())
  expect(api.post.mock.calls[1][1]).toEqual(payload)
  expect(api.post.mock.calls[2][1]).toEqual(payload)
})
test('switching type keeps draft values but company request has no invoice', async () => {
  api.post.mockResolvedValue({
    data: { item: { ...item, offer_type: 'company', invoice: null }, term_id: 12, invoice_id: null, duplicate: false },
  })
  mount()
  await fill()
  await userEvent.type(screen.getByLabelText('Номер счёта'), '123')
  await userEvent.selectOptions(screen.getByLabelText('Тип предложения'), 'company')
  expect(screen.queryByLabelText('Номер счёта')).not.toBeInTheDocument()
  await userEvent.selectOptions(screen.getByLabelText('Тип предложения'), 'invoice')
  expect(screen.getByLabelText('Номер счёта')).toHaveValue('123')
  await userEvent.selectOptions(screen.getByLabelText('Тип предложения'), 'company')
  await userEvent.click(screen.getByRole('button', { name: 'Создать предложение' }))
  await waitFor(() => expect(api.post).toHaveBeenCalled())
  expect(api.post.mock.calls[0][1]).toMatchObject({ offer_type: 'company', invoice: null })
})

test.each([
  ['дата', { ...item, date: '2026-11-21' }],
  ['тип', { ...item, offer_type: 'company' }],
  ['отсутствующий счёт', { ...item, invoice: null }],
  ['повреждённый счёт', { ...item, invoice: 'неверно' }],
  ['пустой счёт', { ...item, invoice: {} }],
])('не подтверждает ответ при несоответствии: %s', async (_reason, returned) => {
  api.post
    .mockResolvedValueOnce({ data: { item: returned, term_id: 12, invoice_id: 5, duplicate: false } })
    .mockResolvedValueOnce({ data: { item, term_id: 12, invoice_id: 5, duplicate: true } })
  const done = vi.fn()
  const view = mount(done)
  await fill()
  await userEvent.type(screen.getByLabelText('Сумма счёта'), '0,01')
  await userEvent.click(screen.getByRole('button', { name: 'Создать предложение' }))
  await screen.findByRole('alert')
  const payload = api.post.mock.calls[0][1]
  expect(payload.invoice.amount).toBe('0,01')
  expect(done).not.toHaveBeenCalled()
  expect(sessionStorage.getItem('trading-create-pending-v2:invoice-account:invoice-user')).not.toBeNull()
  view.unmount()
  mount(done)
  expect(screen.getByLabelText('Сумма счёта')).toHaveValue('0,01')
  expect(screen.getByLabelText('Сумма счёта')).toBeDisabled()
  await userEvent.click(screen.getByRole('button', { name: 'Повторить создание' }))
  await waitFor(() => expect(done).toHaveBeenCalled())
  expect(api.post.mock.calls[1][1]).toEqual(payload)
})

test.each([
  { term_id: 99, invoice_id: 5 },
  { term_id: 12, invoice_id: 99 },
  { term_id: 12, invoice_id: null },
])('несогласованные серверные идентификаторы сохраняют pending: %o', async (ids) => {
  api.post.mockResolvedValue({ data: { item, duplicate: false, ...ids } })
  const done = vi.fn()
  mount(done)
  await fill()
  await userEvent.click(screen.getByRole('button', { name: 'Создать предложение' }))
  await screen.findByRole('alert')
  expect(done).not.toHaveBeenCalled()
  expect(sessionStorage.getItem('trading-create-pending-v2:invoice-account:invoice-user')).not.toBeNull()
})

test.each([{ invoice_id: 5 }, { term_id: 12 }])('отсутствующий идентификатор сохраняет pending: %o', async (ids) => {
  api.post.mockResolvedValue({ data: { item, duplicate: false, ...ids } })
  const done = vi.fn()
  mount(done)
  await fill()
  await userEvent.click(screen.getByRole('button', { name: 'Создать предложение' }))
  await screen.findByRole('alert')
  expect(done).not.toHaveBeenCalled()
  expect(sessionStorage.getItem('trading-create-pending-v2:invoice-account:invoice-user')).not.toBeNull()
})
