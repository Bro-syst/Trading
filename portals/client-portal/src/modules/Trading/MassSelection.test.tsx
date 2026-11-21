import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClientProvider } from '@tanstack/react-query'
import { createPortalQueryClient } from '@/core/query/createPortalQueryClient'
import { SourcePreview, TransferPreparation } from './TransferPreparation'
import { RecipientQueue } from './RecipientQueue'
const api = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }))
vi.mock('@/core/api/apiClient', () => ({ apiClient: api }))
vi.mock('@/core/auth/useAuth', () => ({ useAuth: () => ({ user: { userId: 'u', clientAccountId: 'a' } }) }))
const date = '2026-11-20'
const owner = 'a:u'
const card = {
  term_id: 1,
  company_id: 10,
  source_chat_id: 3,
  message_id: 4,
  company: 'Компания',
  inn: null,
  source_chat: 'Источник',
  date,
  offer_type: 'company',
  terms: {},
  client_fields: {},
  unknown: [],
  match: 'full',
  version: 'card-v1',
  public_text: { revision: 1, stale: false },
  client_comment: { revision: 2 },
}
const second = { ...card, term_id: 2, company_id: 20, message_id: 5, company: 'Исключённая' }
const task = {
  id: 11,
  term_id: 1,
  company_id: 10,
  source_chat_id: 3,
  message_id: 4,
  company: 'Компания',
  inn: null,
  source_chat: 'Источник',
  date,
  offer_type: 'company',
  terms: {},
  status: 'pending',
  reasons: [],
  version: 'task-v1',
}
const counts = { pending: 1, review: 0, sent: 0, excluded: 1, withdrawn: 0 }
const chats = {
  chats: [{ id: 7, name: 'Получатель', recipient: true, hidden: false, platform: 'telegram', counts }],
  past_dates: [],
}
const queued = {
  tasks: [
    task,
    {
      ...task,
      id: 12,
      term_id: 2,
      company_id: 20,
      message_id: 5,
      company: 'Исключённая',
      status: 'excluded',
      reasons: ['recipient_source_today'],
    },
  ],
  coverage: 'История неполна',
}
const withClient = (node: React.ReactNode) =>
  render(<QueryClientProvider client={createPortalQueryClient()}>{node}</QueryClientProvider>)
beforeEach(() => {
  sessionStorage.clear()
  api.get.mockReset()
  api.post.mockReset()
  api.get.mockImplementation((url: string) =>
    Promise.resolve({
      data: url.endsWith('/chats') ? chats : url.endsWith('/tasks') ? queued : { results: [card, second] },
    }),
  )
})
test('bulk source selection sends exact selected snapshots to explicit recipient step', async () => {
  const go = vi.fn()
  render(<SourcePreview owner={owner} date={date} cards={[card, second]} onChooseRecipient={go} />)
  await userEvent.click(screen.getByRole('button', { name: 'Выбрать все предложения' }))
  expect(screen.getByRole('checkbox', { name: 'Компания' })).toBeChecked()
  expect(screen.getByRole('checkbox', { name: 'Исключённая' })).toBeChecked()
  await userEvent.click(screen.getByRole('button', { name: 'Выбрать получателя для предложений' }))
  expect(go).toHaveBeenCalledWith([
    expect.objectContaining({ term_id: 1, version: 'card-v1' }),
    expect.objectContaining({ term_id: 2 }),
  ])
  await userEvent.click(screen.getByRole('button', { name: 'Снять выбор предложений' }))
  expect(screen.getByRole('checkbox', { name: 'Компания' })).not.toBeChecked()
})
test('recipient handoff chooses only server pending matches and reports own-source exclusion', async () => {
  withClient(<RecipientQueue initialDate={date} sourceSelection={{ date, cards: [card, second] }} />)
  await userEvent.click(await screen.findByRole('button', { name: 'Получатель' }))
  await userEvent.click(await screen.findByRole('button', { name: 'Проверить выбранные предложения для получателя' }))
  expect(await screen.findByText(/Компания · вариант № 1: доступно и выбрано/)).toBeInTheDocument()
  expect(
    screen.getByText(/Исключённая · вариант № 2: Исключённые: получатель сам прислал предложение/),
  ).toBeInTheDocument()
  const prep = screen.getByText('Подготовка текста').closest('section')!
  await waitFor(() => expect(within(prep).getByRole('checkbox', { name: /Выбрать задачу Компания/ })).toBeChecked())
  expect(within(prep).queryByRole('checkbox', { name: 'Исключённая' })).not.toBeInTheDocument()
  expect(api.get).toHaveBeenCalledWith(
    '/api/client/v1/trading/tasks',
    expect.objectContaining({ params: { date, chat_id: 7 } }),
  )
})
test('changed card or duplicate sources do not enter handoff', async () => {
  const duplicate = { ...card, term_id: 3, message_id: 6, company: 'Другой источник' }
  const tasks = { tasks: [task, { ...task, id: 13, term_id: 3, message_id: 6 }], coverage: 'Покрытие' }
  api.get.mockImplementation((url: string) =>
    Promise.resolve({
      data: url.endsWith('/chats') ? chats : url.endsWith('/tasks') ? tasks : { results: [card, duplicate] },
    }),
  )
  withClient(<RecipientQueue initialDate={date} sourceSelection={{ date, cards: [card, duplicate] }} />)
  await userEvent.click(await screen.findByRole('button', { name: 'Получатель' }))
  await userEvent.click(await screen.findByRole('button', { name: 'Проверить выбранные предложения для получателя' }))
  expect(await screen.findAllByText(/несколько источников одной компании/)).toHaveLength(2)
  const prep = screen.getByText('Подготовка текста').closest('section')!
  expect(
    within(prep)
      .getAllByRole('checkbox', { name: /Выбрать задачу/ })
      .every((input) => !(input as HTMLInputElement).checked),
  ).toBe(true)
})
test('queue bulk selection uses only pending tasks and can be cleared', async () => {
  render(
    <TransferPreparation
      owner={owner}
      date={date}
      chatId={7}
      tasks={[task, { ...task, id: 12, status: 'review', company: 'Проверка' }]}
      refreshQueue={async () => true}
    />,
  )
  await userEvent.click(screen.getByRole('button', { name: 'Выбрать все доступные задачи' }))
  expect(screen.getByRole('checkbox', { name: 'Компания' })).toBeChecked()
  expect(screen.queryByRole('checkbox', { name: 'Проверка' })).not.toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Снять выбор задач' }))
  expect(screen.getByRole('checkbox', { name: 'Компания' })).not.toBeChecked()
})

test('changed card or task identity is reported without selecting it', async () => {
  api.get.mockImplementation((url: string) =>
    Promise.resolve({
      data: url.endsWith('/chats')
        ? chats
        : url.endsWith('/tasks')
          ? { ...queued, tasks: [{ ...task, message_id: 99 }] }
          : { results: [{ ...card, version: 'new-card' }, second] },
    }),
  )
  withClient(<RecipientQueue initialDate={date} sourceSelection={{ date, cards: [card] }} />)
  await userEvent.click(await screen.findByRole('button', { name: 'Получатель' }))
  await userEvent.click(await screen.findByRole('button', { name: 'Проверить выбранные предложения для получателя' }))
  expect(await screen.findByText(/изменилось или больше не найдено/)).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Подготовить блок' })).toBeDisabled()
})
test('recipient whose role is removed during verification cannot be handed tasks', async () => {
  let reads = 0
  api.get.mockImplementation((url: string) => {
    if (url.endsWith('/chats')) {
      reads++
      return Promise.resolve({
        data: reads === 1 ? chats : { ...chats, chats: [{ ...chats.chats[0], recipient: false }] },
      })
    }
    return Promise.resolve({ data: url.endsWith('/tasks') ? queued : { results: [card] } })
  })
  withClient(<RecipientQueue initialDate={date} sourceSelection={{ date, cards: [card] }} />)
  await userEvent.click(await screen.findByRole('button', { name: 'Получатель' }))
  await userEvent.click(await screen.findByRole('button', { name: 'Проверить выбранные предложения для получателя' }))
  expect(await screen.findByText(/Не удалось проверить получателя/)).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Подготовить блок' })).toBeDisabled()
})
test('changed task identity prevents selection even if term id matches', async () => {
  api.get.mockImplementation((url: string) =>
    Promise.resolve({
      data: url.endsWith('/chats')
        ? chats
        : url.endsWith('/tasks')
          ? { ...queued, tasks: [{ ...task, message_id: 99 }] }
          : { results: [card] },
    }),
  )
  withClient(<RecipientQueue initialDate={date} sourceSelection={{ date, cards: [card] }} />)
  await userEvent.click(await screen.findByRole('button', { name: 'Получатель' }))
  await userEvent.click(await screen.findByRole('button', { name: 'Проверить выбранные предложения для получателя' }))
  expect(await screen.findByText(/недоступно в очереди получателя/)).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Подготовить блок' })).toBeDisabled()
})
test('recipient/date switch before delayed verification does not apply stale handoff', async () => {
  let finish!: (value: unknown) => void
  let count = 0
  api.get.mockImplementation((url: string) => {
    if (url.endsWith('/chats')) return Promise.resolve({ data: chats })
    if (url.endsWith('/search'))
      return new Promise((resolve) => {
        finish = resolve
      })
    count++
    return Promise.resolve({ data: queued })
  })
  withClient(<RecipientQueue initialDate={date} sourceSelection={{ date, cards: [card] }} />)
  await userEvent.click(await screen.findByRole('button', { name: 'Получатель' }))
  await userEvent.click(await screen.findByRole('button', { name: 'Проверить выбранные предложения для получателя' }))
  await userEvent.clear(screen.getByLabelText('Дата очереди'))
  await userEvent.type(screen.getByLabelText('Дата очереди'), '2026-11-21')
  finish({ data: { results: [card] } })
  await waitFor(() => expect(screen.queryByText(/доступно и выбрано/)).not.toBeInTheDocument())
  expect(count).toBeGreaterThan(0)
})

test('changing date during delayed chat check never loads old task queue', async () => {
  let finish!: (value: unknown) => void
  let chatsCount = 0
  api.get.mockImplementation((url: string) => {
    if (url.endsWith('/chats')) {
      chatsCount++
      return chatsCount === 2
        ? new Promise((resolve) => {
            finish = resolve
          })
        : Promise.resolve({ data: chats })
    }
    return Promise.resolve({ data: url.endsWith('/tasks') ? queued : { results: [card] } })
  })
  withClient(<RecipientQueue initialDate={date} sourceSelection={{ date, cards: [card] }} />)
  await userEvent.click(await screen.findByRole('button', { name: 'Получатель' }))
  await userEvent.click(await screen.findByRole('button', { name: 'Проверить выбранные предложения для получателя' }))
  const before = api.get.mock.calls.filter(([url]) => String(url).endsWith('/tasks')).length
  await userEvent.clear(screen.getByLabelText('Дата очереди'))
  await userEvent.type(screen.getByLabelText('Дата очереди'), '2026-11-21')
  finish({ data: chats })
  await waitFor(() => expect(screen.queryByText(/доступно и выбрано/)).not.toBeInTheDocument())
  expect(api.get.mock.calls.filter(([url]) => String(url).endsWith('/tasks'))).toHaveLength(before)
})
test('missing current card remains unavailable and no task is selected', async () => {
  api.get.mockImplementation((url: string) =>
    Promise.resolve({ data: url.endsWith('/chats') ? chats : url.endsWith('/tasks') ? queued : { results: [] } }),
  )
  withClient(<RecipientQueue initialDate={date} sourceSelection={{ date, cards: [card] }} />)
  await userEvent.click(await screen.findByRole('button', { name: 'Получатель' }))
  await userEvent.click(await screen.findByRole('button', { name: 'Проверить выбранные предложения для получателя' }))
  expect(await screen.findByText(/изменилось или больше не найдено/)).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Подготовить блок' })).toBeDisabled()
})

test('selected file blocks handoff without discarding file or issuing verification requests', async () => {
  const { DocumentUpload } = await import('./DocumentUpload')
  const full = {
    ...card,
    version: 'v1',
    public_text: { revision: null, stale: false },
    client_comment: { revision: null },
    operator_review: { revision: null },
    documents: [],
    company_documents: [],
  }
  withClient(
    <>
      <RecipientQueue initialDate={date} sourceSelection={{ date, cards: [card] }} />
      <DocumentUpload card={full} onUpdated={vi.fn()} />
    </>,
  )
  await userEvent.click(await screen.findByRole('button', { name: 'Получатель' }))
  const input = screen.getByLabelText('Файлы компании') as HTMLInputElement
  const file = new File(['x'], 'файл.txt')
  await userEvent.upload(input, file)
  const before = api.get.mock.calls.length
  await userEvent.click(await screen.findByRole('button', { name: 'Проверить выбранные предложения для получателя' }))
  expect(screen.getByText(/Завершите работу с выбранными файлами перед проверкой получателя/)).toBeInTheDocument()
  expect(api.get.mock.calls.length).toBe(before)
  expect(input.files?.[0]).toBe(file)
})

test('source selection change is refused while selected files remain', async () => {
  const allow = vi.fn(() => false)
  const go = vi.fn()
  render(<SourcePreview owner={owner} date={date} cards={[card]} onChooseRecipient={go} onSelectionChange={allow} />)
  await userEvent.click(screen.getByRole('checkbox', { name: 'Компания' }))
  expect(allow).toHaveBeenCalled()
  expect(screen.getByRole('checkbox', { name: 'Компания' })).not.toBeChecked()
  expect(go).not.toHaveBeenCalled()
})
test('changing source selection notifies caller before applying a new snapshot', async () => {
  const allow = vi.fn(() => true)
  const go = vi.fn()
  render(
    <SourcePreview owner={owner} date={date} cards={[card, second]} onChooseRecipient={go} onSelectionChange={allow} />,
  )
  await userEvent.click(screen.getByRole('button', { name: 'Выбрать все предложения' }))
  await userEvent.click(screen.getByRole('button', { name: 'Выбрать получателя для предложений' }))
  expect(go).toHaveBeenCalledTimes(1)
  await userEvent.click(screen.getByRole('checkbox', { name: 'Компания' }))
  expect(allow).toHaveBeenCalledTimes(2)
  expect(screen.getByRole('checkbox', { name: 'Компания' })).not.toBeChecked()
})

test('queue task selection is on the task card and controls preparation', async () => {
  withClient(<RecipientQueue initialDate={date} />)
  await userEvent.click(await screen.findByRole('button', { name: 'Получатель' }))
  const checkbox = await screen.findByRole('checkbox', { name: /Выбрать задачу Компания/ })
  const row = checkbox.closest('li')!
  expect(within(row).getByText(/Компания · ИНН/)).toBeInTheDocument()
  expect(row.querySelector('details')).not.toHaveAttribute('open')
  await userEvent.click(checkbox)
  expect(checkbox).toBeChecked()
  expect(row.querySelector('details')).not.toHaveAttribute('open')
  expect(screen.getByRole('button', { name: 'Подготовить блок' })).toBeEnabled()
  await userEvent.click(screen.getByRole('button', { name: 'Снять выбор задач' }))
  expect(checkbox).not.toBeChecked()
})
