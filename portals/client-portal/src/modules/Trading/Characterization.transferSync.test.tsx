// Characterization (step 0 of the Trading refactor): what the transfer components show each other inside one tab
// (today this is done with window events; nothing here names them).
//   - Two histories of the SAME owner see each other's correction attempt: start, answer and its closing.
//   - The repeat confirmation inside the history and the prepared-block confirmation of the queue keep different
//     storage keys, because TradingPage passes `trading-create-draft-v2:OWNER` to the history and the queue uses
//     OWNER. They therefore do NOT see each other's attempt. The separation is intentional: a repeated send from the
//     history is registered separately and keeps its own snapshot instead of replacing the first event of the queue
//     (ТЗ-ЛОКАЛЬНЫЙ-ВЕБ §14.1); it is pinned on purpose.
import { act, render, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { TransferHistory } from './ui/TransferHistory'
import { TransferPreparation } from './ui/TransferPreparation'

const api = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }))
vi.mock('@/core/api/apiClient', () => ({ apiClient: api }))

const date = '2026-11-20'
const owner = 'a:u'
const pageOwner = 'trading-create-draft-v2:a:u'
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
const block = {
  id: 9,
  version: 'block-v1',
  chat_id: 7,
  date,
  stale: false,
  text: 'Текст блока',
  task_ids: [11],
  items: [{ id: 11, version: 'task-v1', company: 'Компания' }],
  documents: [],
  document_candidates: [],
  warnings: [],
}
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
  api.get.mockReset()
  api.post.mockReset()
  api.get.mockImplementation((url: string) =>
    Promise.resolve({ data: url.endsWith('/history') ? { sends: [send] } : block }),
  )
})

describe('two histories of the same owner', () => {
  const correctionKey = `trading-correction-v1:${owner}`
  async function mountBoth() {
    const first = render(<TransferHistory owner={owner} />)
    const second = render(<TransferHistory owner={owner} />)
    const a = within(first.container)
    const b = within(second.container)
    await userEvent.click(a.getByRole('button', { name: 'Открыть историю' }))
    await userEvent.click(b.getByRole('button', { name: 'Открыть историю' }))
    await a.findByRole('button', { name: 'Исправить запись № 5' })
    await b.findByRole('button', { name: 'Исправить запись № 5' })
    return { a, b }
  }

  test('a correction started in one history locks the other; the answer and the closing are shown there too', async () => {
    const pending = deferred()
    api.post.mockReturnValueOnce(pending.promise)
    const { a, b } = await mountBoth()
    await userEvent.click(a.getByRole('button', { name: 'Исправить запись № 5' }))
    await userEvent.type(a.getByLabelText('Причина исправления'), 'Ошибка')
    expect(b.queryByText(/Попытка исправления записи/)).not.toBeInTheDocument()
    expect(b.getByRole('button', { name: 'Исправить запись № 5' })).toBeEnabled()
    await userEvent.click(a.getByRole('button', { name: 'Сохранить исправление' }))
    await waitFor(() => expect(api.post).toHaveBeenCalledTimes(1))
    // Started: the second history shows the unknown attempt, cannot start another one and cannot reload meanwhile.
    expect(
      await b.findByText('Попытка исправления записи № 5: Ошибка; факт сохранён. Исход неизвестен или отклонён.'),
    ).toBeInTheDocument()
    expect(b.getByRole('button', { name: 'Исправить запись № 5' })).toBeDisabled()
    expect(b.getByRole('button', { name: 'Обновить историю' })).toBeDisabled()
    // Answered.
    await act(async () => {
      pending.resolve({ data: { correction_id: 3 } })
    })
    expect(
      await b.findByText('Попытка исправления записи № 5: Ошибка; факт сохранён. Ответ: исправление № 3.'),
    ).toBeInTheDocument()
    expect(b.getByRole('button', { name: 'Обновить историю' })).toBeEnabled()
    // The second history reconciles; the first one then drops the attempt as well.
    await userEvent.click(b.getByRole('button', { name: 'Обновить историю' }))
    await userEvent.click(await b.findByRole('button', { name: 'Сверил историю и завершить попытку' }))
    expect(sessionStorage.getItem(correctionKey)).toBeNull()
    await waitFor(() => expect(a.queryByText(/Попытка исправления записи/)).not.toBeInTheDocument())
    expect(a.getByRole('button', { name: 'Исправить запись № 5' })).toBeEnabled()
    expect(api.post).toHaveBeenCalledTimes(1)
  })

  test('a lost answer in one history leaves the unknown attempt visible and locked in the other', async () => {
    api.post.mockRejectedValue(lost)
    const { a, b } = await mountBoth()
    await userEvent.click(a.getByRole('button', { name: 'Исправить запись № 5' }))
    await userEvent.type(a.getByLabelText('Причина исправления'), 'Ошибка')
    await userEvent.click(a.getByRole('button', { name: 'Сохранить исправление' }))
    await a.findByText(/Результат исправления не подтверждён/)
    await act(async () => {})
    expect(
      b.getByText('Попытка исправления записи № 5: Ошибка; факт сохранён. Исход неизвестен или отклонён.'),
    ).toBeInTheDocument()
    expect(b.getByRole('button', { name: 'Исправить запись № 5' })).toBeDisabled()
    expect(api.post).toHaveBeenCalledTimes(1)
  })
})

describe('repeat confirmation in the history and the prepared block of the queue (different owners)', () => {
  const prepareKey = `trading-prepare-v1:${owner}`
  const pageConfirm = `trading-confirm-v1:${pageOwner}:9`
  const queueConfirm = `trading-confirm-v1:${owner}:9`
  beforeEach(() => {
    sessionStorage.setItem(
      prepareKey,
      JSON.stringify({ payload: { chat_id: 7, date, task_ids: [11], versions: { 11: 'task-v1' } }, blockId: 9 }),
    )
  })
  async function mountBoth() {
    const queue = render(
      <TransferPreparation
        owner={owner}
        date={date}
        chatId={7}
        tasks={[]}
        refreshQueue={async () => true}
        showHistory={false}
      />,
    )
    const history = render(<TransferHistory owner={pageOwner} />)
    const q = within(queue.container)
    const h = within(history.container)
    await userEvent.click(q.getByRole('button', { name: 'Проверить блок' }))
    await q.findByRole('button', { name: 'Записать факт передачи' })
    await userEvent.click(h.getByRole('button', { name: 'Открыть историю' }))
    await userEvent.click(await h.findByRole('button', { name: 'Записать повторную передачу блока № 9' }))
    await h.findByRole('button', { name: 'Записать факт передачи' })
    await userEvent.click(h.getByRole('checkbox', { name: 'Компания' }))
    await userEvent.click(h.getByRole('checkbox', { name: /Подтверждаю отдельную повторную/ }))
    return { q, h }
  }

  test('an in-flight repeat confirmation locks only its own history; the queue block stays closable and unwritten', async () => {
    const pending = deferred()
    api.post.mockReturnValueOnce(pending.promise)
    const { q, h } = await mountBoth()
    expect(h.getByRole('button', { name: 'Закрыть повтор' })).toBeEnabled()
    expect(q.getByRole('button', { name: 'Закрыть проверенный блок' })).toBeEnabled()
    await userEvent.click(h.getByRole('button', { name: 'Записать факт передачи' }))
    await waitFor(() => expect(api.post).toHaveBeenCalledTimes(1))
    expect(h.getByRole('button', { name: 'Закрыть повтор' })).toBeDisabled()
    expect(sessionStorage.getItem(pageConfirm)).not.toBeNull()
    expect(sessionStorage.getItem(queueConfirm)).toBeNull()
    expect(q.getByRole('button', { name: 'Закрыть проверенный блок' })).toBeEnabled()
    expect(q.getByRole('button', { name: 'Записать факт передачи' })).toBeEnabled()
    await act(async () => {
      pending.resolve({ data: { id: 40, send_ids: [40], warning: null } })
    })
    expect(await h.findByText(/Записаны факты № 40/)).toBeInTheDocument()
    expect(h.getByRole('button', { name: 'Закрыть повтор' })).toBeDisabled()
    expect(q.queryByText(/Записаны факты/)).not.toBeInTheDocument()
    expect(q.getByRole('button', { name: 'Закрыть проверенный блок' })).toBeEnabled()
    expect(sessionStorage.getItem(queueConfirm)).toBeNull()
  })

  test('a lost repeat confirmation keeps the history repeat locked and does not touch the queue block', async () => {
    api.post.mockRejectedValueOnce(lost)
    const { q, h } = await mountBoth()
    await userEvent.click(h.getByRole('button', { name: 'Записать факт передачи' }))
    await h.findByText(/Результат записи неизвестен/)
    await act(async () => {})
    expect(h.getByRole('button', { name: 'Закрыть повтор' })).toBeDisabled()
    expect(q.getByRole('button', { name: 'Закрыть проверенный блок' })).toBeEnabled()
    expect(q.queryByText(/Результат записи неизвестен/)).not.toBeInTheDocument()
    expect(sessionStorage.getItem(queueConfirm)).toBeNull()
    expect(api.post).toHaveBeenCalledTimes(1)
  })
})

describe('repeat confirmation in the history and the prepared block with the SAME owner', () => {
  const prepareKey = `trading-prepare-v1:${owner}`
  const sharedConfirm = `trading-confirm-v1:${owner}:9`
  test('both confirmations of block 9 share one attempt: the started write locks and closes the other one', async () => {
    sessionStorage.setItem(
      prepareKey,
      JSON.stringify({ payload: { chat_id: 7, date, task_ids: [11], versions: { 11: 'task-v1' } }, blockId: 9 }),
    )
    const pending = deferred()
    api.post.mockReturnValueOnce(pending.promise)
    const view = render(
      <TransferPreparation owner={owner} date={date} chatId={7} tasks={[]} refreshQueue={async () => true} />,
    )
    const all = within(view.container)
    await userEvent.click(all.getByRole('button', { name: 'Проверить блок' }))
    await all.findByRole('button', { name: 'Записать факт передачи' })
    await userEvent.click(all.getByRole('button', { name: 'Открыть историю' }))
    await userEvent.click(await all.findByRole('button', { name: 'Записать повторную передачу блока № 9' }))
    await waitFor(() => expect(all.getAllByRole('button', { name: 'Записать факт передачи' })).toHaveLength(2))
    // The second form (repeat mode inside the history) starts with no selected tasks.
    await userEvent.click(all.getAllByRole('checkbox', { name: 'Компания' })[1])
    await userEvent.click(all.getAllByRole('checkbox', { name: /Подтверждаю отдельную повторную/ })[1])
    expect(all.getByRole('button', { name: 'Закрыть проверенный блок' })).toBeEnabled()
    await userEvent.click(all.getAllByRole('button', { name: 'Записать факт передачи' })[1])
    await waitFor(() => expect(api.post).toHaveBeenCalledTimes(1))
    // The first form (queue block) now shows the same unknown attempt and cannot write again; the block cannot be closed.
    await waitFor(() => expect(all.getAllByText(/Исход неизвестен или запрос отклонён/)).toHaveLength(2))
    expect(all.getByRole('button', { name: 'Закрыть проверенный блок' })).toBeDisabled()
    expect(all.getByRole('button', { name: 'Закрыть повтор' })).toBeDisabled()
    expect(sessionStorage.getItem(sharedConfirm)).not.toBeNull()
    await act(async () => {
      pending.resolve({ data: { id: 40, send_ids: [40], warning: null } })
    })
    await waitFor(() => expect(all.getAllByText(/Записаны факты № 40/)).toHaveLength(2))
    expect(api.post).toHaveBeenCalledTimes(1)
  })
})
