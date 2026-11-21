import { act, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { TransferConfirmation } from './TransferConfirmation'
const api = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }))
vi.mock('@/core/api/apiClient', () => ({ apiClient: api }))
const block = {
  id: 9,
  chat_id: 7,
  date: '2026-11-20',
  version: 'v1',
  stale: false,
  task_ids: [1, 2],
  items: [
    { id: 1, company: 'Компания А' },
    { id: 2, company: 'Компания Б' },
  ],
  documents: [{ id: 4 }],
  document_candidates: [
    { id: 4, name: 'Проверенный', ready: true },
    { id: 5, name: 'Непроверенный', ready: false },
  ],
}
const key = 'trading-confirm-v1:a:u:9'
const mount = (item = block, owner = 'a:u') =>
  render(<TransferConfirmation owner={owner} block={item} onDone={vi.fn()} />)
beforeEach(() => {
  sessionStorage.clear()
  api.get.mockReset()
  api.post.mockReset()
})
test('records only selected actual items and preserves unknown text and time', async () => {
  api.post.mockResolvedValue({ data: { id: 100, send_ids: [100, 101], warning: null } })
  mount()
  await userEvent.click(screen.getByRole('checkbox', { name: 'Компания Б' }))
  await userEvent.click(screen.getByRole('checkbox', { name: 'Проверенный' }))
  await userEvent.dblClick(screen.getByRole('button', { name: 'Записать факт передачи' }))
  await waitFor(() => expect(api.post).toHaveBeenCalledTimes(1))
  expect(api.post.mock.calls[0][0]).toBe('/api/client/v1/trading/blocks/9/send')
  expect(api.post.mock.calls[0][1]).toMatchObject({
    task_ids: [1],
    document_ids: [4],
    actual_text: null,
    actual_time: null,
    repeat: false,
    stale_send_confirmed: false,
    operation_id: expect.any(String),
    version: 'v1',
  })
  expect(api.post.mock.calls[0][2]).toEqual({ skipAuthRefresh: true })
  expect(await screen.findByText(/Записаны факты № 100, 101/)).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Закрыть результат записи' }))
  expect(sessionStorage.getItem(key)).toBeNull()
})
test('requires explicit confirmation and reason for exceptional file and stale block', async () => {
  api.post.mockResolvedValue({ data: { id: 1, send_ids: [1], warning: 'предупреждение' } })
  mount({ ...block, stale: true })
  await userEvent.click(screen.getByRole('checkbox', { name: 'Компания А' }))
  await userEvent.click(screen.getByRole('checkbox', { name: 'Компания Б' }))
  await userEvent.click(screen.getByRole('checkbox', { name: /Непроверенный/ }))
  await userEvent.click(screen.getByRole('button', { name: 'Записать факт передачи' }))
  expect(screen.getByText(/Подтвердите передачу нового/)).toBeInTheDocument()
  await userEvent.click(screen.getByRole('checkbox', { name: /Подтверждаю фактическую передачу нового/ }))
  await userEvent.type(screen.getByLabelText('Основание передачи файла'), 'Сверено вручную')
  await userEvent.click(screen.getByRole('button', { name: 'Записать факт передачи' }))
  expect(screen.getByText(/Подтвердите фактическую передачу устаревшего/)).toBeInTheDocument()
  await userEvent.click(screen.getByRole('checkbox', { name: /Подтверждаю передачу устаревшего/ }))
  await userEvent.click(screen.getByRole('button', { name: 'Записать факт передачи' }))
  await waitFor(() => expect(api.post).toHaveBeenCalled())
  expect(api.post.mock.calls[0][1]).toMatchObject({
    document_ids: [5],
    actual_document_confirmed: true,
    actual_document_reason: 'Сверено вручную',
    stale_send_confirmed: true,
  })
})
test.each([{ kind: 'network' }, { status: 500 }, { status: 401 }, { status: 403 }])(
  'unknown %o survives remount and retry is byte-equivalent',
  async (error) => {
    api.post.mockRejectedValueOnce(error).mockResolvedValueOnce({ data: { id: 20, send_ids: [20, 21], warning: null } })
    const view = mount()
    await userEvent.type(screen.getByLabelText('Фактический текст, если известен'), 'Фактический текст')
    await userEvent.click(screen.getByRole('button', { name: 'Записать факт передачи' }))
    await screen.findByText(/Результат записи неизвестен/)
    const payload = api.post.mock.calls[0][1]
    view.unmount()
    mount()
    expect(screen.getByText(/Исход неизвестен/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Повторить запись с прежними данными' }))
    await waitFor(() => expect(api.post).toHaveBeenCalledTimes(2))
    expect(api.post.mock.calls[1][1]).toEqual(payload)
    expect(await screen.findByText(/Записаны факты/)).toBeInTheDocument()
  },
)
test('409 after unknown keeps ambiguity until block and history are explicitly reviewed', async () => {
  api.post.mockRejectedValueOnce({ kind: 'network' }).mockRejectedValueOnce({ status: 409 })
  api.get.mockImplementation((url: string) =>
    Promise.resolve({ data: url.endsWith('/history') ? { sends: [] } : { ...block, stale: true } }),
  )
  mount()
  await userEvent.click(screen.getByRole('button', { name: 'Записать факт передачи' }))
  await screen.findByText(/Результат записи неизвестен/)
  await userEvent.click(screen.getByRole('button', { name: 'Повторить запись с прежними данными' }))
  await screen.findByText(/Запись отклонена/)
  expect(JSON.parse(sessionStorage.getItem(key)!).ambiguous).toBe(true)
  await userEvent.click(screen.getByRole('button', { name: 'Сверить блок и историю передачи' }))
  expect(await screen.findByText(/новый ключ может создать повторный факт/)).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Сверил историю и изменить ввод' }))
  expect(sessionStorage.getItem(key)).toBeNull()
  expect(screen.getByRole('checkbox', { name: /Подтверждаю передачу устаревшего/ })).toBeInTheDocument()
  expect(api.post).toHaveBeenCalledTimes(2)
})
test('draft and confirmed result are isolated by owner', async () => {
  const view = mount()
  await userEvent.type(screen.getByLabelText('Фактическое время, если известно'), '15:30')
  view.unmount()
  const second = mount(block, 'b:v')
  expect(screen.getByLabelText('Фактическое время, если известно')).toHaveValue('')
  second.unmount()
  mount()
  expect(screen.getByLabelText('Фактическое время, если известно')).toHaveValue('15:30')
})

test('first 409 is distinguishable and permits revised input only after history review', async () => {
  api.post
    .mockRejectedValueOnce({ status: 409 })
    .mockResolvedValueOnce({ data: { id: 20, send_ids: [20, 21], warning: null } })
  api.get.mockImplementation((url: string) =>
    Promise.resolve({ data: url.endsWith('/history') ? { sends: [] } : block }),
  )
  mount()
  await userEvent.click(screen.getByRole('button', { name: 'Записать факт передачи' }))
  await screen.findByText(/Запись отклонена/)
  expect(JSON.parse(sessionStorage.getItem(key)!).ambiguous).toBe(false)
  const first = api.post.mock.calls[0][1]
  await userEvent.click(screen.getByRole('button', { name: 'Сверить блок и историю передачи' }))
  await screen.findByText(/Сервер отклонил запрос/)
  await userEvent.click(screen.getByRole('button', { name: 'Сверил историю и изменить ввод' }))
  await userEvent.click(screen.getByRole('checkbox', { name: /Подтверждаю отдельную повторную/ }))
  await userEvent.click(screen.getByRole('button', { name: 'Записать факт передачи' }))
  await waitFor(() => expect(api.post).toHaveBeenCalledTimes(2))
  expect(api.post.mock.calls[1][1].operation_id).not.toEqual(first.operation_id)
  expect(api.post.mock.calls[1][1].repeat).toBe(true)
})
test('repeat alone cannot override stale block and empty selection is rejected', async () => {
  mount({ ...block, stale: true })
  await userEvent.click(screen.getByRole('checkbox', { name: 'Компания А' }))
  await userEvent.click(screen.getByRole('checkbox', { name: 'Компания Б' }))
  await userEvent.click(screen.getByRole('button', { name: 'Записать факт передачи' }))
  expect(screen.getByText(/Выберите фактически переданные/)).toBeInTheDocument()
  await userEvent.click(screen.getByRole('checkbox', { name: 'Компания А' }))
  await userEvent.click(screen.getByRole('checkbox', { name: /Подтверждаю отдельную повторную/ }))
  await userEvent.click(screen.getByRole('button', { name: 'Записать факт передачи' }))
  expect(screen.getByText(/Подтвердите фактическую передачу устаревшего/)).toBeInTheDocument()
  expect(api.post).not.toHaveBeenCalled()
})
test('malformed success stays pending and failed history cannot unlock', async () => {
  api.post.mockResolvedValue({ data: { id: 4, send_ids: [4], warning: null } })
  api.get.mockRejectedValue({ status: 500 })
  mount()
  await userEvent.click(screen.getByRole('button', { name: 'Записать факт передачи' }))
  expect(await screen.findByText(/Результат записи неизвестен/)).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Сверить блок и историю передачи' }))
  expect(await screen.findByText(/Не удалось сверить блок и историю/)).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Сверил историю и изменить ввод' })).not.toBeInTheDocument()
  expect(sessionStorage.getItem(key)).not.toBeNull()
})
test('confirmed result remains available after unmount', async () => {
  let finish!: (value: unknown) => void
  api.post.mockImplementation(
    () =>
      new Promise((resolve) => {
        finish = resolve
      }),
  )
  const view = mount()
  await userEvent.click(screen.getByRole('button', { name: 'Записать факт передачи' }))
  view.unmount()
  finish({ data: { id: 20, send_ids: [20, 21], warning: null } })
  await waitFor(() => expect(JSON.parse(sessionStorage.getItem(key)!).confirmed).toBe(true))
  mount()
  expect(screen.getByText(/Записаны факты № 20, 21/)).toBeInTheDocument()
})

test('comparison shows exact term, document and corrections rather than inferring outcome', async () => {
  api.post.mockRejectedValue({ kind: 'network' })
  api.get.mockImplementation((url: string) =>
    Promise.resolve({
      data: url.endsWith('/history')
        ? {
            sends: [
              {
                id: 15,
                block_id: 9,
                term_id: 1,
                document_id: null,
                actual_text: 'Отправлено',
                actual_time: null,
                corrections: [{ id: 8, reason: 'Ошибка', cancels: 1 }],
              },
              {
                id: 16,
                block_id: 9,
                term_id: null,
                document_id: 4,
                actual_text: null,
                actual_time: '15:30',
                corrections: [],
              },
            ],
          }
        : block,
    }),
  )
  mount()
  await userEvent.click(screen.getByRole('button', { name: 'Записать факт передачи' }))
  await screen.findByText(/Результат записи неизвестен/)
  await userEvent.click(screen.getByRole('button', { name: 'Сверить блок и историю передачи' }))
  const facts = await screen.findByText(/Факты блока/)
  expect(facts).toHaveTextContent('вариант 1')
  expect(facts).toHaveTextContent('документ 4')
  expect(facts).toHaveTextContent('№ 8: отменено, Ошибка')
  expect(screen.getByText(/новый ключ может создать повторный факт/)).toBeInTheDocument()
})

test('a malformed block answer does not release the comparison while the history request is still running', async () => {
  let finishHistory!: (value: unknown) => void
  api.post.mockResolvedValue({ data: { id: 4, send_ids: [4], warning: null } })
  api.get.mockImplementation((url: string) =>
    url.endsWith('/history')
      ? new Promise((resolve) => {
          finishHistory = resolve
        })
      : Promise.resolve({ data: { broken: true } }),
  )
  mount()
  await userEvent.click(screen.getByRole('button', { name: 'Записать факт передачи' }))
  await screen.findByText(/Результат записи неизвестен/)
  await userEvent.click(screen.getByRole('button', { name: 'Сверить блок и историю передачи' }))
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 20))
  })
  expect(screen.getByRole('button', { name: 'Сверить блок и историю передачи' })).toBeDisabled()
  expect(screen.queryByText(/Не удалось сверить блок и историю/)).not.toBeInTheDocument()
  finishHistory({ data: { sends: [] } })
  expect(await screen.findByText(/Не удалось сверить блок и историю/)).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Сверить блок и историю передачи' })).toBeEnabled()
})

test.each([
  ['network', { kind: 'network' }],
  ['HTTP', { kind: 'server', status: 500 }],
])(
  'a %s error of one request releases the comparison at once, while the other is still running',
  async (_name, error) => {
    api.post.mockResolvedValue({ data: { id: 4, send_ids: [4], warning: null } })
    const hanging = new Promise(() => undefined)
    api.get.mockImplementation((url: string) => (url.endsWith('/history') ? hanging : Promise.reject(error)))
    mount()
    await userEvent.click(screen.getByRole('button', { name: 'Записать факт передачи' }))
    await screen.findByText(/Результат записи неизвестен/)
    await userEvent.click(screen.getByRole('button', { name: 'Сверить блок и историю передачи' }))
    expect(await screen.findByText(/Не удалось сверить блок и историю/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Сверить блок и историю передачи' })).toBeEnabled()
  },
)

test('an error of the history request releases the comparison at once, while the block request is still running', async () => {
  api.post.mockResolvedValue({ data: { id: 4, send_ids: [4], warning: null } })
  const hanging = new Promise(() => undefined)
  api.get.mockImplementation((url: string) =>
    url.endsWith('/history') ? Promise.reject({ kind: 'network' }) : hanging,
  )
  mount()
  await userEvent.click(screen.getByRole('button', { name: 'Записать факт передачи' }))
  await screen.findByText(/Результат записи неизвестен/)
  await userEvent.click(screen.getByRole('button', { name: 'Сверить блок и историю передачи' }))
  expect(await screen.findByText(/Не удалось сверить блок и историю/)).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Сверить блок и историю передачи' })).toBeEnabled()
})
