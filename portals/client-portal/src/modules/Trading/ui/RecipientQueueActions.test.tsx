import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClientProvider } from '@tanstack/react-query'
import { createPortalQueryClient } from '@/core/query/createPortalQueryClient'
import { RecipientQueue } from './RecipientQueue'
const api = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }))
vi.mock('@/core/api/apiClient', () => ({ apiClient: api }))
vi.mock('@/core/auth/useAuth', () => ({ useAuth: () => ({ user: { userId: 'u', clientAccountId: 'a' } }) }))
const date = '2026-11-20'
const card = {
  term_id: 1,
  company: 'Компания',
  inn: null,
  source_chat: 'Чат',
  date,
  offer_type: 'company',
  terms: {},
  client_fields: {},
  unknown: [],
  match: 'full',
  version: 'v1',
  message_id: 4,
  public_text: { revision: null, stale: false },
  client_comment: { revision: null, text: '' },
  operator_review: { revision: null },
  documents: [],
  company_documents: [],
}
const task = {
  id: 11,
  term_id: 1,
  company: 'Компания',
  inn: null,
  source_chat: 'Чат',
  date,
  offer_type: 'company',
  terms: {},
  status: 'pending',
  reasons: [],
  version: 'task-v1',
}
const counts = { pending: 1, review: 0, sent: 0, excluded: 0, withdrawn: 0 }
const overview = {
  chats: [{ id: 7, name: 'Получатель', recipient: true, hidden: false, platform: 'telegram', counts }],
  past_dates: [],
}
beforeEach(() => {
  sessionStorage.clear()
  api.get.mockReset()
  api.post.mockReset()
  api.get.mockImplementation((url: string) =>
    Promise.resolve({
      data: url.endsWith('/chats')
        ? overview
        : url.endsWith('/tasks')
          ? { tasks: [task], coverage: 'История неполна' }
          : url.endsWith('/search')
            ? { results: [card] }
            : url.endsWith('/product-groups')
              ? { groups: [] }
              : url.endsWith('/vat-options')
                ? { values: ['не указан'] }
                : { text: 'Сообщение', chat: 'Чат', date, time: null, platform: 'telegram' },
    }),
  )
})
function mount(onWithdraw = vi.fn()) {
  return render(
    <QueryClientProvider client={createPortalQueryClient()}>
      <RecipientQueue initialDate={date} onWithdraw={onWithdraw} />
    </QueryClientProvider>,
  )
}
test('active task opens actual card with editor, original and document controls', async () => {
  const onWithdraw = vi.fn()
  mount(onWithdraw)
  await userEvent.click(await screen.findByRole('button', { name: 'Получатель' }))
  await userEvent.click(await screen.findByText(/Компания · ИНН/))
  await userEvent.click((await screen.findByText('Компания', { selector: 'strong' })).closest('summary')!)
  expect(screen.getByLabelText('Название компании')).toHaveValue('Компания')
  expect(screen.getByLabelText('Файлы компании')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Открыть исходное сообщение' })).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Снять предложение' }))
  expect(onWithdraw).toHaveBeenCalledWith(expect.objectContaining({ term_id: 1, version: 'v1' }))
})
test('withdrawn task never exposes an unrelated active editor', async () => {
  api.get.mockImplementation((url: string) =>
    Promise.resolve({
      data: url.endsWith('/chats')
        ? overview
        : url.endsWith('/tasks')
          ? { tasks: [{ ...task, status: 'withdrawn' }], coverage: 'История неполна' }
          : { results: [card] },
    }),
  )
  mount()
  await userEvent.click(await screen.findByRole('button', { name: 'Получатель' }))
  await userEvent.click(await screen.findByRole('tab', { name: 'Снятые · 1' }))
  await userEvent.click(screen.getByText(/Компания · ИНН/))
  expect(screen.queryByLabelText('Название компании')).not.toBeInTheDocument()
  expect(api.get.mock.calls.filter(([url]) => String(url).endsWith('/search'))).toHaveLength(0)
})
test('card saving updates task data and current card', async () => {
  api.post.mockResolvedValue({ data: { item: { ...card, version: 'v2', client_fields: { subject: 'Новое' } } } })
  mount()
  await userEvent.click(await screen.findByRole('button', { name: 'Получатель' }))
  await userEvent.click(await screen.findByText(/Компания · ИНН/))
  await userEvent.click((await screen.findByText('Компания', { selector: 'strong' })).closest('summary')!)
  await userEvent.type(screen.getByLabelText('Назначение'), 'Новое')
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить поля' }))
  await waitFor(() =>
    expect(api.post).toHaveBeenCalledWith(
      '/api/client/v1/trading/terms/1/card',
      expect.objectContaining({ changes: { client_fields: { subject: 'Новое' } } }),
      { skipAuthRefresh: true },
    ),
  )
  await waitFor(() =>
    expect(api.get.mock.calls.filter(([url]) => String(url).endsWith('/tasks')).length).toBeGreaterThan(1),
  )
})

test('saving a second card does not lose a selected file on the first card', async () => {
  const { within } = await import('@testing-library/react')
  const cardB = { ...card, term_id: 2, company: 'Компания Б' }
  const taskB = { ...task, id: 12, term_id: 2, company: 'Компания Б' }
  api.get.mockImplementation((url: string) =>
    Promise.resolve({
      data: url.endsWith('/chats')
        ? overview
        : url.endsWith('/tasks')
          ? { tasks: [task, taskB], coverage: 'История неполна' }
          : url.endsWith('/search')
            ? { results: [card, cardB] }
            : url.endsWith('/product-groups')
              ? { groups: [] }
              : url.endsWith('/vat-options')
                ? { values: ['не указан'] }
                : {},
    }),
  )
  api.post.mockResolvedValue({ data: { item: { ...cardB, version: 'v2', client_fields: { subject: 'Новое' } } } })
  mount()
  await userEvent.click(await screen.findByRole('button', { name: 'Получатель' }))
  await userEvent.click(await screen.findByText(/Компания · ИНН/))
  await userEvent.click(screen.getByText(/Компания Б · ИНН/))
  const first = (await screen.findByText('Компания', { selector: 'strong' })).closest('li')!
  const second = (await screen.findByText('Компания Б', { selector: 'strong' })).closest('li')!
  await userEvent.click(within(first).getByText('Компания', { selector: 'strong' }).closest('summary')!)
  await userEvent.click(within(second).getByText('Компания Б', { selector: 'strong' }).closest('summary')!)
  const file = new File(['x'], 'важный.txt')
  const input = within(first).getByLabelText('Файлы компании') as HTMLInputElement
  await userEvent.upload(input, file)
  await userEvent.type(within(second).getByLabelText('Назначение'), 'Новое')
  await userEvent.click(within(second).getByRole('button', { name: 'Сохранить поля' }))
  await screen.findByText(/Завершите работу с выбранными файлами, затем обновите очередь/)
  expect(input.files?.[0]).toBe(file)
  await userEvent.click(screen.getByRole('tab', { name: 'На проверке · 0' }))
  expect(input.files?.[0]).toBe(file)
  expect(screen.getByText(/перед сменой очереди или вкладки/)).toBeInTheDocument()
})
test('lifecycle completion refreshes the selected queue', async () => {
  const wrapper = (revision: number) => (
    <QueryClientProvider client={client}>
      <RecipientQueue initialDate={date} lifecycleRevision={revision} />
    </QueryClientProvider>
  )
  const client = createPortalQueryClient()
  const view = render(wrapper(0))
  await userEvent.click(await screen.findByRole('button', { name: 'Получатель' }))
  await screen.findByText('История неполна')
  const before = api.get.mock.calls.filter(([url]) => String(url).endsWith('/tasks')).length
  view.rerender(wrapper(1))
  await waitFor(() =>
    expect(api.get.mock.calls.filter(([url]) => String(url).endsWith('/tasks')).length).toBeGreaterThan(before),
  )
})

test('selected file survives a failed refresh already in flight and blocks chat management', async () => {
  let reject!: (error: unknown) => void
  let taskCalls = 0
  api.get.mockImplementation((url: string) => {
    if (url.endsWith('/tasks')) {
      taskCalls++
      return taskCalls === 1
        ? Promise.resolve({ data: { tasks: [task], coverage: 'История неполна' } })
        : new Promise((_resolve, fail) => {
            reject = fail
          })
    }
    return Promise.resolve({
      data: url.endsWith('/chats')
        ? overview
        : url.endsWith('/search')
          ? { results: [card] }
          : url.endsWith('/product-groups')
            ? { groups: [] }
            : url.endsWith('/vat-options')
              ? { values: ['не указан'] }
              : {},
    })
  })
  mount()
  await userEvent.click(await screen.findByRole('button', { name: 'Получатель' }))
  await userEvent.click(await screen.findByText(/Компания · ИНН/))
  await userEvent.click((await screen.findByText('Компания', { selector: 'strong' })).closest('summary')!)
  await userEvent.click(screen.getByRole('button', { name: 'Обновить очередь' }))
  const input = screen.getByLabelText('Файлы компании') as HTMLInputElement
  const file = new File(['x'], 'важный.txt')
  await userEvent.upload(input, file)
  reject({ status: 500 })
  expect(await screen.findByText(/Не удалось загрузить очередь/)).toBeInTheDocument()
  expect(input.files?.[0]).toBe(file)
  await userEvent.click(screen.getByRole('button', { name: 'Управление чатами' }))
  expect(screen.getByText(/перед сменой очереди или вкладки/)).toBeInTheDocument()
  expect(input.files?.[0]).toBe(file)
})

test('successful background queue replacement keeps the mounted file until explicit refresh', async () => {
  let finish!: (value: unknown) => void
  let calls = 0
  api.get.mockImplementation((url: string) => {
    if (url.endsWith('/tasks')) {
      calls++
      return calls === 1
        ? Promise.resolve({ data: { tasks: [task], coverage: 'История неполна' } })
        : new Promise((resolve) => {
            finish = resolve
          })
    }
    return Promise.resolve({
      data: url.endsWith('/chats')
        ? overview
        : url.endsWith('/search')
          ? { results: [card] }
          : url.endsWith('/product-groups')
            ? { groups: [] }
            : url.endsWith('/vat-options')
              ? { values: ['не указан'] }
              : {},
    })
  })
  mount()
  await userEvent.click(await screen.findByRole('button', { name: 'Получатель' }))
  await userEvent.click(await screen.findByText(/Компания · ИНН/))
  await userEvent.click((await screen.findByText('Компания', { selector: 'strong' })).closest('summary')!)
  await userEvent.click(screen.getByRole('button', { name: 'Обновить очередь' }))
  const input = screen.getByLabelText('Файлы компании') as HTMLInputElement
  const file = new File(['x'], 'важный.txt')
  await userEvent.upload(input, file)
  finish({ data: { tasks: [], coverage: 'Обновлено' } })
  expect(await screen.findByText(/Очередь изменилась; сохранён выбранный файл/)).toBeInTheDocument()
  expect(input.files?.[0]).toBe(file)
})

test('successful card refresh returning no card keeps selected native file', async () => {
  let finish!: (value: unknown) => void
  let searches = 0
  const client = createPortalQueryClient()
  api.get.mockImplementation((url: string) => {
    if (url.endsWith('/search')) {
      searches++
      return searches === 1
        ? Promise.resolve({ data: { results: [card] } })
        : new Promise((resolve) => {
            finish = resolve
          })
    }
    return Promise.resolve({
      data: url.endsWith('/chats')
        ? overview
        : url.endsWith('/tasks')
          ? { tasks: [task], coverage: 'История неполна' }
          : url.endsWith('/product-groups')
            ? { groups: [] }
            : url.endsWith('/vat-options')
              ? { values: ['не указан'] }
              : {},
    })
  })
  render(
    <QueryClientProvider client={client}>
      <RecipientQueue initialDate={date} />
    </QueryClientProvider>,
  )
  await userEvent.click(await screen.findByRole('button', { name: 'Получатель' }))
  await userEvent.click(await screen.findByText(/Компания · ИНН/))
  await userEvent.click((await screen.findByText('Компания', { selector: 'strong' })).closest('summary')!)
  void client.refetchQueries({ queryKey: ['recipient-card'] })
  await waitFor(() => expect(searches).toBe(2))
  const input = screen.getByLabelText('Файлы компании') as HTMLInputElement
  const file = new File(['x'], 'важный.txt')
  await userEvent.upload(input, file)
  finish({ data: { results: [] } })
  expect(await screen.findByText(/Карточка могла измениться или стать недоступной/)).toBeInTheDocument()
  expect(input.files?.[0]).toBe(file)
  expect(screen.getByRole('button', { name: 'Загрузить файлы' })).toBeDisabled()
  await userEvent.click(screen.getByRole('button', { name: 'Сбросить выбранные файлы' }))
  expect(screen.getByText('Выбор файлов сброшен.')).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Повторить карточку' }))
  await waitFor(() => expect(searches).toBe(3))
})

test('failed background card refresh retains file and allows explicit reset', async () => {
  let reject!: (value: unknown) => void
  let searches = 0
  const client = createPortalQueryClient()
  api.get.mockImplementation((url: string) => {
    if (url.endsWith('/search')) {
      searches++
      return searches === 1
        ? Promise.resolve({ data: { results: [card] } })
        : new Promise((_resolve, fail) => {
            reject = fail
          })
    }
    return Promise.resolve({
      data: url.endsWith('/chats')
        ? overview
        : url.endsWith('/tasks')
          ? { tasks: [task], coverage: 'История неполна' }
          : url.endsWith('/product-groups')
            ? { groups: [] }
            : url.endsWith('/vat-options')
              ? { values: ['не указан'] }
              : {},
    })
  })
  render(
    <QueryClientProvider client={client}>
      <RecipientQueue initialDate={date} />
    </QueryClientProvider>,
  )
  await userEvent.click(await screen.findByRole('button', { name: 'Получатель' }))
  await userEvent.click(await screen.findByText(/Компания · ИНН/))
  await userEvent.click((await screen.findByText('Компания', { selector: 'strong' })).closest('summary')!)
  void client.refetchQueries({ queryKey: ['recipient-card'] })
  await waitFor(() => expect(searches).toBe(2))
  const input = screen.getByLabelText('Файлы компании') as HTMLInputElement
  const file = new File(['x'], 'важный.txt')
  await userEvent.upload(input, file)
  reject({ status: 500 })
  expect(await screen.findByText(/Карточка могла измениться или стать недоступной/)).toBeInTheDocument()
  expect(input.files?.[0]).toBe(file)
  await userEvent.click(screen.getByRole('button', { name: 'Повторить карточку' }))
  expect(screen.getByText(/перед обновлением карточки/)).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Сбросить выбранные файлы' }))
  expect(screen.getByText('Выбор файлов сброшен.')).toBeInTheDocument()
})
