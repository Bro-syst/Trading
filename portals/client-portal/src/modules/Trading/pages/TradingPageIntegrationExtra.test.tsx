import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClientProvider } from '@tanstack/react-query'
import { createPortalQueryClient } from '@/core/query/createPortalQueryClient'
import { createStorageKeys } from '../model/storageKeys'
import { TradingPage } from './TradingPage'

const api = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }))
vi.mock('@/core/api/apiClient', () => ({ apiClient: api }))
vi.mock('@/core/auth/useAuth', () => ({
  useAuth: () => ({ user: { clientAccountId: 'extra-account', userId: 'extra-user' } }),
}))
const card = {
  term_id: 1,
  company: 'Тестовая компания',
  inn: null,
  source_chat: 'Тестовый чат',
  date: '2026-11-20',
  offer_type: 'company',
  terms: {},
  client_fields: { subject: 'Старое назначение' },
  unknown: [],
  match: 'full',
  version: 'v1',
  public_text: { revision: null },
  client_comment: { revision: null, text: '' },
  operator_review: { revision: null, accepted: false, stale: false },
  documents: [],
  company_documents: [],
}
function mount() {
  return render(
    <QueryClientProvider client={createPortalQueryClient()}>
      <TradingPage />
    </QueryClientProvider>,
  )
}
beforeEach(() => {
  sessionStorage.clear()
  api.get.mockReset()
  api.post.mockReset()
  api.get.mockImplementation((url: string) =>
    Promise.resolve({
      data: url.includes('/sources')
        ? { sources: [] }
        : url.includes('/product-groups')
          ? { groups: [] }
          : url.includes('/vat-options')
            ? { values: ['не указан'] }
            : url.includes('/chats')
              ? { chats: [], past_dates: [] }
              : { results: [card], coverage_warning: 'История неполная' },
    }),
  )
})
test('opens and closes chats while retaining offer search filters', async () => {
  mount()
  await screen.findByText('Тестовая компания', { selector: 'strong' })
  await userEvent.type(screen.getAllByLabelText('Назначение')[0], 'Материалы')
  await userEvent.selectOptions(screen.getAllByLabelText('Светофор')[0], 'yellow')
  await userEvent.click(screen.getByRole('button', { name: 'Найти' }))
  await waitFor(() =>
    expect(
      api.get.mock.calls.some(
        ([url]: unknown[]) =>
          typeof url === 'string' &&
          url.includes('/search?') &&
          url.includes('category=') &&
          url.includes('color=yellow'),
      ),
    ).toBe(true),
  )
  await userEvent.click(screen.getByRole('button', { name: 'Чаты-получатели' }))
  expect(await screen.findByText('Активных чатов нет.')).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Предложения по источникам' }))
  expect(screen.getByText('Активных чатов нет.')).not.toBeVisible()
  expect(screen.getAllByLabelText('Назначение')[0]).toHaveValue('Материалы')
  expect(screen.getAllByLabelText('Светофор')[0]).toHaveValue('yellow')
})
test('the empty chat list offers to add the first chat', async () => {
  mount()
  await screen.findByText('Тестовая компания', { selector: 'strong' })
  await userEvent.click(screen.getByRole('button', { name: 'Чаты-получатели' }))
  await userEvent.click(await screen.findByRole('button', { name: /Добавить первый чат/ }))
  expect(await screen.findByRole('dialog', { name: 'Управление чатами' })).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: /Добавить первый чат/ })).not.toBeInTheDocument()
})
test('saving card fields shows a dismissible notice and refreshes the offer list', async () => {
  const updated = { ...card, version: 'v2', client_fields: { subject: 'Новое назначение' } }
  api.post.mockResolvedValue({ data: { item: updated } })
  mount()
  await screen.findByText('Тестовая компания', { selector: 'strong' })
  const initialSearches = api.get.mock.calls.filter(
    ([url]: unknown[]) => typeof url === 'string' && url.includes('/search?'),
  ).length
  await userEvent.click(screen.getByText('Тестовая компания', { selector: 'strong' }).closest('summary')!)
  const inputs = screen.getAllByLabelText('Назначение')
  const cardInput = inputs[inputs.length - 1]
  await userEvent.clear(cardInput)
  await userEvent.type(cardInput, 'Новое назначение')
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить поля' }))
  expect(await screen.findByText(/Поля сохранены: Тестовая компания/)).toBeInTheDocument()
  expect(screen.queryByRole('heading', { name: 'Поля сохранены: Тестовая компания' })).not.toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Закрыть уведомление' }))
  expect(screen.queryByText(/Поля сохранены: Тестовая компания/)).not.toBeInTheDocument()
  await waitFor(() =>
    expect(
      api.get.mock.calls.filter(([url]: unknown[]) => typeof url === 'string' && url.includes('/search?')).length,
    ).toBeGreaterThan(initialSearches),
  )
})
test('withdrawal reconciliation returns to the page and reloads the list', async () => {
  const withdrawn = {
    term_id: 1,
    company: card.company,
    inn: null,
    source_chat: card.source_chat,
    date: card.date,
    version: 'withdrawn-v1',
    reopenable: true,
  }
  api.get.mockImplementation((url: string) =>
    Promise.resolve({
      data: url.includes('/sources')
        ? { sources: [] }
        : url.includes('/product-groups')
          ? { groups: [] }
          : url.includes('/vat-options')
            ? { values: ['не указан'] }
            : url.endsWith('/withdrawn')
              ? { items: [withdrawn] }
              : url.endsWith('/search')
                ? { results: [] }
                : { results: [card], coverage_warning: 'История неполная' },
    }),
  )
  api.post.mockResolvedValue({ data: { term_id: 1, active: false } })
  mount()
  await screen.findByText('Тестовая компания', { selector: 'strong' })
  await userEvent.click(screen.getByText('Тестовая компания', { selector: 'strong' }).closest('summary')!)
  await userEvent.click(screen.getByRole('button', { name: 'Снять предложение' }))
  await userEvent.type(screen.getByLabelText('Причина'), 'Синтетическая причина')
  await userEvent.click(screen.getByRole('button', { name: 'Подтвердить снятие' }))
  expect(await screen.findByText(/Ответ получен: снятие/)).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Сверить активные и снятые' }))
  expect(await screen.findByText(/Сейчас снято: Тестовая компания/)).toBeInTheDocument()
  const searches = api.get.mock.calls.filter(
    ([url]: unknown[]) => typeof url === 'string' && url.includes('/search?'),
  ).length
  await userEvent.click(screen.getByRole('button', { name: 'Сверил состояние и продолжить' }))
  expect(screen.queryByText(/Ответ получен: снятие/)).not.toBeInTheDocument()
  await waitFor(() =>
    expect(
      api.get.mock.calls.filter(([url]: unknown[]) => typeof url === 'string' && url.includes('/search?')).length,
    ).toBeGreaterThan(searches),
  )
})
test('an empty source list explains that sources come from offers of the chosen date', async () => {
  api.get.mockImplementation((url: string) =>
    Promise.resolve({
      data: url.includes('/sources')
        ? { sources: [] }
        : url.includes('/search')
          ? { results: [], coverage_warning: '' }
          : url.includes('/product-groups') || url.includes('/vat')
            ? { groups: [], options: [] }
            : { chats: [], past_dates: [] },
    }),
  )
  mount()
  expect(await screen.findByText(/Источник появляется, когда в чате есть предложение/)).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'К чатам →' })).not.toBeInTheDocument()
})
test('changing the date searches that date at once, without pressing «Найти»', async () => {
  mount()
  await screen.findByText('Тестовая компания', { selector: 'strong' })
  fireEvent.change(screen.getByLabelText('Дата'), { target: { value: '2026-11-21' } })
  await waitFor(() =>
    expect(
      api.get.mock.calls.some(
        ([url]: unknown[]) => typeof url === 'string' && url.includes('/search?') && url.includes('date=2026-11-21'),
      ),
    ).toBe(true),
  )
  expect(await screen.findByText(/Показаны предложения за 21\.11\.2026/)).toBeInTheDocument()
})
test('the notice of a created offer shows the facts of the card, not only a title', async () => {
  const created = {
    ...card,
    inn: '1234567890',
    inn_status: 'unverified',
    source_platform: 'telegram',
    terms: { traffic_light: 'green', delivery: 'Через день' },
    client_fields: { subject: '3241234', final_rate: '2' },
    vat_condition: { value: 'Безотчёт', status: 'ok' },
    company_vat: { value: 'НДС 22%', conflict: false },
    public_text: {
      revision: null,
      preview: 'НДС: компании: 22%; предложения: Безотчёт',
      text: '',
      stale: false,
      warnings: [],
    },
  }
  sessionStorage.setItem(createStorageKeys('extra-account', 'extra-user').result, JSON.stringify(created))
  mount()
  const notice = (await screen.findByRole('heading', { name: /Предложение создано: Тестовая компания/ })).closest(
    'section',
  )!
  const facts = within(notice)
  expect(facts.getByText(/Назначение:/)).toHaveTextContent('3241234')
  expect(facts.getByText(/Цена:/)).toHaveTextContent('2 %')
  expect(facts.getByText(/НДС предложения:/)).toHaveTextContent('Безотчёт')
  expect(facts.getByText(/Выдача:/)).toHaveTextContent('Через день')
  expect(facts.getByText(/Светофор:/)).toHaveTextContent('зелёный')
  expect(facts.getByText(/20\.11\.2026/)).toBeInTheDocument()
  expect(facts.getByText(/Заготовка — проверьте:/)).toBeInTheDocument()
  // The close button sits in the header of the notice.
  expect(within(notice.querySelector('header')!).getByRole('button', { name: 'Закрыть результат' })).toBeInTheDocument()
})
