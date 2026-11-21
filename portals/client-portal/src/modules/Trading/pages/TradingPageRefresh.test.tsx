import { act, render, screen, waitFor, within } from '@testing-library/react'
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
  let complete!: (value: unknown) => void
  route(() => {
    searches++
    if (searches === 1) return Promise.resolve(answer('Пример'))
    return new Promise((resolve) => {
      finish = resolve
    })
  })
  post.mockReturnValueOnce(
    new Promise((resolve) => {
      complete = resolve
    }),
  )
  mount()
  await userEvent.click((await screen.findByText('Пример', { selector: 'strong' })).closest('summary')!)
  const input = screen.getByLabelText('Файлы компании') as HTMLInputElement
  await userEvent.upload(input, new File(['x'], 'важный.txt'))
  // The creation is started, its form is closed, and the answer arrives while the file is still selected.
  await userEvent.click(screen.getByRole('button', { name: 'Новое предложение' }))
  await screen.findByRole('option', { name: 'Чат' })
  const dialog = within(document.querySelector('.create-offer-dialog') as HTMLElement)
  await userEvent.selectOptions(dialog.getByLabelText('Тип предложения'), 'company')
  await userEvent.selectOptions(dialog.getByLabelText('Чат-источник'), '2')
  await userEvent.type(dialog.getByLabelText('Название компании'), 'Создаваемая')
  await userEvent.click(dialog.getByRole('button', { name: 'Создать предложение' }))
  await userEvent.click(dialog.getByRole('button', { name: 'Закрыть форму создания' }))
  expect(searches).toBe(1)
  await act(async () => {
    complete({
      data: { item: { ...card, company: 'Создаваемая' }, term_id: card.term_id, invoice_id: null, duplicate: false },
    })
  })
  await waitFor(() => expect(searches).toBe(2))
  finish(answer('Пример'))
  expect(await screen.findByText(/они могли измениться/)).toBeInTheDocument()
  expect(await screen.findByRole('heading', { name: 'Предложение создано: Создаваемая' })).toBeInTheDocument()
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

// The creation reports once (onCreated, or the announced result when its form is gone), so a creation under custom
// filters requests only the cleared list, as it did with the revision counter.
test.each([
  { name: 'default filters', query: '' },
  { name: 'custom filters', query: 'пример' },
])('a creation under $name requests the cleared list exactly once', async ({ query }) => {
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
  expect(urls.length - before).toBe(1)
})

test('after a saved card an equal list that arrives during file work is still reported as possibly changed', async () => {
  const editable = {
    ...card,
    public_text: { revision: null },
    client_comment: { revision: null },
    operator_review: { revision: null },
  }
  let searches = 0
  let finish!: (value: unknown) => void
  route(() => {
    searches++
    if (searches === 1) return Promise.resolve({ data: { results: [editable], coverage_warning: 'История неполная' } })
    return new Promise((resolve) => {
      finish = resolve
    })
  })
  post.mockResolvedValue({ data: { item: { ...editable, version: 'v2' } } })
  mount()
  await userEvent.click((await screen.findByText('Пример', { selector: 'strong' })).closest('summary')!)
  await userEvent.upload(screen.getByLabelText('Файлы компании'), new File(['x'], 'важный.txt'))
  await userEvent.type(screen.getByLabelText('БИК'), '049805746')
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить поля' }))
  await waitFor(() => expect(searches).toBe(2))
  expect(await screen.findByText('Загружаем предложения…')).toBeInTheDocument()
  finish({ data: { results: [editable], coverage_warning: 'История неполная' } })
  expect(await screen.findByText(/они могли измениться/)).toBeInTheDocument()
})
