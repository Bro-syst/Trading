import { act, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createPortalQueryClient } from '@/core/query/createPortalQueryClient'
import { TradingPage } from './TradingPage'

vi.mock('@/core/auth/useAuth', () => ({
  useAuth: () => ({ user: { userId: 'user-a', clientAccountId: 'account-a' } }),
}))
const { get, post } = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }))
vi.mock('@/core/api/apiClient', () => ({ apiClient: { get, post } }))
const card = {
  term_id: 1,
  company: 'Пример',
  inn: null,
  source_chat: 'Чат',
  date: '2026-11-20',
  offer_type: 'company',
  terms: { category: 'Запчасти', rate: '10', rate_unit: '%' },
  client_fields: {},
  client_comment: null,
  source_platform: 'telegram',
  version: 'v1',
  invoice: null,
  documents: [],
  unknown: [],
  match: 'possible',
}
const answer = (company: string) => ({
  data: { results: [{ ...card, company }], coverage_warning: 'История неполная' },
})
function mount(client: QueryClient = createPortalQueryClient()) {
  return render(
    <QueryClientProvider client={client}>
      <TradingPage />
    </QueryClientProvider>,
  )
}
beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(new Date('2026-11-20T12:00:00'))
  get.mockReset()
  post.mockReset()
  sessionStorage.clear()
})
afterEach(() => {
  vi.useRealTimers()
})
function route(search: (url: string) => unknown) {
  get.mockImplementation((url: string) => {
    if (url.includes('/chat-directory'))
      return Promise.resolve({ data: { chats: [{ id: 2, name: 'Чат', hidden: false }] } })
    if (url.includes('/sources')) return Promise.resolve({ data: { sources: [] } })
    if (url.includes('/product-groups')) return Promise.resolve({ data: { groups: [] } })
    if (url.includes('/vat-options')) return Promise.resolve({ data: { values: ['не указан'] } })
    return search(url)
  })
}

test('retrying after a failed refresh hides the old error while the request runs', async () => {
  let searches = 0
  let finish!: (value: unknown) => void
  route(() => {
    searches++
    if (searches === 1) return Promise.resolve(answer('Первый'))
    if (searches === 2) return Promise.reject(new Error('offline'))
    return new Promise((resolve) => {
      finish = resolve
    })
  })
  const client = createPortalQueryClient()
  mount(client)
  expect(await screen.findByText('Первый', { selector: 'strong' })).toBeInTheDocument()
  void client.refetchQueries({ queryKey: ['trading-search'] })
  expect(await screen.findByText(/Не удалось загрузить предложения/)).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Повторить' }))
  expect(await screen.findByText('Загружаем предложения…')).toBeInTheDocument()
  expect(screen.queryByText(/Не удалось загрузить предложения/)).not.toBeInTheDocument()
  finish(answer('Третий'))
  expect(await screen.findByText('Третий', { selector: 'strong' })).toBeInTheDocument()
  expect(screen.queryByText(/Не удалось загрузить предложения/)).not.toBeInTheDocument()
})

test('an equal list that arrives after a creation during file work is still reported as possibly changed', async () => {
  let searches = 0
  let finish!: (value: unknown) => void
  route(() => {
    searches++
    if (searches === 1) return Promise.resolve(answer('Пример'))
    return new Promise((resolve) => {
      finish = resolve
    })
  })
  mount()
  await userEvent.click((await screen.findByText('Пример', { selector: 'strong' })).closest('summary')!)
  const input = screen.getByLabelText('Файлы компании') as HTMLInputElement
  await userEvent.upload(input, new File(['x'], 'важный.txt'))
  act(() => {
    window.dispatchEvent(
      new CustomEvent('trading-create-completed', { detail: 'trading-create-result-v2:account-a:user-a' }),
    )
  })
  await waitFor(() => expect(searches).toBe(2))
  finish(answer('Пример'))
  expect(await screen.findByText(/они могли измениться/)).toBeInTheDocument()
  expect(input.files?.[0]).toBeDefined()
})

test('returning to previously applied filters does not show the old list before the answer', async () => {
  let searches = 0
  let finish!: (value: unknown) => void
  route(() => {
    searches++
    if (searches === 1) return Promise.resolve(answer('Первый список'))
    if (searches === 2) return Promise.resolve(answer('Второй список'))
    return new Promise((resolve) => {
      finish = resolve
    })
  })
  mount()
  expect(await screen.findByText('Первый список', { selector: 'strong' })).toBeInTheDocument()
  await userEvent.type(screen.getByLabelText('Поиск'), 'пример')
  await userEvent.click(screen.getByRole('button', { name: 'Найти' }))
  expect(await screen.findByText('Второй список', { selector: 'strong' })).toBeInTheDocument()
  await userEvent.clear(screen.getByLabelText('Поиск'))
  await userEvent.click(screen.getByRole('button', { name: 'Найти' }))
  expect(await screen.findByText('Загружаем предложения…')).toBeInTheDocument()
  expect(screen.queryByText('Первый список', { selector: 'strong' })).not.toBeInTheDocument()
  finish(answer('Третий список'))
  expect(await screen.findByText('Третий список', { selector: 'strong' })).toBeInTheDocument()
})

// Known residual difference to the revision counter: the completion event resets the entry of the filters still on
// screen before onCreated switches to the cleared ones, so one extra request goes out for the old filters. Step 4
// (one completion signal) removes it; the expected number for custom filters then becomes 1.
test.each([
  { name: 'default filters', query: '', extra: 0 },
  { name: 'custom filters', query: 'пример', extra: 1 },
])('a creation under $name requests the cleared list', async ({ query, extra }) => {
  const urls: string[] = []
  route((url) => {
    urls.push(url)
    return Promise.resolve(answer(`Список ${urls.length}`))
  })
  post.mockResolvedValue({ data: { item: card, term_id: card.term_id, invoice_id: null, duplicate: false } })
  mount()
  await screen.findByText('Список 1', { selector: 'strong' })
  if (query) {
    await userEvent.type(screen.getByLabelText('Поиск'), query)
    await userEvent.click(screen.getByRole('button', { name: 'Найти' }))
    await waitFor(() => expect(urls.some((url) => url.includes('q='))).toBe(true))
  }
  await userEvent.click(screen.getByRole('button', { name: 'Новое предложение' }))
  await screen.findByRole('option', { name: 'Чат' })
  await userEvent.selectOptions(screen.getAllByLabelText('Тип предложения')[0], 'company')
  await userEvent.selectOptions(screen.getByLabelText('Чат-источник'), '2')
  await userEvent.type(screen.getByLabelText('Название компании'), 'Пример')
  const before = urls.length
  await userEvent.click(screen.getByRole('button', { name: 'Создать предложение' }))
  await screen.findByRole('heading', { name: 'Предложение создано: Пример' })
  await waitFor(() => expect(urls[urls.length - 1]).not.toContain('q='))
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 50))
  })
  expect(urls.length - before).toBe(1 + extra)
})
