// Characterization (step 0 of the Trading refactor): reload with an unfinished operation, repeated clicks,
// a lost response (timeout) and 409. Each test records what the code does TODAY; it is the safety net for
// moving the persisted-command logic into one hook later. Everything is observed through the UI.
import { act, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClientProvider } from '@tanstack/react-query'
import { createPortalQueryClient } from '@/core/query/createPortalQueryClient'
import { CardEditor } from './CardEditor'
import { ChatManagement } from './ChatManagement'
import { CreateOffer } from './CreateOffer'
import { Lifecycle } from './Lifecycle'
import { TransferConfirmation } from './TransferConfirmation'
import { TransferHistory } from './TransferHistory'
import { TransferPreparation } from './TransferPreparation'

const api = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn(), identity: { userId: 'u', clientAccountId: 'a' } }))
vi.mock('@/core/api/apiClient', () => ({ apiClient: { get: api.get, post: api.post } }))
vi.mock('@/core/auth/useAuth', () => ({ useAuth: () => ({ user: api.identity }) }))

const date = '2026-11-20'
const item = {
  term_id: 10,
  company: 'Пример',
  inn: null,
  source_chat: 'Чат',
  date,
  offer_type: 'company',
  terms: {},
  client_fields: {},
  unknown: [],
  match: 'full',
}
const created = { data: { item, term_id: 10, invoice_id: null, duplicate: false } }
const lost = { kind: 'timeout' }
const deferred = () => {
  let resolve!: (value: unknown) => void
  let reject!: (error: unknown) => void
  const promise = new Promise((ok, fail) => {
    resolve = ok
    reject = fail
  })
  return { promise, resolve, reject }
}
beforeEach(() => {
  sessionStorage.clear()
  api.identity.userId = 'u'
  api.identity.clientAccountId = 'a'
  api.get.mockReset()
  api.post.mockReset()
})

describe('create offer', () => {
  const mount = (onCreated = vi.fn()) =>
    render(
      <QueryClientProvider client={createPortalQueryClient()}>
        <CreateOffer date={date} onCreated={onCreated} />
      </QueryClientProvider>,
    )
  beforeEach(() => {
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
    await userEvent.selectOptions(screen.getByLabelText('Тип предложения'), 'company')
    await userEvent.selectOptions(screen.getByLabelText('Чат-источник'), '1')
    await userEvent.type(screen.getByLabelText('Название компании'), 'Пример')
  }
  test('a lost response is never retried automatically; the same data stays locked and stored', async () => {
    api.post.mockRejectedValue(lost)
    mount()
    await fill()
    await userEvent.click(screen.getByRole('button', { name: 'Создать предложение' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Результат предыдущей попытки неизвестен')
    await new Promise((resolve) => setTimeout(resolve, 50))
    expect(api.post).toHaveBeenCalledTimes(1)
    expect(screen.getByRole('button', { name: 'Повторить создание' })).toBeEnabled()
    expect(screen.getByLabelText('Название компании')).toBeDisabled()
    const stored = JSON.parse(sessionStorage.getItem('trading-create-pending-v2:a:u')!)
    expect(stored).toEqual(api.post.mock.calls[0][1])
    expect(stored.operation_id).toMatch(/^[0-9a-f]{32}$/)
  })
  test('reload while the request is still in flight shows the unfinished operation; one retry click sends one identical request', async () => {
    const first = deferred()
    const second = deferred()
    api.post.mockReturnValueOnce(first.promise).mockReturnValueOnce(second.promise)
    const done = vi.fn()
    const view = mount(done)
    await fill()
    await userEvent.click(screen.getByRole('button', { name: 'Создать предложение' }))
    await waitFor(() => expect(api.post).toHaveBeenCalledTimes(1))
    const body = api.post.mock.calls[0][1]
    view.unmount()
    mount(done)
    expect(screen.getByText(/Повтор использует сохранённые данные и тот же идентификатор операции/)).toBeInTheDocument()
    expect(screen.getByLabelText('Название компании')).toHaveValue('Пример')
    expect(screen.getByLabelText('Название компании')).toBeDisabled()
    await userEvent.dblClick(screen.getByRole('button', { name: 'Повторить создание' }))
    await waitFor(() => expect(api.post).toHaveBeenCalledTimes(2))
    expect(api.post.mock.calls[1][1]).toEqual(body)
    expect(api.post.mock.calls[1][1].operation_id).toBe(body.operation_id)
    expect(api.post).toHaveBeenCalledTimes(2)
    second.resolve(created)
    await waitFor(() => expect(done).toHaveBeenCalledTimes(1))
    expect(sessionStorage.getItem('trading-create-pending-v2:a:u')).toBeNull()
    expect(JSON.parse(sessionStorage.getItem('trading-create-result-v2:a:u')!).term_id).toBe(10)
    await act(async () => {
      first.resolve(created)
    })
    expect(done).toHaveBeenCalledTimes(1)
  })
  test('a double click on the retry button after reload sends exactly one more request', async () => {
    api.post.mockRejectedValueOnce(lost)
    const view = mount()
    await fill()
    await userEvent.click(screen.getByRole('button', { name: 'Создать предложение' }))
    await screen.findByRole('alert')
    view.unmount()
    const retry = deferred()
    api.post.mockReturnValueOnce(retry.promise)
    mount()
    await userEvent.dblClick(screen.getByRole('button', { name: 'Повторить создание' }))
    expect(api.post).toHaveBeenCalledTimes(2)
    expect(screen.getByRole('button', { name: 'Повторить создание' })).toBeDisabled()
    retry.reject({ status: 503 })
    expect(await screen.findByRole('alert')).toHaveTextContent('Результат предыдущей попытки неизвестен')
    expect(sessionStorage.getItem('trading-create-pending-v2:a:u')).not.toBeNull()
  })
})

describe('transfer confirmation', () => {
  const block = {
    id: 9,
    chat_id: 7,
    date,
    version: 'v1',
    stale: false,
    task_ids: [1, 2],
    items: [
      { id: 1, company: 'Компания А' },
      { id: 2, company: 'Компания Б' },
    ],
    documents: [{ id: 4 }],
    document_candidates: [{ id: 4, name: 'Проверенный', ready: true }],
  }
  const key = 'trading-confirm-v1:a:u:9'
  const mount = () => render(<TransferConfirmation owner="a:u" block={block} onDone={vi.fn()} />)
  test('a lost response keeps the exact payload; after reload one retry click replays the same operation_id', async () => {
    api.post.mockRejectedValueOnce(lost)
    const view = mount()
    await userEvent.type(screen.getByLabelText('Фактический текст, если известен'), 'Текст')
    await userEvent.click(screen.getByRole('button', { name: 'Записать факт передачи' }))
    await screen.findByText(/Результат записи неизвестен/)
    await new Promise((resolve) => setTimeout(resolve, 50))
    expect(api.post).toHaveBeenCalledTimes(1)
    const body = api.post.mock.calls[0][1]
    expect(JSON.parse(sessionStorage.getItem(key)!)).toMatchObject({ payload: body, confirmed: false, ambiguous: true })
    view.unmount()
    api.post.mockResolvedValueOnce({ data: { id: 20, send_ids: [20, 21], warning: null } })
    mount()
    expect(screen.getByText(/Исход неизвестен/)).toBeInTheDocument()
    expect(screen.getByLabelText('Фактический текст, если известен')).toBeDisabled()
    await userEvent.dblClick(screen.getByRole('button', { name: 'Повторить запись с прежними данными' }))
    expect(await screen.findByText(/Записаны факты № 20, 21/)).toBeInTheDocument()
    expect(api.post).toHaveBeenCalledTimes(2)
    expect(api.post.mock.calls[1][1]).toEqual(body)
    expect(api.post.mock.calls[1][1].operation_id).toBe(body.operation_id)
  })
  test('reload while the request is in flight: a retry click sends nothing and the original result is shown on arrival', async () => {
    const first = deferred()
    api.post.mockReturnValueOnce(first.promise)
    const view = mount()
    await userEvent.click(screen.getByRole('button', { name: 'Записать факт передачи' }))
    await waitFor(() => expect(api.post).toHaveBeenCalledTimes(1))
    view.unmount()
    mount()
    expect(screen.getByText(/Исход неизвестен/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Повторить запись с прежними данными' }))
    expect(api.post).toHaveBeenCalledTimes(1)
    await act(async () => {
      first.resolve({ data: { id: 30, send_ids: [30, 31], warning: 'Внимание' } })
    })
    expect(await screen.findByText(/Записаны факты № 30, 31\. Внимание/)).toBeInTheDocument()
    expect(JSON.parse(sessionStorage.getItem(key)!).confirmed).toBe(true)
  })
  test('409 keeps the typed input stored as a draft and restores it after the explicit review', async () => {
    api.post.mockRejectedValueOnce({ status: 409 })
    api.get.mockImplementation((url: string) =>
      Promise.resolve({ data: url.endsWith('/history') ? { sends: [] } : block }),
    )
    mount()
    await userEvent.type(screen.getByLabelText('Фактическое время, если известно'), '15:30')
    await userEvent.click(screen.getByRole('checkbox', { name: 'Компания Б' }))
    await userEvent.click(screen.getByRole('button', { name: 'Записать факт передачи' }))
    await screen.findByText(/Запись отклонена/)
    expect(JSON.parse(sessionStorage.getItem(`${key}:draft`)!)).toMatchObject({ tasks: [1], actualTime: '15:30' })
    expect(screen.getByLabelText('Фактическое время, если известно')).toHaveValue('15:30')
    expect(screen.getByLabelText('Фактическое время, если известно')).toBeDisabled()
    await userEvent.click(screen.getByRole('button', { name: 'Сверить блок и историю передачи' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Сверил историю и изменить ввод' }))
    expect(screen.getByLabelText('Фактическое время, если известно')).toHaveValue('15:30')
    expect(screen.getByLabelText('Фактическое время, если известно')).toBeEnabled()
    expect(screen.getByRole('checkbox', { name: 'Компания Б' })).not.toBeChecked()
    expect(sessionStorage.getItem(key)).toBeNull()
  })
})

describe('lifecycle (withdraw / reopen)', () => {
  const key = 'trading-lifecycle-v1:a:u'
  const selected = {
    ...item,
    term_id: 1,
    company: 'Компания',
    version: 'v1',
    public_text: { revision: 5 },
    client_comment: { revision: 6 },
    operator_review: { revision: 7 },
  }
  const withdrawn = {
    term_id: 1,
    company: 'Компания',
    inn: null,
    source_chat: 'Чат',
    date,
    version: 'v2',
    reopenable: true,
  }
  const mount = (card: typeof selected | null = selected) =>
    render(<Lifecycle date={date} selected={card} onClear={vi.fn()} onUpdated={vi.fn()} />)
  beforeEach(() => {
    api.get.mockImplementation((url: string) =>
      Promise.resolve({ data: url.endsWith('withdrawn') ? { items: [withdrawn] } : { results: [selected] } }),
    )
  })
  test('a lost withdraw response is not retried; after reload the intent is shown and no new write is offered', async () => {
    api.post.mockRejectedValueOnce(lost)
    const view = mount()
    await userEvent.type(screen.getByLabelText('Причина'), 'Причина')
    await userEvent.click(screen.getByRole('button', { name: 'Подтвердить снятие' }))
    await screen.findByText(/Результат не подтверждён/)
    await new Promise((resolve) => setTimeout(resolve, 50))
    expect(api.post).toHaveBeenCalledTimes(1)
    expect(JSON.parse(sessionStorage.getItem(key)!)).toEqual({
      termId: 1,
      company: 'Компания',
      date,
      action: 'withdraw',
      reason: 'Причина',
      version: 'v1',
      confirmed: false,
    })
    view.unmount()
    mount()
    expect(
      screen.getByText(/Результат неизвестен или отклонён: снятие Компания, 2026-11-20\. Причина: Причина\./),
    ).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Подтвердить снятие' })).not.toBeInTheDocument()
    expect(api.post).toHaveBeenCalledTimes(1)
  })
  test('reload while the withdraw request is in flight blocks comparison until it settles and then reports the answer', async () => {
    const pending = deferred()
    api.post.mockReturnValueOnce(pending.promise)
    const view = mount()
    await userEvent.type(screen.getByLabelText('Причина'), 'Причина')
    await userEvent.click(screen.getByRole('button', { name: 'Подтвердить снятие' }))
    await waitFor(() => expect(api.post).toHaveBeenCalledTimes(1))
    view.unmount()
    mount()
    expect(screen.getByRole('button', { name: 'Сверить активные и снятые' })).toBeDisabled()
    expect(screen.queryByRole('button', { name: 'Подтвердить снятие' })).not.toBeInTheDocument()
    await act(async () => {
      pending.resolve({ data: { term_id: 1, active: false } })
    })
    await waitFor(() => expect(screen.getByRole('button', { name: 'Сверить активные и снятые' })).toBeEnabled())
    expect(screen.getByText(/Ответ получен: снятие Компания/)).toBeInTheDocument()
    expect(api.post).toHaveBeenCalledTimes(1)
  })
  test('a lost reopen response survives reload as a reopen intent and blocks a second write', async () => {
    api.post.mockRejectedValueOnce(lost)
    const view = mount(null)
    await userEvent.click(screen.getByRole('button', { name: 'Снятые предложения' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Восстановить' }))
    await userEvent.type(screen.getByLabelText('Причина'), 'Вернуть')
    await userEvent.dblClick(screen.getByRole('button', { name: 'Подтвердить восстановление' }))
    await screen.findByText(/Результат не подтверждён/)
    expect(api.post).toHaveBeenCalledTimes(1)
    expect(JSON.parse(sessionStorage.getItem(key)!)).toMatchObject({
      action: 'reopen',
      version: 'v2',
      confirmed: false,
    })
    view.unmount()
    mount(null)
    expect(screen.getByText(/Результат неизвестен или отклонён: восстановление Компания/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Снятые предложения' }))
    expect(await screen.findByRole('button', { name: 'Восстановить' })).toBeDisabled()
    expect(api.post).toHaveBeenCalledTimes(1)
  })
})

describe('chat management', () => {
  const owner = 'a:u'
  const key = `trading-chat-management-v1:${owner}`
  const chat = { id: 1, name: 'Источник', recipient: false, hidden: false, platform: 'telegram' }
  beforeEach(() => {
    api.get.mockResolvedValue({ data: { chats: [chat] } })
  })
  const mount = () => render(<ChatManagement owner={owner} date={date} onUpdated={vi.fn()} />)
  test('a double click sends one request; a lost response is not retried and survives reload', async () => {
    api.post.mockRejectedValue(lost)
    const view = mount()
    await screen.findByText('Источник', { selector: 'strong' })
    await userEvent.dblClick(screen.getByRole('button', { name: 'Назначить получателя: Источник' }))
    expect(await screen.findByText(/Результат не подтверждён/)).toBeInTheDocument()
    await new Promise((resolve) => setTimeout(resolve, 50))
    expect(api.post).toHaveBeenCalledTimes(1)
    expect(JSON.parse(sessionStorage.getItem(key)!)).toEqual({
      date,
      operation: { kind: 'recipient', chat_id: 1, enabled: true, reason: 'Решение пользователя в интерфейсе' },
    })
    view.unmount()
    mount()
    expect(await screen.findByText(/Незавершённая операция/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Назначить получателя: Источник' })).toBeDisabled()
    expect(api.post).toHaveBeenCalledTimes(1)
  })
})

describe('transfer preparation', () => {
  const key = 'trading-prepare-v1:a:u'
  const task = { id: 11, term_id: 1, company: 'Компания', status: 'pending', version: 'task-v1' }
  const mount = () =>
    render(<TransferPreparation owner="a:u" date={date} chatId={7} tasks={[task]} refreshQueue={async () => true} />)
  beforeEach(() => {
    api.get.mockResolvedValue({ data: { history: [], sends: [] } })
  })
  test('a double click on prepare sends one request; a lost response leaves an unknown block and no retry', async () => {
    api.post.mockRejectedValue(lost)
    const view = mount()
    await userEvent.click(screen.getByRole('checkbox', { name: 'Компания' }))
    await userEvent.dblClick(screen.getByRole('button', { name: 'Подготовить блок' }))
    await screen.findByText(/Результат подготовки не подтверждён/)
    await new Promise((resolve) => setTimeout(resolve, 50))
    expect(api.post).toHaveBeenCalledTimes(1)
    expect(JSON.parse(sessionStorage.getItem(key)!)).toEqual({
      payload: { chat_id: 7, date, task_ids: [11], versions: { 11: 'task-v1' } },
      blockId: null,
    })
    view.unmount()
    mount()
    expect(screen.getByText(/Идентификатор неизвестен; блок мог быть создан/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Подготовить блок' })).not.toBeInTheDocument()
    expect(api.post).toHaveBeenCalledTimes(1)
  })
})

describe('transfer history correction', () => {
  const key = 'trading-correction-v1:a:u'
  const send = {
    id: 5,
    block_id: 9,
    term_id: 1,
    document_id: null,
    actual_text: null,
    actual_time: null,
    recorded_at: date,
    corrections: [],
  }
  beforeEach(() => {
    api.get.mockResolvedValue({ data: { sends: [send] } })
  })
  test('a double click saves once; a lost response is not retried and the draft survives until the attempt is closed', async () => {
    api.post.mockRejectedValue(lost)
    const view = render(<TransferHistory owner="a:u" />)
    await userEvent.click(screen.getByRole('button', { name: 'Открыть историю' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Исправить запись № 5' }))
    await userEvent.type(screen.getByLabelText('Причина исправления'), 'Ошибка')
    expect(JSON.parse(sessionStorage.getItem(`${key}:draft:5`)!)).toEqual({ reason: 'Ошибка', cancels: false })
    await userEvent.dblClick(screen.getByRole('button', { name: 'Сохранить исправление' }))
    await screen.findByText(/Результат исправления не подтверждён/)
    await new Promise((resolve) => setTimeout(resolve, 50))
    expect(api.post).toHaveBeenCalledTimes(1)
    expect(JSON.parse(sessionStorage.getItem(key)!)).toEqual({
      sendId: 5,
      reason: 'Ошибка',
      cancels: false,
      before: [],
      correctionId: null,
    })
    view.unmount()
    render(<TransferHistory owner="a:u" />)
    expect(screen.getByText(/Исход неизвестен/)).toBeInTheDocument()
    expect(api.post).toHaveBeenCalledTimes(1)
  })
})

describe('card editor 409', () => {
  const card = {
    ...item,
    term_id: 1,
    client_fields: { subject: 'Прежнее' },
    version: 'v1',
    public_text: { revision: 5 },
    client_comment: { revision: 6 },
    operator_review: { revision: null },
  }
  const mount = () =>
    render(
      <QueryClientProvider client={createPortalQueryClient()}>
        <CardEditor card={card} onSaved={vi.fn()} />
      </QueryClientProvider>,
    )
  beforeEach(() => {
    api.get.mockImplementation((url: string) =>
      Promise.resolve({
        data: url.includes('vat-options')
          ? { values: ['не указан'] }
          : url.includes('product-groups')
            ? { groups: [] }
            : { results: [] },
      }),
    )
  })
  test('a 409 stores the input as a blocked draft that is still there after reload and sends no second request', async () => {
    api.post.mockRejectedValueOnce({ status: 409 })
    const view = mount()
    await userEvent.clear(screen.getByLabelText('Назначение'))
    await userEvent.type(screen.getByLabelText('Назначение'), 'Новое')
    await userEvent.click(screen.getByRole('button', { name: 'Сохранить поля' }))
    expect(await screen.findByText(/Сохранение отклонено или данные изменились/)).toBeInTheDocument()
    const key = 'trading-card-draft-v1:a:u:2026-11-20:1'
    expect(JSON.parse(sessionStorage.getItem(key)!)).toMatchObject({ blocked: true, fields: { subject: 'Новое' } })
    view.unmount()
    mount()
    expect(screen.getByLabelText('Назначение')).toHaveValue('Новое')
    expect(screen.getByRole('button', { name: 'Сохранить поля' })).toBeDisabled()
    expect(api.post).toHaveBeenCalledTimes(1)
    expect(screen.getByLabelText('Назначение')).toBeDisabled()
  })
})
