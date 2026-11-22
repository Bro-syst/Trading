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
test('the created offer is marked in the list, where it keeps its checkbox, facts and editing', async () => {
  const today = new Date().toLocaleDateString('sv')
  const created = {
    ...card,
    date: today,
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
              : { results: [created], coverage_warning: '' },
    }),
  )
  sessionStorage.setItem(createStorageKeys('extra-account', 'extra-user').result, JSON.stringify(created))
  mount()
  const notice = (await screen.findByText(/Предложение создано: Тестовая компания/)).closest<HTMLElement>(
    '[role="status"]',
  )!
  expect(within(notice).getByRole('button', { name: 'Закрыть результат' })).toBeInTheDocument()
  // The notice is only a banner: the card itself is the one in the list.
  expect(within(notice).queryByRole('checkbox')).not.toBeInTheDocument()
  const listed = (await screen.findByRole('checkbox', { name: /Выбрать предложение Тестовая компания/ })).closest('li')!
  expect(listed).toHaveClass('offer-card-new')
  const facts = within(listed)
  expect(facts.getByText(/Назначение:/)).toHaveTextContent('3241234')
  expect(facts.getByText(/Цена:/)).toHaveTextContent('2 %')
  expect(facts.getByText(/Выдача:/)).toHaveTextContent('Через день')
  expect(facts.getByText(new RegExp(today.split('-').reverse().join('\\.')))).toBeInTheDocument()
  expect(facts.getByText('Редактирование и файлы')).toBeInTheDocument()
  // «ИНН указан» is not repeated next to the number.
  expect(facts.getByText(/ИНН 1234567890/)).not.toHaveTextContent('ИНН указан')
})
function listOf(created: { date: string }) {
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
              : { results: url.includes(`date=${created.date}`) ? [created] : [], coverage_warning: '' },
    }),
  )
}
const resultKey = () => createStorageKeys('extra-account', 'extra-user').result
test('the confirmation of a created offer is a notice that goes away by itself', async () => {
  const today = new Date().toLocaleDateString('sv')
  const created = { ...card, date: today }
  listOf(created)
  sessionStorage.setItem(resultKey(), JSON.stringify(created))
  mount()
  expect(await screen.findByText(/Предложение создано: Тестовая компания/)).toBeInTheDocument()
  await waitFor(() => expect(screen.queryByText(/Предложение создано/)).not.toBeInTheDocument(), { timeout: 9500 })
  expect(sessionStorage.getItem(resultKey())).toBeNull()
}, 15_000)
test('the notice names what still needs checking and can be closed', async () => {
  const created = { ...card, date: new Date().toLocaleDateString('sv'), unknown: ['category'] }
  listOf(created)
  sessionStorage.setItem(resultKey(), JSON.stringify(created))
  mount()
  const notice = (await screen.findByText(/Предложение создано: Тестовая компания/)).closest<HTMLElement>(
    '[role="status"]',
  )!
  expect(within(notice).getByText(/Требует проверки: /)).toBeInTheDocument()
  await userEvent.click(within(notice).getByRole('button', { name: 'Закрыть результат' }))
  expect(screen.queryByText(/Предложение создано/)).not.toBeInTheDocument()
  expect(sessionStorage.getItem(resultKey())).toBeNull()
})
test('the notice of an offer of another day shows that day with its button', async () => {
  const created = { ...card, date: '2026-11-21' }
  listOf(created)
  sessionStorage.setItem(resultKey(), JSON.stringify(created))
  mount()
  await userEvent.click(await screen.findByRole('button', { name: 'Показать за 21.11.2026' }))
  expect(await screen.findByRole('checkbox', { name: /Выбрать предложение Тестовая компания/ })).toBeInTheDocument()
  expect((screen.getByLabelText('Дата') as HTMLInputElement).value).toBe('2026-11-21')
  expect(screen.getByRole('button', { name: 'Показать' })).toBeInTheDocument()
})
test('a created offer with files to check keeps its block, not a vanishing notice', async () => {
  const created = { ...card, date: '2026-11-21' }
  listOf(created)
  const keys = createStorageKeys('extra-account', 'extra-user')
  sessionStorage.setItem(keys.result, JSON.stringify(created))
  sessionStorage.setItem(
    keys.attachmentResultPrefix + created.term_id,
    JSON.stringify({ files: [{ name: 'a.pdf', size: 5 }], termId: created.term_id, operationId: 'op' }),
  )
  mount()
  expect(await screen.findByRole('heading', { name: /Предложение создано/ })).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Закрыть результат' })).toBeDisabled()
})
