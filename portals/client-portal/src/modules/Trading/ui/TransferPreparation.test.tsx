import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { SourcePreview, TransferPreparation } from './TransferPreparation'
const api = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }))
vi.mock('@/core/api/apiClient', () => ({ apiClient: api }))
const date = '2026-11-20'
const owner = 'a:u'
const key = `trading-prepare-v1:${owner}`
const task = { id: 11, term_id: 1, company: 'Компания', status: 'pending', version: 'task-v1' }
const card = {
  term_id: 1,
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
  public_text: { revision: 5, stale: false },
  client_comment: { revision: 6 },
}
const block = {
  id: 9,
  chat_id: 7,
  date,
  version: 'block-v1',
  stale: false,
  text: 'Текст блока',
  task_ids: [11],
  items: [{ id: 11, version: 'task-v1' }],
  documents: [{ id: 2, name: 'Документ.pdf' }],
  warnings: [],
}
const preview = { text: 'Текст', term_ids: [1], warnings: [] }
const refreshQueue = vi.fn(async () => true)
function mount(tasks: unknown[] = [task], o = owner) {
  return render(<TransferPreparation owner={o} date={date} chatId={7} tasks={tasks} refreshQueue={refreshQueue} />)
}
beforeEach(() => {
  sessionStorage.clear()
  api.get.mockReset()
  api.post.mockReset()
  refreshQueue.mockClear()
  api.get.mockImplementation((url: string) =>
    Promise.resolve({
      data: url.endsWith('/search') ? { results: [card] } : url.endsWith('/tasks') ? { tasks: [task] } : block,
    }),
  )
  Object.defineProperty(navigator, 'clipboard', {
    configurable: true,
    value: { writeText: vi.fn().mockResolvedValue(undefined) },
  })
})
test('creates block with exact versions and verifies before copying', async () => {
  api.post.mockResolvedValue({
    data: { id: 9, version: 'block-v1', text: 'Текст блока', task_ids: [11], stale: false, warnings: [] },
  })
  mount()
  await userEvent.click(screen.getByRole('checkbox', { name: 'Компания' }))
  await userEvent.click(screen.getByRole('button', { name: 'Подготовить блок' }))
  await waitFor(() =>
    expect(api.post).toHaveBeenCalledWith(
      '/api/client/v1/trading/blocks',
      { chat_id: 7, date, task_ids: [11], versions: { 11: 'task-v1' } },
      { skipAuthRefresh: true },
    ),
  )
  expect(JSON.parse(sessionStorage.getItem(key)!).blockId).toBe(9)
  await userEvent.click(screen.getByRole('button', { name: 'Проверить блок' }))
  expect(await screen.findByDisplayValue('Текст блока')).toBeInTheDocument()
  expect(screen.getByText(/Документ.pdf/)).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Перепроверить и скопировать блок' }))
  await waitFor(() => expect(navigator.clipboard.writeText).toHaveBeenCalledWith('Текст блока'))
  expect(api.get.mock.calls.filter(([url]) => url.endsWith('/blocks/9'))).toHaveLength(2)
  expect(screen.getByText(/Это не отправка/)).toBeInTheDocument()
})
test('unknown block outcome requires explicit acknowledgement and refreshed new selection', async () => {
  api.post.mockRejectedValueOnce({ kind: 'network' }).mockResolvedValueOnce({
    data: { id: 9, version: 'block-v1', text: 'Текст блока', task_ids: [11], stale: false, warnings: [] },
  })
  const view = mount()
  await userEvent.click(screen.getByRole('checkbox', { name: 'Компания' }))
  await userEvent.click(screen.getByRole('button', { name: 'Подготовить блок' }))
  await screen.findByText(/Результат подготовки не подтверждён/)
  view.unmount()
  mount()
  expect(screen.getByText(/Идентификатор неизвестен/)).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Признать неизвестный исход и завершить попытку' }))
  expect(api.post).toHaveBeenCalledTimes(1)
  expect(sessionStorage.getItem(`${key}:unresolved`)).toContain('task-v1')
  expect(screen.queryByRole('checkbox', { name: 'Компания' })).not.toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Обновить очередь для подготовки' }))
  await screen.findByRole('checkbox', { name: 'Компания' })
  expect(refreshQueue).toHaveBeenCalledTimes(1)
  await userEvent.click(screen.getByRole('checkbox', { name: 'Компания' }))
  await userEvent.click(screen.getByRole('button', { name: 'Подготовить блок' }))
  await waitFor(() => expect(api.post).toHaveBeenCalledTimes(2))
})
test('unknown snapshot isolated by owner; incorrect manual block cannot unlock', async () => {
  sessionStorage.setItem(
    key,
    JSON.stringify({ payload: { chat_id: 7, date, task_ids: [11], versions: { 11: 'task-v1' } }, blockId: null }),
  )
  api.get.mockResolvedValue({ data: { ...block, chat_id: 8 } })
  const view = mount()
  await userEvent.type(screen.getByLabelText('Известный идентификатор блока'), '9')
  await userEvent.click(screen.getByRole('button', { name: 'Проверить блок' }))
  expect(await screen.findByText(/Не удалось подтвердить блок/)).toBeInTheDocument()
  expect(JSON.parse(sessionStorage.getItem(key)!).blockId).toBe(9)
  expect(screen.queryByRole('button', { name: 'Закрыть проверенный блок' })).not.toBeInTheDocument()
  view.unmount()
  mount([task], 'b:v')
  expect(screen.queryByText(/Блок № 9/)).not.toBeInTheDocument()
})
test('stale or changed block cannot be copied', async () => {
  sessionStorage.setItem(
    key,
    JSON.stringify({ payload: { chat_id: 7, date, task_ids: [11], versions: { 11: 'task-v1' } }, blockId: 9 }),
  )
  api.get.mockResolvedValueOnce({ data: block }).mockResolvedValueOnce({ data: { ...block, stale: true } })
  mount()
  await userEvent.click(screen.getByRole('button', { name: 'Проверить блок' }))
  await screen.findByDisplayValue('Текст блока')
  await userEvent.click(screen.getByRole('button', { name: 'Перепроверить и скопировать блок' }))
  expect(await screen.findByText(/Блок изменился или устарел/)).toBeInTheDocument()
  expect(navigator.clipboard.writeText).not.toHaveBeenCalled()
})
test('changed selected task version requires explicit reselection', async () => {
  const view = mount()
  await userEvent.click(screen.getByRole('checkbox', { name: 'Компания' }))
  view.rerender(
    <TransferPreparation
      owner={owner}
      date={date}
      chatId={7}
      tasks={[{ ...task, version: 'v2' }]}
      refreshQueue={refreshQueue}
    />,
  )
  expect(screen.getByText(/Выбранные задачи изменились/)).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Подготовить блок' })).toBeDisabled()
})
test('common preview uses saved card revisions, rechecks before copying and preserves edited text on remount', async () => {
  api.post.mockResolvedValue({ data: preview })
  const view = render(<SourcePreview owner={owner} date={date} cards={[card]} />)
  await userEvent.click(screen.getByRole('checkbox', { name: 'Компания' }))
  await userEvent.click(screen.getByRole('button', { name: 'Общий предпросмотр без получателя' }))
  const input = await screen.findByLabelText('Общий текст')
  expect(api.post).toHaveBeenCalledWith('/api/client/v1/trading/common-preview', {
    date,
    term_ids: [1],
    versions: { 1: 'card-v1' },
    revisions: { 1: 5 },
    comment_revisions: { 1: 6 },
  })
  await userEvent.type(input, ' изменён')
  await userEvent.click(screen.getByRole('button', { name: 'Перепроверить и скопировать общий текст' }))
  await waitFor(() => expect(navigator.clipboard.writeText).toHaveBeenCalledWith('Текст изменён'))
  view.unmount()
  render(<SourcePreview owner={owner} date={date} cards={[card]} />)
  await userEvent.click(screen.getByRole('button', { name: 'Открыть сохранённый черновик' }))
  expect(screen.getByLabelText('Общий текст')).toHaveValue('Текст изменён')
  expect(screen.getByText(/актуальность не проверена/)).toBeInTheDocument()
})

test('queue common preview checks revisions and does not copy after server changes', async () => {
  api.post.mockResolvedValueOnce({ data: preview }).mockResolvedValueOnce({ data: { ...preview, text: 'Изменено' } })
  mount()
  await userEvent.click(screen.getByRole('checkbox', { name: 'Компания' }))
  await userEvent.click(screen.getByRole('button', { name: 'Общий предпросмотр' }))
  expect(await screen.findByLabelText('Текст предпросмотра')).toHaveValue('Текст')
  await userEvent.click(screen.getByRole('button', { name: 'Перепроверить и скопировать' }))
  expect(await screen.findByText(/Данные предпросмотра изменились/)).toBeInTheDocument()
  expect(navigator.clipboard.writeText).not.toHaveBeenCalled()
  expect(screen.getByLabelText('Текст предпросмотра')).toHaveValue('Текст')
})
test('block verification fails closed for stale data and error', async () => {
  sessionStorage.setItem(
    key,
    JSON.stringify({ payload: { chat_id: 7, date, task_ids: [11], versions: { 11: 'task-v1' } }, blockId: 9 }),
  )
  api.get.mockResolvedValueOnce({ data: { ...block, stale: true } }).mockRejectedValueOnce({ status: 500 })
  mount()
  await userEvent.click(screen.getByRole('button', { name: 'Проверить блок' }))
  expect(await screen.findByText(/Блок устарел/)).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Перепроверить и скопировать блок' })).toBeDisabled()
  await userEvent.click(screen.getByRole('button', { name: 'Проверить блок' }))
  expect(await screen.findByText(/Не удалось подтвердить блок/)).toBeInTheDocument()
  expect(screen.queryByLabelText('Текст блока')).not.toBeInTheDocument()
})
test('common preview rejects stale card and preserves prior draft when regenerated', async () => {
  sessionStorage.setItem(`trading-common-text-v1:${owner}`, 'Мой текст')
  api.get
    .mockResolvedValueOnce({ data: { results: [{ ...card, public_text: { revision: 5, stale: true } }] } })
    .mockResolvedValue({ data: { results: [card] } })
  api.post.mockResolvedValue({ data: preview })
  render(<SourcePreview owner={owner} date={date} cards={[card]} />)
  await userEvent.click(screen.getByRole('checkbox', { name: 'Компания' }))
  await userEvent.click(screen.getByRole('button', { name: 'Общий предпросмотр без получателя' }))
  expect(await screen.findByText(/Не удалось подготовить или перепроверить/)).toBeInTheDocument()
  expect(api.post).not.toHaveBeenCalled()
  await userEvent.click(screen.getByRole('button', { name: 'Общий предпросмотр без получателя' }))
  await waitFor(() => expect(api.post).toHaveBeenCalled())
  expect(screen.getByLabelText('Общий текст')).toHaveValue('Текст')
  expect(screen.getByLabelText('Другой сохранённый текст')).toHaveValue('Мой текст')
})
test('empty, corrupt and mismatched selection cannot cause a POST', async () => {
  sessionStorage.setItem(key, '{')
  const view = mount()
  expect(screen.getByText(/Снимок попытки повреждён/)).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Проверить блок' })).toBeDisabled()
  view.unmount()
  sessionStorage.clear()
  mount([{ ...task, status: 'review' }])
  expect(screen.getByRole('button', { name: 'Подготовить блок' })).toBeDisabled()
  expect(api.post).not.toHaveBeenCalled()
})
test('explicit release keeps snapshot and failed refresh blocks new attempt', async () => {
  sessionStorage.setItem(
    key,
    JSON.stringify({ payload: { chat_id: 7, date, task_ids: [11], versions: { 11: 'task-v1' } }, blockId: null }),
  )
  refreshQueue.mockResolvedValueOnce(false)
  mount()
  await userEvent.click(screen.getByRole('button', { name: 'Признать неизвестный исход и завершить попытку' }))
  await userEvent.click(screen.getByRole('button', { name: 'Обновить очередь для подготовки' }))
  expect(await screen.findByText('Не удалось обновить очередь.')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Подготовить блок' })).not.toBeInTheDocument()
  expect(sessionStorage.getItem(`${key}:unresolved`)).toContain('task-v1')
})
test('source preview does not show stale async response after date switch', async () => {
  let finish!: (value: unknown) => void
  api.get.mockImplementation(
    () =>
      new Promise((resolve) => {
        finish = resolve
      }),
  )
  const view = render(<SourcePreview owner={owner} date={date} cards={[card]} />)
  await userEvent.click(screen.getByRole('checkbox', { name: 'Компания' }))
  await userEvent.click(screen.getByRole('button', { name: 'Общий предпросмотр без получателя' }))
  view.rerender(<SourcePreview owner={owner} date="2026-11-21" cards={[]} />)
  finish({ data: { results: [card] } })
  await waitFor(() =>
    expect(screen.queryByRole('button', { name: 'Перепроверить и скопировать общий текст' })).not.toBeInTheDocument(),
  )
  expect(api.post).not.toHaveBeenCalled()
})

test('a different selection shows new server text while preserving earlier edited draft separately', async () => {
  const second = { ...card, term_id: 2, company: 'Другая', version: 'card-v2' }
  api.get.mockImplementation(() => Promise.resolve({ data: { results: [card, second] } }))
  api.post
    .mockResolvedValueOnce({ data: preview })
    .mockResolvedValueOnce({ data: { ...preview, text: 'Новый текст', term_ids: [2] } })
  render(<SourcePreview owner={owner} date={date} cards={[card, second]} />)
  await userEvent.click(screen.getByRole('checkbox', { name: 'Компания' }))
  await userEvent.click(screen.getByRole('button', { name: 'Общий предпросмотр без получателя' }))
  await userEvent.type(await screen.findByLabelText('Общий текст'), ' правка')
  await userEvent.click(screen.getByRole('button', { name: 'Закрыть окно' }))
  await userEvent.click(screen.getByRole('checkbox', { name: 'Компания' }))
  await userEvent.click(screen.getByRole('checkbox', { name: 'Другая' }))
  await userEvent.click(screen.getByRole('button', { name: 'Общий предпросмотр без получателя' }))
  await waitFor(() => expect(screen.getByLabelText('Общий текст')).toHaveValue('Новый текст'))
  expect(screen.getByLabelText('Другой сохранённый текст')).toHaveValue('Текст правка')
})
test('changed revision blocks source preview even when card version is unchanged', async () => {
  api.get.mockResolvedValue({ data: { results: [{ ...card, client_comment: { revision: 9 } }] } })
  render(<SourcePreview owner={owner} date={date} cards={[card]} />)
  await userEvent.click(screen.getByRole('checkbox', { name: 'Компания' }))
  await userEvent.click(screen.getByRole('button', { name: 'Общий предпросмотр без получателя' }))
  expect(await screen.findByText(/Не удалось подготовить или перепроверить/)).toBeInTheDocument()
  expect(api.post).not.toHaveBeenCalled()
})
test('failed source recheck hides copy and keeps editable draft', async () => {
  api.post.mockResolvedValueOnce({ data: preview }).mockRejectedValueOnce({ status: 409 })
  render(<SourcePreview owner={owner} date={date} cards={[card]} />)
  await userEvent.click(screen.getByRole('checkbox', { name: 'Компания' }))
  await userEvent.click(screen.getByRole('button', { name: 'Общий предпросмотр без получателя' }))
  await userEvent.type(await screen.findByLabelText('Общий текст'), ' правка')
  await userEvent.click(screen.getByRole('button', { name: 'Перепроверить и скопировать общий текст' }))
  expect(await screen.findByText(/ваш ввод сохранён/)).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Перепроверить и скопировать общий текст' })).toBeDisabled()
  expect(screen.getByLabelText('Общий текст')).toHaveValue('Текст правка')
  expect(navigator.clipboard.writeText).not.toHaveBeenCalled()
})
test('known block survives unmount after POST and must still be checked', async () => {
  let finish!: (value: unknown) => void
  api.post.mockImplementation(
    () =>
      new Promise((resolve) => {
        finish = resolve
      }),
  )
  const view = mount()
  await userEvent.click(screen.getByRole('checkbox', { name: 'Компания' }))
  await userEvent.click(screen.getByRole('button', { name: 'Подготовить блок' }))
  view.unmount()
  finish({ data: { id: 9, version: 'block-v1', text: 'Текст блока', task_ids: [11], stale: false, warnings: [] } })
  await waitFor(() => expect(JSON.parse(sessionStorage.getItem(key)!).blockId).toBe(9))
  mount()
  expect(screen.getByText(/Блок № 9/)).toBeInTheDocument()
  expect(screen.queryByLabelText('Текст блока')).not.toBeInTheDocument()
})
test('block close only clears checked state and does not mark send', async () => {
  sessionStorage.setItem(
    key,
    JSON.stringify({ payload: { chat_id: 7, date, task_ids: [11], versions: { 11: 'task-v1' } }, blockId: 9 }),
  )
  mount()
  await userEvent.click(screen.getByRole('button', { name: 'Проверить блок' }))
  await screen.findByLabelText('Текст блока')
  await userEvent.click(screen.getByRole('button', { name: 'Закрыть проверенный блок' }))
  expect(sessionStorage.getItem(key)).toBeNull()
  expect(screen.getByText(/Подготовка не означает отправку/)).toBeInTheDocument()
  expect(api.post).not.toHaveBeenCalled()
})
test('manual block id can be corrected after mismatched result', async () => {
  sessionStorage.setItem(
    key,
    JSON.stringify({ payload: { chat_id: 7, date, task_ids: [11], versions: { 11: 'task-v1' } }, blockId: null }),
  )
  api.get.mockResolvedValueOnce({ data: { ...block, id: 8, chat_id: 8 } }).mockResolvedValueOnce({ data: block })
  mount()
  const input = screen.getByLabelText('Известный идентификатор блока')
  await userEvent.type(input, '8')
  await userEvent.click(screen.getByRole('button', { name: 'Проверить блок' }))
  await screen.findByText(/Не удалось подтвердить блок/)
  await userEvent.clear(input)
  await userEvent.type(input, '9')
  await userEvent.click(screen.getByRole('button', { name: 'Проверить блок' }))
  expect(await screen.findByLabelText('Текст блока')).toBeInTheDocument()
})

test('failed manual id still allows explicit abandonment without a POST', async () => {
  sessionStorage.setItem(
    key,
    JSON.stringify({ payload: { chat_id: 7, date, task_ids: [11], versions: { 11: 'task-v1' } }, blockId: null }),
  )
  api.get.mockRejectedValue({ status: 409 })
  mount()
  await userEvent.type(screen.getByLabelText('Известный идентификатор блока'), '88')
  await userEvent.click(screen.getByRole('button', { name: 'Проверить блок' }))
  await screen.findByText(/Не удалось подтвердить блок/)
  await userEvent.click(screen.getByRole('button', { name: 'Признать неизвестный исход и завершить попытку' }))
  expect(api.post).not.toHaveBeenCalled()
  expect(sessionStorage.getItem(`${key}:unresolved`)).toContain('88')
})
test('copy request cannot reach clipboard after component unmount', async () => {
  sessionStorage.setItem(
    key,
    JSON.stringify({ payload: { chat_id: 7, date, task_ids: [11], versions: { 11: 'task-v1' } }, blockId: 9 }),
  )
  let finish!: (value: unknown) => void
  api.get.mockResolvedValueOnce({ data: block }).mockImplementationOnce(
    () =>
      new Promise((resolve) => {
        finish = resolve
      }),
  )
  const view = mount()
  await userEvent.click(screen.getByRole('button', { name: 'Проверить блок' }))
  await screen.findByLabelText('Текст блока')
  await userEvent.click(screen.getByRole('button', { name: 'Перепроверить и скопировать блок' }))
  view.unmount()
  finish({ data: block })
  await waitFor(() => expect(api.get).toHaveBeenCalledTimes(2))
  expect(navigator.clipboard.writeText).not.toHaveBeenCalled()
})

test('queue preview rechecks task and detects changed version', async () => {
  api.get.mockImplementation((url: string) =>
    Promise.resolve({
      data: url.endsWith('/tasks') ? { tasks: [{ ...task, version: 'changed' }] } : { results: [card] },
    }),
  )
  mount()
  await userEvent.click(screen.getByRole('checkbox', { name: 'Компания' }))
  await userEvent.click(screen.getByRole('button', { name: 'Общий предпросмотр' }))
  expect(await screen.findByText(/Не удалось подготовить или перепроверить/)).toBeInTheDocument()
  expect(api.post).not.toHaveBeenCalled()
})
test('queue common preview revalidates and copies, retaining text on same selection', async () => {
  api.post.mockResolvedValue({ data: preview })
  mount()
  await userEvent.click(screen.getByRole('checkbox', { name: 'Компания' }))
  await userEvent.click(screen.getByRole('button', { name: 'Общий предпросмотр' }))
  await userEvent.type(await screen.findByLabelText('Текст предпросмотра'), ' правка')
  await userEvent.click(screen.getByRole('button', { name: 'Перепроверить и скопировать' }))
  await waitFor(() => expect(navigator.clipboard.writeText).toHaveBeenCalledWith('Текст правка'))
  await userEvent.click(screen.getByRole('button', { name: 'Общий предпросмотр' }))
  await waitFor(() => expect(screen.getByLabelText('Текст предпросмотра')).toHaveValue('Текст правка'))
})
test('queue common recheck error preserves draft and hides unchecked preview', async () => {
  api.post.mockResolvedValueOnce({ data: preview }).mockRejectedValueOnce({ status: 409 })
  mount()
  await userEvent.click(screen.getByRole('checkbox', { name: 'Компания' }))
  await userEvent.click(screen.getByRole('button', { name: 'Общий предпросмотр' }))
  await screen.findByLabelText('Текст предпросмотра')
  await userEvent.click(screen.getByRole('button', { name: 'Перепроверить и скопировать' }))
  expect(await screen.findByText(/Не удалось подготовить или перепроверить/)).toBeInTheDocument()
  expect(screen.getByLabelText('Сохранённый черновик')).toHaveValue('Текст')
  await userEvent.click(screen.getByRole('button', { name: 'Удалить черновик текста' }))
  expect(screen.queryByLabelText('Сохранённый черновик')).not.toBeInTheDocument()
})
test('unavailable clipboard and failed block reread do not claim success', async () => {
  sessionStorage.setItem(
    key,
    JSON.stringify({ payload: { chat_id: 7, date, task_ids: [11], versions: { 11: 'task-v1' } }, blockId: 9 }),
  )
  api.get
    .mockResolvedValueOnce({ data: { ...block, documents: [] } })
    .mockResolvedValueOnce({ data: block })
    .mockRejectedValueOnce({ status: 500 })
  vi.mocked(navigator.clipboard.writeText).mockRejectedValue(new Error('denied'))
  mount()
  await userEvent.click(screen.getByRole('button', { name: 'Проверить блок' }))
  await screen.findByLabelText('Текст блока')
  expect(screen.getByText(/нет подтверждённых файлов/)).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Перепроверить и скопировать блок' }))
  expect(await screen.findByText(/Не удалось скопировать автоматически/)).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Перепроверить и скопировать блок' }))
  expect(await screen.findByText(/Не удалось перепроверить блок/)).toBeInTheDocument()
  expect(screen.queryByLabelText('Текст блока')).not.toBeInTheDocument()
})
test('invalid ID and malformed creation response stay blocked', async () => {
  api.post.mockResolvedValue({ data: { id: 9, version: 'v', text: 'x', task_ids: [99], stale: false, warnings: [] } })
  mount()
  await userEvent.click(screen.getByRole('checkbox', { name: 'Компания' }))
  await userEvent.click(screen.getByRole('button', { name: 'Подготовить блок' }))
  await screen.findByText(/Результат подготовки не подтверждён/)
  await userEvent.click(screen.getByRole('button', { name: 'Проверить блок' }))
  expect(screen.getByText(/Укажите известный идентификатор блока/)).toBeInTheDocument()
  expect(JSON.parse(sessionStorage.getItem(key)!).blockId).toBeNull()
})
test('source copy changed response preserves saved text and hides copy control', async () => {
  api.post
    .mockResolvedValueOnce({ data: preview })
    .mockResolvedValueOnce({ data: { ...preview, warnings: [{ term_id: 1, reason: 'предупреждение' }] } })
  render(<SourcePreview owner={owner} date={date} cards={[card]} />)
  await userEvent.click(screen.getByRole('checkbox', { name: 'Компания' }))
  await userEvent.click(screen.getByRole('button', { name: 'Общий предпросмотр без получателя' }))
  await screen.findByLabelText('Общий текст')
  await userEvent.click(screen.getByRole('button', { name: 'Перепроверить и скопировать общий текст' }))
  expect(await screen.findByText(/Данные изменились/)).toBeInTheDocument()
  expect(screen.getByLabelText('Общий текст')).toHaveValue('Текст')
  expect(navigator.clipboard.writeText).not.toHaveBeenCalled()
})

test.each(['source', 'queue'])('text editing is disabled during delayed %s recheck', async (mode) => {
  let finish!: (value: unknown) => void
  api.post.mockResolvedValueOnce({ data: preview }).mockImplementationOnce(
    () =>
      new Promise((resolve) => {
        finish = resolve
      }),
  )
  if (mode === 'source') render(<SourcePreview owner={owner} date={date} cards={[card]} />)
  else mount()
  await userEvent.click(screen.getByRole('checkbox', { name: 'Компания' }))
  await userEvent.click(
    screen.getByRole('button', {
      name: mode === 'source' ? 'Общий предпросмотр без получателя' : 'Общий предпросмотр',
    }),
  )
  const input = await screen.findByLabelText(mode === 'source' ? 'Общий текст' : 'Текст предпросмотра')
  await userEvent.click(
    screen.getByRole('button', {
      name: mode === 'source' ? 'Перепроверить и скопировать общий текст' : 'Перепроверить и скопировать',
    }),
  )
  await waitFor(() => expect(input).toBeDisabled())
  finish({ data: preview })
  await waitFor(() => expect(navigator.clipboard.writeText).toHaveBeenCalledWith('Текст'))
  expect(input).toBeEnabled()
})

test('old block verification response cannot display after changing recipient/date', async () => {
  sessionStorage.setItem(
    key,
    JSON.stringify({ payload: { chat_id: 7, date, task_ids: [11], versions: { 11: 'task-v1' } }, blockId: 9 }),
  )
  let finish!: (value: unknown) => void
  api.get.mockImplementation(
    () =>
      new Promise((resolve) => {
        finish = resolve
      }),
  )
  const view = mount()
  await userEvent.click(screen.getByRole('button', { name: 'Проверить блок' }))
  view.rerender(
    <TransferPreparation owner={owner} date="2026-11-21" chatId={8} tasks={[]} refreshQueue={refreshQueue} />,
  )
  finish({ data: block })
  await waitFor(() => expect(screen.queryByLabelText('Текст блока')).not.toBeInTheDocument())
  expect(sessionStorage.getItem(key)).not.toBeNull()
})

test('in-flight confirmation prevents closing prepared block until result is acknowledged', async () => {
  sessionStorage.setItem(
    key,
    JSON.stringify({ payload: { chat_id: 7, date, task_ids: [11], versions: { 11: 'task-v1' } }, blockId: 9 }),
  )
  const full = { ...block, items: [{ id: 11, version: 'task-v1', company: 'Компания' }], document_candidates: [] }
  api.get.mockResolvedValue({ data: full })
  let finish!: (value: unknown) => void
  api.post.mockImplementation(
    () =>
      new Promise((resolve) => {
        finish = resolve
      }),
  )
  mount()
  await userEvent.click(screen.getByRole('button', { name: 'Проверить блок' }))
  await screen.findByRole('button', { name: 'Записать факт передачи' })
  await userEvent.click(screen.getByRole('button', { name: 'Записать факт передачи' }))
  expect(screen.getByRole('button', { name: 'Закрыть проверенный блок' })).toBeDisabled()
  finish({ data: { id: 100, send_ids: [100], warning: null } })
  await screen.findByText(/Записаны факты/)
  expect(screen.getByRole('button', { name: 'Закрыть проверенный блок' })).toBeDisabled()
  await userEvent.click(screen.getByRole('button', { name: 'Закрыть результат записи' }))
  await waitFor(() => expect(screen.getByRole('button', { name: 'Закрыть проверенный блок' })).toBeEnabled())
})

test('common text opens as a dialog, closes with Escape and preserves its edited draft', async () => {
  api.post.mockResolvedValue({ data: preview })
  render(<SourcePreview owner={owner} date={date} cards={[card]} />)
  const open = screen.getByRole('button', { name: 'Общий предпросмотр без получателя' })
  expect(open).toBeDisabled()
  await userEvent.click(screen.getByRole('checkbox', { name: 'Компания' }))
  await userEvent.click(open)
  expect(await screen.findByRole('dialog', { name: 'Текст для отправки' })).toBeInTheDocument()
  await userEvent.type(screen.getByLabelText('Общий текст'), ' поправка')
  await userEvent.keyboard('{Escape}')
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  expect(open).toHaveFocus()
  await userEvent.click(open)
  expect(await screen.findByLabelText('Общий текст')).toHaveValue('Текст поправка')
})

test('leaving the source view during copy cannot put stale text on the clipboard', async () => {
  let finish!: (value: unknown) => void
  api.post.mockResolvedValueOnce({ data: preview }).mockImplementationOnce(
    () =>
      new Promise((resolve) => {
        finish = resolve
      }),
  )
  const view = render(<SourcePreview owner={owner} date={date} cards={[card]} active />)
  await userEvent.click(screen.getByRole('checkbox', { name: 'Компания' }))
  await userEvent.click(screen.getByRole('button', { name: 'Общий предпросмотр без получателя' }))
  await screen.findByRole('dialog', { name: 'Текст для отправки' })
  await userEvent.click(screen.getByRole('button', { name: 'Перепроверить и скопировать общий текст' }))
  view.rerender(<SourcePreview owner={owner} date={date} cards={[card]} active={false} />)
  finish({ data: preview })
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  expect(navigator.clipboard.writeText).not.toHaveBeenCalled()
})

test('dialog initially focuses the editor, traps tab and restores the trigger after close', async () => {
  api.post.mockResolvedValue({ data: preview })
  render(<SourcePreview owner={owner} date={date} cards={[card]} />)
  await userEvent.click(screen.getByRole('checkbox', { name: 'Компания' }))
  const open = screen.getByRole('button', { name: 'Общий предпросмотр без получателя' })
  await userEvent.click(open)
  const input = await screen.findByLabelText('Общий текст')
  await waitFor(() => expect(input).toHaveFocus())
  const closeIcon = screen.getByRole('button', { name: 'Закрыть окно' })
  closeIcon.focus()
  await userEvent.tab({ shift: true })
  expect(screen.getByRole('button', { name: 'Перепроверить и скопировать общий текст' })).toHaveFocus()
  await userEvent.keyboard('{Escape}')
  expect(open).toHaveFocus()
})

test('finishing the confirmation snapshot makes the prepared block closable again', async () => {
  sessionStorage.setItem(
    key,
    JSON.stringify({ payload: { chat_id: 7, date, task_ids: [11], versions: { 11: 'task-v1' } }, blockId: 9 }),
  )
  const full = { ...block, items: [{ id: 11, version: 'task-v1', company: 'Компания' }], document_candidates: [] }
  api.get.mockImplementation((url: string) =>
    Promise.resolve({ data: url.endsWith('/history') ? { sends: [] } : full }),
  )
  api.post.mockRejectedValue({ status: 409 })
  mount()
  await userEvent.click(screen.getByRole('button', { name: 'Проверить блок' }))
  await userEvent.click(await screen.findByRole('button', { name: 'Записать факт передачи' }))
  await screen.findByText(/Запись отклонена/)
  expect(screen.getByRole('button', { name: 'Закрыть проверенный блок' })).toBeDisabled()
  await userEvent.click(screen.getByRole('button', { name: 'Сверить блок и историю передачи' }))
  await userEvent.click(await screen.findByRole('button', { name: 'Сверил историю и изменить ввод' }))
  expect(screen.getByRole('button', { name: 'Закрыть проверенный блок' })).toBeEnabled()
})
