import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, useNavigate } from 'react-router-dom'
import { DealsPage } from './DealsPage'
const api = vi.hoisted(() => ({ fetchDeals: vi.fn(), fetchDealChats: vi.fn() }))
vi.mock('../api/dealsApi', () => api)
const deal = {
  id: 1,
  status: 'paid',
  created_at: '2026-11-01T12:00:00Z',
  updated_at: '2026-11-02T12:00:00Z',
  payer: null,
  amount: '0',
  currency: 'EUR',
  offer: { company_name: 'Компания', source_chat: { id: 5, name: 'Источник' } },
  executor: { name: 'Исполнитель' },
  next_action: { text: 'Запросить платёжку', due_date: null, party: 'executor' },
}
beforeEach(() => {
  vi.clearAllMocks()
  api.fetchDeals.mockResolvedValue({
    items: [deal],
    total: 1,
    groups: { overdue: 0, today: 0, future: 0, undated: 1 },
    archived_unfinished: 0,
  })
  api.fetchDealChats.mockResolvedValue([{ id: 5, name: 'Источник', hidden: true, platform: null }])
})
test('preserves the offer filter across views and details, and includes undated paid deals', async () => {
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={['/deals?term_id=123&view=work']}>
        <DealsPage />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  expect(await screen.findByText('Дата не указана', { exact: false })).toBeInTheDocument()
  expect(screen.getByRole('link', { name: /Компания/ })).toHaveAttribute('href', '/deals/1?term_id=123&view=work')
  expect(screen.getByText(/Сумма: 0 EUR/)).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Архив' }))
  expect(api.fetchDeals).toHaveBeenLastCalledWith(
    expect.objectContaining({
      term_id: '123',
      view: 'archive',
      time_zone: expect.any(String),
      local_date: expect.stringMatching(/^\d{4}-\d{2}-\d{2}$/),
    }),
    expect.any(AbortSignal),
  )
})
test('applies catalog filters and resets pagination', async () => {
  const { container } = render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={['/deals?offset=50']}>
        <DealsPage />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  await screen.findByText(/Найдено/)
  await userEvent.click(screen.getByText('Фильтры'))
  await userEvent.type(screen.getByLabelText('Компания или ИНН'), '1234')
  await userEvent.selectOptions(screen.getByLabelText('Источник'), '5')
  expect(screen.getAllByRole('option', { name: 'Источник (скрыт)' })).toHaveLength(2)
  await userEvent.click(screen.getByRole('button', { name: 'Применить' }))
  expect(api.fetchDeals).toHaveBeenLastCalledWith(
    expect.objectContaining({ company: '1234', source_chat_id: '5', offset: 0 }),
    expect.any(AbortSignal),
  )
  expect(container).toHaveTextContent('Последняя страница больше недоступна')
})
test('reports a safe error and allows retrying list reads', async () => {
  api.fetchDeals.mockRejectedValueOnce({ status: 403, kind: 'forbidden' }).mockResolvedValueOnce({
    items: [],
    total: 0,
    groups: { overdue: 0, today: 0, future: 0, undated: 0 },
    archived_unfinished: 0,
  })
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <DealsPage />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  expect(await screen.findByText(/Доступ запрещён/)).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Повторить' }))
  expect(await screen.findByText('Сделок нет.')).toBeInTheDocument()
})
test('labels overdue, today and future actions in separate server-ordered groups', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  vi.setSystemTime(new Date(2026, 10, 22, 12))
  api.fetchDeals.mockResolvedValue({
    items: [
      { ...deal, id: 1, next_action: { text: 'Раньше', due_date: '2026-11-20', party: 'source' } },
      { ...deal, id: 2, next_action: { text: 'Сегодня', due_date: '2026-11-22', party: 'executor' } },
      { ...deal, id: 3, next_action: { text: 'Позже', due_date: '2026-11-23', party: null } },
      { ...deal, id: 4 },
    ],
    total: 4,
    groups: { overdue: 1, today: 1, future: 1, undated: 1 },
    archived_unfinished: 0,
  })
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <DealsPage />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  expect(await screen.findByText('Просрочено', { selector: 'h2' })).toBeInTheDocument()
  expect(screen.getByText('Сегодня', { selector: 'h2' })).toBeInTheDocument()
  expect(screen.getByText('Будущие даты', { selector: 'h2' })).toBeInTheDocument()
  expect(screen.getByText('Без даты', { selector: 'h2' })).toBeInTheDocument()
  expect(screen.getByText('Просрочено', { selector: 'span' })).toHaveClass('deal-overdue')
  vi.useRealTimers()
})
test('moves between pages without dropping applied filters', async () => {
  api.fetchDeals.mockResolvedValue({
    items: [deal],
    total: 120,
    groups: { overdue: 0, today: 0, future: 0, undated: 120 },
    archived_unfinished: 0,
  })
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={['/deals?company=Пример&offset=50']}>
        <DealsPage />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  await screen.findByText(/Найдено/)
  await userEvent.click(screen.getByRole('button', { name: 'Вперёд' }))
  expect(api.fetchDeals).toHaveBeenLastCalledWith(
    expect.objectContaining({ company: 'Пример', offset: 100 }),
    expect.any(AbortSignal),
  )
  await userEvent.click(screen.getByRole('button', { name: 'Назад' }))
  expect(api.fetchDeals).toHaveBeenLastCalledWith(
    expect.objectContaining({ company: 'Пример', offset: 50 }),
    expect.any(AbortSignal),
  )
})
test('shows filtered unfinished count in archive and retries chat catalog errors', async () => {
  api.fetchDeals.mockResolvedValue({
    items: [],
    total: 2,
    groups: { overdue: 0, today: 0, future: 0, undated: 0 },
    archived_unfinished: 2,
  })
  api.fetchDealChats.mockRejectedValueOnce({ kind: 'server' }).mockResolvedValueOnce([])
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={['/deals?view=archive']}>
        <DealsPage />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  expect(await screen.findByText(/Незавершённых: 2/)).toBeInTheDocument()
  await userEvent.click(screen.getByText('Фильтры'))
  expect(await screen.findByText(/Каталог чатов недоступен/)).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Повторить' }))
  await waitFor(() => expect(api.fetchDealChats).toHaveBeenCalledTimes(2))
})

test('restores filter values on back and forward after the chat catalog loads', async () => {
  let resolveChats!: (value: unknown) => void
  api.fetchDealChats.mockReturnValue(
    new Promise((resolve) => {
      resolveChats = resolve
    }),
  )
  function Navigation() {
    const navigate = useNavigate()
    return (
      <>
        <button onClick={() => navigate(-1)}>История назад</button>
        <button onClick={() => navigate(1)}>История вперёд</button>
      </>
    )
  }
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter
        initialEntries={['/deals?company=Первая&source_chat_id=5', '/deals?company=Вторая&source_chat_id=6']}
        initialIndex={1}
      >
        <Navigation />
        <DealsPage />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  await userEvent.click(screen.getByText('Фильтры'))
  expect(screen.getByLabelText('Компания или ИНН')).toHaveValue('Вторая')
  expect(screen.getByLabelText('Источник')).toHaveValue('6')
  resolveChats([
    { id: 5, name: 'Первый', hidden: false, platform: null },
    { id: 6, name: 'Второй', hidden: false, platform: null },
  ])
  await screen.findAllByRole('option', { name: 'Второй', hidden: true })
  expect(screen.getByLabelText('Источник')).toHaveValue('6')
  await userEvent.click(screen.getByRole('button', { name: 'История назад' }))
  await userEvent.click(screen.getByText('Фильтры'))
  expect(screen.getByLabelText('Компания или ИНН')).toHaveValue('Первая')
  expect(screen.getByLabelText('Источник')).toHaveValue('5')
  await userEvent.click(screen.getByRole('button', { name: 'История вперёд' }))
  await userEvent.click(screen.getByText('Фильтры'))
  expect(screen.getByLabelText('Компания или ИНН')).toHaveValue('Вторая')
  expect(screen.getByLabelText('Источник')).toHaveValue('6')
})
function mountAt(path: string) {
  return render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[path]}>
        <DealsPage />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}
test('shows the applied filters as chips and removes one or all of them', async () => {
  mountAt('/deals?term_id=4&status=paid&view=archive')
  const group = await screen.findByRole('group', { name: 'Применённые фильтры' })
  expect(group).toHaveTextContent('Вариант предложения №: 4')
  expect(group).toHaveTextContent('Статус: Оплачена')
  await userEvent.click(screen.getByRole('button', { name: 'Убрать фильтр: Вариант предложения №' }))
  expect(api.fetchDeals).toHaveBeenLastCalledWith(
    expect.objectContaining({ status: 'paid', view: 'archive' }),
    expect.any(AbortSignal),
  )
  expect(api.fetchDeals).toHaveBeenLastCalledWith(
    expect.not.objectContaining({ term_id: expect.anything() }),
    expect.any(AbortSignal),
  )
  await userEvent.click(screen.getByRole('button', { name: 'Сбросить все фильтры' }))
  expect(screen.queryByRole('group', { name: 'Применённые фильтры' })).not.toBeInTheDocument()
  expect(api.fetchDeals).toHaveBeenLastCalledWith(
    expect.not.objectContaining({ status: expect.anything() }),
    expect.any(AbortSignal),
  )
  expect(api.fetchDeals).toHaveBeenLastCalledWith(expect.objectContaining({ view: 'archive' }), expect.any(AbortSignal))
})
test('names the filters in the empty result and counts them in the panel title', async () => {
  api.fetchDeals.mockResolvedValue({
    items: [],
    total: 0,
    groups: { overdue: 0, today: 0, future: 0, undated: 0 },
    archived_unfinished: 0,
  })
  mountAt('/deals?term_id=4')
  expect(await screen.findByText('Сделок по выбранным фильтрам нет.')).toBeInTheDocument()
  expect(screen.getByText('1', { selector: '.deal-filter-count' })).toBeInTheDocument()
})
