import { render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { DealPage } from './DealPage'
const api = vi.hoisted(() => ({ fetchDeal: vi.fn() }))
vi.mock('../api/dealsApi', () => api)
vi.mock('./DealActions', () => ({ DealActions: () => <p>Действия сделки</p> }))
function mount(path = '/deals/1?view=archive&offset=50') {
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path="/deals/:dealId" element={<DealPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}
test('shows the stored snapshot and returns to the same list state', async () => {
  api.fetchDeal.mockResolvedValue({
    item: {
      id: 1,
      term_id: 3,
      status: 'paid',
      archived: false,
      created_at: '2026-11-22T10:00:00Z',
      updated_at: '2026-11-22T11:00:00Z',
      paid_at: '2026-11-22T11:00:00Z',
      closed_at: null,
      offer: {
        company_name: 'Снимок компании',
        source_chat: { id: 4, name: 'Источник', platform: null },
        message_id: 5,
        offer_date: '2026-11-22',
        inn: null,
        amount: '125.50',
        currency: 'EUR',
        warnings: ['unconfirmed_conditions'],
        details: { subject: 'Снимок назначения', conditions: null },
        raw_details: { conditions: '{"amount":9007199254740993}' },
        source_rate: { value: '3', unit: '%', provenance: 'Сообщение' },
        client_rate: { value: null, unit: null, provenance: null },
      },
      executor: { id: 6, name: 'Исполнитель', platform: null },
      payer: null,
      amount: '0',
      currency: 'RUB',
      source_percent: null,
      sale_percent: null,
      comment: null,
      next_action: { text: null, due_date: null, party: null },
    },
    history: [],
    documents: [],
  })
  mount()
  expect(await screen.findByText('Сделка № 1 · Снимок компании')).toBeInTheDocument()
  expect(screen.getByText(/Снимок назначения/)).toBeInTheDocument()
  expect(screen.getByText('Сумма предложения').nextElementSibling).toHaveTextContent('125.50 EUR')
  expect(screen.getByText('Плательщик', { selector: 'dt' }).nextElementSibling).toHaveTextContent('Не указано')
  expect(screen.getByText('Сумма', { selector: 'dt' }).nextElementSibling).toHaveTextContent('0 RUB')
  expect(screen.getByText(/9007199254740993/)).toHaveTextContent('Исходное JSON-значение: {"amount":9007199254740993}')
  expect(screen.getByText(/не подтверждены/)).toBeInTheDocument()
  expect(screen.getByText('Открыта', { selector: 'dt' }).nextElementSibling?.querySelector('time')).toHaveAttribute(
    'datetime',
    '2026-11-22T10:00:00Z',
  )
  expect(screen.getByText('Закрыта', { selector: 'dt' }).nextElementSibling).toHaveTextContent('Не указано')
  expect(screen.getByText(/Вариант № 3 · Сообщение № 5 · 22\.11\.2026/)).toBeInTheDocument()
  expect(screen.getByText('Не указано: ИНН, Ставка для клиента')).toBeInTheDocument()
  expect(screen.queryByText('ИНН', { selector: 'dt' })).not.toBeInTheDocument()
  expect(screen.getByRole('link', { name: 'К списку сделок' })).toHaveAttribute('href', '/deals?view=archive&offset=50')
  expect(screen.getByRole('link', { name: 'Посмотреть исходный вариант' })).toHaveAttribute(
    'href',
    '/deals/new?term_id=3&readonly=1',
  )
})
test('reports a missing deal without exposing an arbitrary server message', async () => {
  api.fetchDeal.mockRejectedValue({ kind: 'not_found', status: 404, message: 'secret' })
  mount('/deals/9')
  expect(await screen.findByText(/Сделка не найдена/)).toBeInTheDocument()
  expect(screen.queryByText('secret')).not.toBeInTheDocument()
})
test('exposes complete before and after history for reconciliation', async () => {
  const state = {
    executor: { id: 4, name: 'Исполнитель', platform: null },
    payer: 'Плательщик',
    amount: '0',
    currency: 'EUR',
    source_percent: null,
    sale_percent: '2',
    comment: 'Комментарий',
    next_action: { text: 'Действие', due_date: null, party: 'source' },
    status: 'paid',
    archived: true,
    paid_at: null,
    closed_at: null,
  }
  api.fetchDeal.mockResolvedValue({
    item: {
      id: 1,
      term_id: 3,
      status: 'paid',
      archived: false,
      offer: {
        company_name: 'Компания',
        source_chat: { id: 4, name: 'Источник', platform: null },
        message_id: 5,
        offer_date: '2026-11-22',
        inn: null,
        warnings: [],
        details: {},
        raw_details: {},
        source_rate: { value: null, unit: null, provenance: null },
        client_rate: { value: null, unit: null, provenance: null },
      },
      executor: state.executor,
      payer: null,
      amount: null,
      currency: null,
      source_percent: null,
      sale_percent: null,
      comment: null,
      next_action: { text: null, due_date: null, party: null },
    },
    history: [
      {
        id: 7,
        at: '2026-11-22T12:00:00Z',
        kind: 'corrected',
        actor: { id: 'u', name: null },
        before: null,
        after: state,
        reason: 'Ошибка',
        corrected_event_id: 6,
        document_ids: [9],
      },
      {
        id: 8,
        at: '2026-11-22T13:00:00Z',
        kind: 'edited',
        actor: { id: 'u', name: 'Оператор' },
        before: { ...state, next_action: { ...state.next_action, due_date: '2026-11-24' } },
        after: { ...state, status: 'in_progress' },
        reason: null,
        corrected_event_id: null,
        document_ids: [10],
      },
    ],
    documents: [{ id: 10, name: 'Платёжка.pdf' }],
  })
  mount('/deals/1')
  expect(await screen.findByText(/Исправлено событие № 6/)).toBeInTheDocument()
  expect(screen.getByText(/Документы: № 9/)).toBeInTheDocument()
  expect(screen.getByText(/Документы: Платёжка.pdf \(№ 10\)/)).toHaveTextContent(
    'Прежнее действие: Действие (2026-11-24)',
  )
  await (await import('@testing-library/user-event')).default.click(screen.getAllByText('Состояние до и после')[0])
  expect(screen.getByText('Нет предыдущего состояния.')).toBeInTheDocument()
  expect(screen.getAllByText('Плательщик', { selector: 'dd' })).toHaveLength(3)
  expect(screen.getAllByText('0 · EUR')).toHaveLength(3)
})
test('handles malformed identifiers and forbidden reads safely', async () => {
  mount('/deals/not-a-number')
  expect(screen.getByText('Сделка не найдена.')).toBeInTheDocument()
  expect(api.fetchDeal).not.toHaveBeenCalledWith(NaN, expect.anything())
})
test.each([
  ['source', 'Источник'],
  ['executor', 'Исполнитель'],
])('highlights the %s action party and permits copying chat names', async (party, label) => {
  api.fetchDeal.mockResolvedValue({
    item: {
      id: 1,
      term_id: 3,
      status: 'created',
      archived: false,
      offer: {
        company_name: 'Компания',
        source_chat: { id: 4, name: 'Источник', platform: 'telegram' },
        message_id: 5,
        offer_date: '2026-11-22',
        inn: null,
        warnings: [],
        details: {},
        raw_details: {},
        source_rate: { value: null, unit: null, provenance: null },
        client_rate: { value: null, unit: null, provenance: null },
      },
      executor: { id: 6, name: 'Исполнитель', platform: null },
      payer: null,
      amount: null,
      currency: null,
      source_percent: null,
      sale_percent: null,
      comment: null,
      next_action: { text: 'Запросить документы', due_date: null, party },
    },
    history: [],
    documents: [],
  })
  const user = (await import('@testing-library/user-event')).default.setup()
  mount('/deals/1')
  expect((await screen.findByText(label, { selector: '.deal-label' })).closest('.deal-party')).toHaveClass(
    'deal-action-party',
  )
  await user.click(await screen.findByRole('button', { name: 'Копировать название источника' }))
  expect(await screen.findByText('Название источника скопировано.')).toBeInTheDocument()
  await user.click(screen.getByRole('button', { name: 'Копировать название исполнителя' }))
  expect(await screen.findByText('Название исполнителя скопировано.')).toBeInTheDocument()
  expect(screen.queryByRole('link', { name: /telegram/ })).not.toBeInTheDocument()
  const denied = vi.spyOn(navigator.clipboard, 'writeText').mockRejectedValue(new Error('permission denied'))
  await user.click(screen.getByRole('button', { name: 'Копировать название исполнителя' }))
  expect(await screen.findByText('Не удалось скопировать название.')).toBeInTheDocument()
  denied.mockRestore()
})

test.each([
  [401, 'Сессия завершена.'],
  [403, 'Доступ запрещён.'],
  [503, 'Не удалось загрузить сделку.'],
])('exposes a safe error for a failed read (%s) and permits retry', async (status, message) => {
  api.fetchDeal.mockRejectedValue({ status, message: 'unsafe diagnostics' })
  mount('/deals/21')
  expect(await screen.findByRole('alert')).toHaveTextContent(message)
  expect(screen.queryByText('unsafe diagnostics')).not.toBeInTheDocument()
  const user = (await import('@testing-library/user-event')).default.setup()
  const count = api.fetchDeal.mock.calls.length
  await user.click(screen.getByRole('button', { name: 'Повторить' }))
  expect(api.fetchDeal.mock.calls).toHaveLength(count + 1)
})
