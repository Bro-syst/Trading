import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { CreateDealPage } from './CreateDealPage'
const api = vi.hoisted(() => ({
  fetchDealSource: vi.fn(),
  fetchDealChats: vi.fn(),
  fetchDealMessage: vi.fn(),
  createDeal: vi.fn(),
  fetchDeal: vi.fn(),
}))
vi.mock('../api/dealsApi', () => api)
vi.mock('@/core/auth/useAuth', () => ({ useAuth: () => ({ user: { clientAccountId: 'a', userId: 'u' } }) }))
const snapshot = {
  source_rate: { value: null, unit: null, provenance: null },
  client_rate: { value: null, unit: null, provenance: null },
  company_name: 'Компания',
  source_chat: { name: 'Источник', id: 7 },
  offer_date: '2026-11-22',
  inn: null,
  amount: null,
  currency: null,
  details: { subject: null, delivery: null, conditions: null, restrictions: null, vat: null },
  raw_details: { subject: null, delivery: null, conditions: null, restrictions: null, vat: null },
  warnings: ['unconfirmed_conditions'],
}
beforeEach(() => {
  sessionStorage.clear()
  vi.clearAllMocks()
  api.fetchDealSource.mockResolvedValue({
    term_id: 3,
    message_id: 5,
    version: 'v1',
    active: true,
    snapshot,
    suggested_source_percent: '1.25',
    suggested_sale_percent: null,
  })
  api.fetchDealChats.mockResolvedValue([
    { id: 4, name: 'Исполнитель', hidden: false, platform: null },
    { id: 8, name: 'Скрыт', hidden: true, platform: null },
  ])
  api.fetchDealMessage.mockResolvedValue({ text: 'Исходное сообщение' })
})
function mount() {
  return render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={['/deals/new?term_id=3']}>
        <CreateDealPage />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}
test('uses only server-suggested percentages and persists the same creation intent after a lost response', async () => {
  api.createDeal.mockRejectedValue({ kind: 'network' })
  mount()
  expect(await screen.findByText(/Условия неполны/)).toBeInTheDocument()
  expect(screen.getByLabelText('Процент источника')).toHaveValue('1.25')
  expect(screen.getByLabelText('Процент продажи')).toHaveValue('')
  expect(screen.queryByRole('option', { name: /Скрыт/ })).not.toBeInTheDocument()
  await userEvent.selectOptions(screen.getByLabelText('Исполнитель'), '4')
  await userEvent.click(screen.getByRole('button', { name: 'Создать сделку' }))
  await screen.findByText(/Результат неизвестен/)
  const body = api.createDeal.mock.calls[0][0]
  expect(body.fields).toMatchObject({ executor_chat_id: 4, source_percent: '1.25', sale_percent: null, amount: null })
  expect(body.operation_id).toMatch(/^[0-9a-f-]{36}$/)
  await userEvent.click(screen.getByRole('button', { name: 'Повторить то же намерение' }))
  await waitFor(() => expect(api.createDeal).toHaveBeenCalledTimes(2))
  expect(api.createDeal.mock.calls[1][0]).toEqual(body)
})
test('freezes the source version until the user reviews a background update', async () => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  api.fetchDealSource.mockResolvedValueOnce({
    term_id: 3,
    message_id: 5,
    version: 'v1',
    active: true,
    snapshot: {
      ...snapshot,
      amount: '100',
      currency: 'RUB',
      raw_details: { ...snapshot.raw_details, subject: '{"amount":9007199254740993}' },
    },
    suggested_source_percent: '1.25',
    suggested_sale_percent: null,
  })
  api.createDeal.mockRejectedValue({ kind: 'network' })
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/deals/new?term_id=3']}>
        <CreateDealPage />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  await screen.findByText(/Условия неполны/)
  await userEvent.selectOptions(screen.getByLabelText('Исполнитель'), '4')
  await userEvent.type(screen.getByLabelText('Плательщик'), 'Черновик')
  client.setQueryData(['deal-source', 3], {
    term_id: 3,
    message_id: 5,
    version: 'v2',
    active: true,
    snapshot: {
      ...snapshot,
      amount: '200',
      currency: 'USD',
      details: { ...snapshot.details, subject: 'Новое условие' },
    },
    suggested_source_percent: '2',
    suggested_sale_percent: '3',
  })
  expect(await screen.findByText(/сохранение приостановлено/)).toBeInTheDocument()
  expect(screen.getByText(/9007199254740993/)).toBeInTheDocument()
  expect(screen.getByText(/Прежняя сумма: 100 RUB/)).toBeInTheDocument()
  expect(screen.getByText(/Актуальная сумма: 200 USD/)).toBeInTheDocument()
  expect(screen.getByText(/Актуальный предлагаемый процент источника: 2 · продажи: 3/)).toBeInTheDocument()
  expect(screen.getByLabelText('Сумма')).toHaveValue('100')
  expect(screen.getByLabelText('Процент источника')).toHaveValue('1.25')
  expect(screen.getByLabelText('Плательщик')).toHaveValue('Черновик')
  expect(screen.getByRole('button', { name: 'Создать сделку' })).toBeDisabled()
  await userEvent.click(screen.getByRole('button', { name: 'Я сверил условия, использовать новую версию' }))
  await userEvent.click(screen.getByRole('button', { name: 'Создать сделку' }))
  await waitFor(() =>
    expect(api.createDeal).toHaveBeenCalledWith(
      expect.objectContaining({ source_version: 'v2', fields: expect.objectContaining({ payer: 'Черновик' }) }),
    ),
  )
})
test('requires confirmation for an inactive offer and keeps the selected executor visible', async () => {
  api.fetchDealSource.mockResolvedValue({
    term_id: 3,
    message_id: 5,
    version: 'v1',
    active: false,
    snapshot,
    suggested_source_percent: null,
    suggested_sale_percent: null,
  })
  api.createDeal.mockRejectedValue({ kind: 'conflict', status: 409, code: 'deal_executor_hidden' })
  mount()
  expect(await screen.findByLabelText(/Подтверждаю использование/)).toBeRequired()
  await userEvent.selectOptions(screen.getByLabelText('Исполнитель'), '4')
  await userEvent.click(screen.getByLabelText(/Подтверждаю использование/))
  await userEvent.click(screen.getByRole('button', { name: 'Создать сделку' }))
  await screen.findByText(/Запрос отклонён/)
  expect(screen.getByLabelText('Исполнитель')).toHaveValue('4')
  expect(api.fetchDealChats).toHaveBeenCalledTimes(2)
  expect(api.createDeal.mock.calls[0][0]).toMatchObject({ accept_inactive: true })
})
test('views source without depending on the chat catalog', async () => {
  api.fetchDealChats.mockRejectedValue({ kind: 'server' })
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={['/deals/new?term_id=3&readonly=1']}>
        <CreateDealPage />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  expect(await screen.findByRole('heading', { name: 'Исходный вариант' })).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Создать сделку' })).not.toBeInTheDocument()
  expect(api.fetchDealChats).not.toHaveBeenCalled()
})
test('rereads the current deal after an idempotent duplicate response', async () => {
  api.createDeal.mockResolvedValue({ item: { id: 42 }, duplicate: true })
  api.fetchDeal.mockResolvedValue({ item: { id: 42, version: 'v3' }, history: [], documents: [] })
  mount()
  await screen.findByText(/Условия неполны/)
  await userEvent.selectOptions(screen.getByLabelText('Исполнитель'), '4')
  await userEvent.click(screen.getByRole('button', { name: 'Создать сделку' }))
  await waitFor(() => expect(api.fetchDeal).toHaveBeenCalledWith(42, expect.any(AbortSignal)))
  expect(sessionStorage.length).toBe(0)
})
test('retains pending creation after session expiry and does not silently retry', async () => {
  api.createDeal.mockRejectedValue({ kind: 'unauthorized', status: 401 })
  mount()
  await screen.findByText(/Условия неполны/)
  await userEvent.selectOptions(screen.getByLabelText('Исполнитель'), '4')
  await userEvent.click(screen.getByRole('button', { name: 'Создать сделку' }))
  expect(await screen.findByText(/Результат неизвестен/)).toBeInTheDocument()
  expect(sessionStorage.getItem('deals-create-pending-v1:a:u:3')).toBeTruthy()
  expect(api.createDeal).toHaveBeenCalledTimes(1)
})
test('refreshes a stale source, preserving entered fields until the user compares the versions', async () => {
  api.createDeal.mockRejectedValue({ kind: 'conflict', status: 409, code: 'deal_stale' })
  api.fetchDealSource
    .mockResolvedValueOnce({
      term_id: 3,
      message_id: 5,
      version: 'v1',
      active: true,
      snapshot,
      suggested_source_percent: '1',
      suggested_sale_percent: null,
    })
    .mockResolvedValueOnce({
      term_id: 3,
      message_id: 5,
      version: 'v2',
      active: true,
      snapshot: { ...snapshot, details: { ...snapshot.details, subject: 'Изменено' } },
      suggested_source_percent: '2',
      suggested_sale_percent: null,
    })
  mount()
  await screen.findByText(/Условия неполны/)
  await userEvent.selectOptions(screen.getByLabelText('Исполнитель'), '4')
  await userEvent.type(screen.getByLabelText('Плательщик'), 'Черновик')
  await userEvent.click(screen.getByRole('button', { name: 'Создать сделку' }))
  expect(await screen.findByText(/сохранение приостановлено/)).toBeInTheDocument()
  expect(screen.getByLabelText('Плательщик')).toHaveValue('Черновик')
  expect(screen.getByText(/Изменено/)).toBeInTheDocument()
})
test('retains the rest of the source when its original message cannot be read', async () => {
  api.fetchDealMessage.mockRejectedValue({ kind: 'network' })
  mount()
  await screen.findByText(/Условия неполны/)
  await userEvent.click(screen.getByText('Исходное сообщение'))
  expect(await screen.findByText(/Сообщение недоступно/)).toBeInTheDocument()
  expect(screen.getByText(/Компания · Вариант 3/)).toBeInTheDocument()
})
test('does not retry a conflicting operation key and retains the intent for manual reconciliation', async () => {
  api.createDeal.mockRejectedValue({ kind: 'conflict', status: 409, code: 'deal_operation_conflict' })
  mount()
  await screen.findByText(/Условия неполны/)
  await userEvent.selectOptions(screen.getByLabelText('Исполнитель'), '4')
  await userEvent.click(screen.getByRole('button', { name: 'Создать сделку' }))
  expect(await screen.findByText(/Ключ операции уже использован/)).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Повторить то же намерение' })).toBeDisabled()
  expect(sessionStorage.getItem('deals-create-pending-v1:a:u:3')).toBeTruthy()
})
test('retries source and catalog failures without losing the route', async () => {
  api.fetchDealSource.mockRejectedValueOnce({ kind: 'network' }).mockResolvedValueOnce({
    term_id: 3,
    message_id: 5,
    version: 'v1',
    active: true,
    snapshot,
    suggested_source_percent: null,
    suggested_sale_percent: null,
  })
  mount()
  await userEvent.click(await screen.findByRole('button', { name: 'Повторить' }))
  expect(await screen.findByRole('heading', { name: 'Создать сделку' })).toBeInTheDocument()
})
test('allows a manually reconciled pending creation to be cleared explicitly', async () => {
  sessionStorage.setItem('deals-create-pending-v1:a:u:3', '{"operation_id":"pending"}')
  mount()
  expect(await screen.findByText(/Есть незавершённое намерение/)).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Подтвердить ручную сверку' }))
  expect(sessionStorage.getItem('deals-create-pending-v1:a:u:3')).toBeNull()
  expect(screen.getByRole('button', { name: 'Создать сделку' })).toBeEnabled()
})
test('retries reading the source message separately', async () => {
  api.fetchDealMessage.mockRejectedValueOnce({ kind: 'network' }).mockResolvedValueOnce({ text: 'Повторный текст' })
  mount()
  await screen.findByText(/Условия неполны/)
  await userEvent.click(screen.getByText('Исходное сообщение'))
  await userEvent.click(await screen.findByRole('button', { name: 'Повторить' }))
  expect(await screen.findByText('Повторный текст')).toBeInTheDocument()
})
test('does not submit if it cannot persist the creation intent', async () => {
  mount()
  await screen.findByText(/Условия неполны/)
  await userEvent.selectOptions(screen.getByLabelText('Исполнитель'), '4')
  const spy = vi.spyOn(Storage.prototype, 'setItem').mockImplementationOnce(() => {
    throw new Error('unavailable')
  })
  await userEvent.click(screen.getByRole('button', { name: 'Создать сделку' }))
  expect(screen.getByText(/Запись не отправлена/)).toBeInTheDocument()
  expect(api.createDeal).not.toHaveBeenCalled()
  spy.mockRestore()
})
test('does not claim an unavailable pending operation can be safely retried', async () => {
  sessionStorage.setItem('deals-create-pending-v1:a:u:3', '{}')
  mount()
  await screen.findByText(/Есть незавершённое намерение/)
  sessionStorage.removeItem('deals-create-pending-v1:a:u:3')
  await userEvent.click(screen.getByRole('button', { name: 'Повторить то же намерение' }))
  expect(screen.getByText(/Хранилище недоступно/)).toBeInTheDocument()
  expect(api.createDeal).not.toHaveBeenCalled()
})

test('shows structured source JSON without losing numeric precision', async () => {
  api.fetchDealSource.mockResolvedValueOnce({
    term_id: 3,
    message_id: 5,
    version: 'v1',
    active: true,
    snapshot: { ...snapshot, raw_details: { ...snapshot.raw_details, subject: '{"amount":9007199254740993}' } },
    suggested_source_percent: null,
    suggested_sale_percent: null,
  })
  mount()
  expect(await screen.findByText(/9007199254740993/)).toHaveTextContent(
    'Исходное JSON-значение: {"amount":9007199254740993}',
  )
})

test.each([
  [401, 'Сессия завершена.'],
  [403, 'Доступ запрещён.'],
  [404, 'Предложение или чаты не найдены.'],
])('distinguishes source error %i', async (status, message) => {
  api.fetchDealSource.mockRejectedValue({ status })
  mount()
  expect(await screen.findByText(message, { exact: false })).toBeInTheDocument()
})

test('requires confirmation for an active but replaced offer', async () => {
  api.fetchDealSource.mockResolvedValueOnce({
    term_id: 3,
    message_id: 5,
    version: 'v1',
    active: true,
    replaced_by: 4,
    snapshot,
    suggested_source_percent: null,
    suggested_sale_percent: null,
  })
  mount()
  expect(await screen.findByLabelText(/Подтверждаю использование/)).toBeRequired()
})
test('blocks stale creation when refresh fails until a successful refresh and explicit review', async () => {
  api.createDeal.mockRejectedValue({ kind: 'conflict', status: 409, code: 'deal_stale' })
  api.fetchDealSource.mockRejectedValueOnce({ kind: 'network' })
  // First query uses the fixture; the rejection is for the subsequent stale refresh.
  api.fetchDealSource
    .mockReset()
    .mockResolvedValueOnce({
      term_id: 3,
      message_id: 5,
      version: 'v1',
      active: true,
      snapshot,
      suggested_source_percent: null,
      suggested_sale_percent: null,
    })
    .mockRejectedValueOnce({ kind: 'network' })
    .mockResolvedValueOnce({
      term_id: 3,
      message_id: 5,
      version: 'v2',
      active: true,
      snapshot,
      suggested_source_percent: null,
      suggested_sale_percent: null,
    })
  mount()
  await screen.findByText(/Условия неполны/)
  await userEvent.selectOptions(screen.getByLabelText('Исполнитель'), '4')
  await userEvent.type(screen.getByLabelText('Плательщик'), 'Черновик')
  await userEvent.click(screen.getByRole('button', { name: 'Создать сделку' }))
  expect(await screen.findByText(/Не удалось подтвердить актуальность/)).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Я сверил условия, использовать новую версию' })).toBeDisabled()
  expect(screen.getByRole('button', { name: 'Создать сделку' })).toBeDisabled()
  await userEvent.click(screen.getByRole('button', { name: 'Повторить загрузку' }))
  await waitFor(() =>
    expect(screen.getByRole('button', { name: 'Я сверил условия, использовать новую версию' })).toBeEnabled(),
  )
  expect(screen.getByRole('button', { name: 'Создать сделку' })).toBeDisabled()
  await userEvent.click(screen.getByRole('button', { name: 'Я сверил условия, использовать новую версию' }))
  expect(screen.getByLabelText('Плательщик')).toHaveValue('Черновик')
  expect(screen.getByRole('button', { name: 'Создать сделку' })).toBeEnabled()
})

test.each([
  { checked: false, changed: false, expected: false },
  { checked: true, changed: false, expected: true },
  { checked: true, changed: true, expected: false },
])(
  'copies source amount into snapshot only on explicit unchanged acceptance: $checked $changed',
  async ({ checked, changed, expected }) => {
    api.fetchDealSource.mockResolvedValueOnce({
      term_id: 3,
      message_id: 5,
      version: 'v1',
      active: true,
      snapshot: { ...snapshot, amount: '100', currency: 'RUB' },
      suggested_source_percent: null,
      suggested_sale_percent: null,
    })
    api.createDeal.mockRejectedValue({ kind: 'network' })
    mount()
    await screen.findByText(/Условия неполны/)
    await userEvent.selectOptions(screen.getByLabelText('Исполнитель'), '4')
    if (checked) await userEvent.click(screen.getByLabelText(/Перенести сумму и валюту/))
    if (changed) {
      await userEvent.clear(screen.getByLabelText('Сумма'))
      await userEvent.type(screen.getByLabelText('Сумма'), '200')
    }
    await userEvent.click(screen.getByRole('button', { name: 'Создать сделку' }))
    await waitFor(() => expect(api.createDeal).toHaveBeenCalled())
    expect(api.createDeal.mock.calls[0][0].snapshot_amount_from_source).toBe(expected)
  },
)
