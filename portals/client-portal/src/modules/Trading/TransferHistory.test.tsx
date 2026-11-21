import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { TransferHistory } from './TransferHistory'
const api = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }))
vi.mock('@/core/api/apiClient', () => ({ apiClient: api }))
const send = {
  id: 5,
  block_id: 9,
  term_id: 1,
  document_id: null,
  actual_text: null,
  actual_time: null,
  recorded_at: '2026-11-20',
  corrections: [],
}
const key = 'trading-correction-v1:a:u'
function mount(owner = 'a:u') {
  return render(<TransferHistory owner={owner} />)
}
beforeEach(() => {
  sessionStorage.clear()
  api.get.mockReset()
  api.post.mockReset()
  api.get.mockResolvedValue({ data: { sends: [send], history: [] } })
})
test('shows facts with unknown text/time, creates correction and requires history review', async () => {
  api.post.mockResolvedValue({ data: { correction_id: 3 } })
  mount()
  await userEvent.click(screen.getByRole('button', { name: 'Открыть историю' }))
  expect(await screen.findByText(/Фактическое время: неизвестно/)).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Исправить запись № 5' }))
  await userEvent.type(screen.getByLabelText('Причина исправления'), 'Ошибка')
  await userEvent.click(screen.getByRole('checkbox', { name: /отметка была ошибочной/i }))
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить исправление' }))
  await waitFor(() =>
    expect(api.post).toHaveBeenCalledWith(
      '/api/client/v1/trading/correction',
      { send_id: 5, reason: 'Ошибка', cancels: true },
      { skipAuthRefresh: true },
    ),
  )
  expect(await screen.findByText(/Ответ: исправление № 3/)).toBeInTheDocument()
  api.get.mockResolvedValue({
    data: {
      sends: [{ ...send, corrections: [{ id: 3, send_id: 5, reason: 'Ошибка', cancels: 1, recorded_at: 'сегодня' }] }],
    },
  })
  await userEvent.click(screen.getByRole('button', { name: 'Обновить историю' }))
  expect(await screen.findByText(/Исправление № 3/)).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Сверил историю и завершить попытку' }))
  expect(sessionStorage.getItem(key)).toBeNull()
})
test.each([{ kind: 'network' }, { status: 409 }, { status: 500 }, { status: 401 }])(
  'unconfirmed correction %o never auto-retries and requires comparison',
  async (error) => {
    api.post.mockRejectedValue(error)
    const view = mount()
    await userEvent.click(screen.getByRole('button', { name: 'Открыть историю' }))
    await screen.findByRole('button', { name: 'Исправить запись № 5' })
    await userEvent.click(screen.getByRole('button', { name: 'Исправить запись № 5' }))
    await userEvent.type(screen.getByLabelText('Причина исправления'), 'Ошибка')
    await userEvent.click(screen.getByRole('button', { name: 'Сохранить исправление' }))
    await screen.findByText(/Результат исправления не подтверждён/)
    view.unmount()
    mount()
    expect(screen.getByText(/Исход неизвестен/)).toBeInTheDocument()
    expect(api.post).toHaveBeenCalledTimes(1)
    await userEvent.click(screen.getByRole('button', { name: 'Открыть историю' }))
    expect(await screen.findByText(/Совпадающие данные не доказывают/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Сверил историю и завершить попытку' })).toBeInTheDocument()
  },
)
test('preserves unsent correction draft on remount and isolates owner', async () => {
  const view = mount()
  await userEvent.click(screen.getByRole('button', { name: 'Открыть историю' }))
  await userEvent.click(await screen.findByRole('button', { name: 'Исправить запись № 5' }))
  await userEvent.type(screen.getByLabelText('Причина исправления'), 'Черновик')
  view.unmount()
  const other = mount('b:v')
  await userEvent.click(screen.getByRole('button', { name: 'Открыть историю' }))
  await userEvent.click(await screen.findByRole('button', { name: 'Исправить запись № 5' }))
  expect(screen.getByLabelText('Причина исправления')).toHaveValue('')
  other.unmount()
  mount()
  await userEvent.click(screen.getByRole('button', { name: 'Открыть историю' }))
  await userEvent.click(await screen.findByRole('button', { name: 'Исправить запись № 5' }))
  expect(screen.getByLabelText('Причина исправления')).toHaveValue('Черновик')
})

test('missing send or history failure never unlocks correction', async () => {
  sessionStorage.setItem(
    key,
    JSON.stringify({ sendId: 5, reason: 'Ошибка', cancels: false, before: [], correctionId: null }),
  )
  api.get.mockResolvedValueOnce({ data: { sends: [] } }).mockRejectedValueOnce({ status: 500 })
  mount()
  await userEvent.click(screen.getByRole('button', { name: 'Открыть историю' }))
  expect(await screen.findByText(/Исходная запись не найдена/)).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Обновить историю' }))
  expect(await screen.findByText(/Не удалось загрузить историю/)).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Сверил историю и завершить попытку' })).not.toBeInTheDocument()
  expect(sessionStorage.getItem(key)).not.toBeNull()
})
test('invalid response and corrupt snapshot stay blocked', async () => {
  api.post.mockResolvedValue({ data: {} })
  mount()
  await userEvent.click(screen.getByRole('button', { name: 'Открыть историю' }))
  await userEvent.click(await screen.findByRole('button', { name: 'Исправить запись № 5' }))
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить исправление' }))
  expect(screen.getByText(/Укажите причину исправления/)).toBeInTheDocument()
  await userEvent.type(screen.getByLabelText('Причина исправления'), 'Причина')
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить исправление' }))
  expect(await screen.findByText(/Результат исправления не подтверждён/)).toBeInTheDocument()
})
test('empty history and send with file show exact unknown values', async () => {
  api.get.mockResolvedValueOnce({ data: { sends: [] } }).mockResolvedValueOnce({
    data: { sends: [{ ...send, term_id: null, document_id: 7, actual_text: 'Текст', actual_time: '15:30' }] },
  })
  mount()
  await userEvent.click(screen.getByRole('button', { name: 'Открыть историю' }))
  expect(await screen.findByText(/Фактических передач пока нет/)).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Обновить историю' }))
  expect(await screen.findByText(/документ № 7/)).toBeInTheDocument()
  expect(screen.getByText(/Фактическое время: 15:30/)).toBeInTheDocument()
})

test('damaged pending blocks modification and owner cannot see another owner attempt', async () => {
  sessionStorage.setItem(key, '{')
  const view = mount()
  expect(screen.getByText(/Снимок исправления повреждён/)).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Открыть историю' }))
  expect(await screen.findByRole('button', { name: 'Исправить запись № 5' })).toBeDisabled()
  view.unmount()
  mount('b:v')
  expect(screen.queryByText(/Снимок исправления повреждён/)).not.toBeInTheDocument()
})
test('correction result after unmount is retained for owner', async () => {
  let finish!: (value: unknown) => void
  api.post.mockImplementation(
    () =>
      new Promise((resolve) => {
        finish = resolve
      }),
  )
  const view = mount()
  await userEvent.click(screen.getByRole('button', { name: 'Открыть историю' }))
  await userEvent.click(await screen.findByRole('button', { name: 'Исправить запись № 5' }))
  await userEvent.type(screen.getByLabelText('Причина исправления'), 'Ошибка')
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить исправление' }))
  view.unmount()
  finish({ data: { correction_id: 3 } })
  await waitFor(() => expect(JSON.parse(sessionStorage.getItem(key)!).correctionId).toBe(3))
  mount()
  expect(screen.getByText(/Ответ: исправление № 3/)).toBeInTheDocument()
})

test('separate physical repeat opens the historic block and needs explicit repeat confirmation', async () => {
  const block = {
    id: 9,
    chat_id: 7,
    date: '2026-11-20',
    version: 'v1',
    stale: false,
    task_ids: [1],
    items: [{ id: 1, company: 'Компания' }],
    documents: [],
    document_candidates: [],
  }
  api.get.mockImplementation((url: string) =>
    Promise.resolve({ data: url.endsWith('/history') ? { sends: [send] } : block }),
  )
  api.post.mockResolvedValue({ data: { id: 10, send_ids: [10], warning: 'Повторная фактическая отправка' } })
  mount()
  await userEvent.click(screen.getByRole('button', { name: 'Открыть историю' }))
  await userEvent.click(await screen.findByRole('button', { name: 'Записать повторную передачу блока № 9' }))
  await screen.findByRole('button', { name: 'Записать факт передачи' })
  await userEvent.click(screen.getByRole('checkbox', { name: 'Компания' }))
  await userEvent.click(screen.getByRole('button', { name: 'Записать факт передачи' }))
  expect(screen.getByText(/Подтвердите отдельную повторную фактическую передачу/)).toBeInTheDocument()
  expect(api.post).not.toHaveBeenCalled()
  await userEvent.click(screen.getByRole('checkbox', { name: /Подтверждаю отдельную повторную/ }))
  await userEvent.click(screen.getByRole('button', { name: 'Записать факт передачи' }))
  await waitFor(() => expect(api.post).toHaveBeenCalled())
  expect(api.post.mock.calls[0][1]).toMatchObject({ repeat: true, operation_id: expect.any(String), actual_text: null })
  expect(await screen.findByText(/Повторная фактическая отправка/)).toBeInTheDocument()
})

test('repeat loading failure reports error and closing checked repeat clears its saved id', async () => {
  const block = {
    id: 9,
    chat_id: 7,
    date: '2026-11-20',
    version: 'v1',
    stale: false,
    task_ids: [1],
    items: [{ id: 1, company: 'Компания' }],
    documents: [],
    document_candidates: [],
  }
  let attempts = 0
  api.get.mockImplementation((url: string) => {
    if (url.endsWith('/history')) return Promise.resolve({ data: { sends: [send] } })
    attempts++
    return attempts === 1 ? Promise.reject({ status: 500 }) : Promise.resolve({ data: block })
  })
  mount()
  await userEvent.click(screen.getByRole('button', { name: 'Открыть историю' }))
  await userEvent.click(await screen.findByRole('button', { name: 'Записать повторную передачу блока № 9' }))
  expect(await screen.findByText(/Не удалось загрузить блок для повтора/)).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Записать повторную передачу блока № 9' }))
  await screen.findByRole('button', { name: 'Закрыть повтор' })
  await userEvent.click(screen.getByRole('button', { name: 'Закрыть повтор' }))
  expect(sessionStorage.getItem('trading-repeat-block-v1:a:u')).toBeNull()
})
test('saved repeat can be reopened after navigation', async () => {
  const block = {
    id: 9,
    chat_id: 7,
    date: '2026-11-20',
    version: 'v1',
    stale: false,
    task_ids: [1],
    items: [{ id: 1, company: 'Компания' }],
    documents: [],
    document_candidates: [],
  }
  sessionStorage.setItem('trading-repeat-block-v1:a:u', '9')
  api.get.mockResolvedValue({ data: block })
  mount()
  await userEvent.click(screen.getByRole('button', { name: 'Продолжить повтор блока № 9' }))
  expect(await screen.findByRole('button', { name: 'Записать факт передачи' })).toBeInTheDocument()
})

test('pending repeat blocks another block even after remount', async () => {
  const b = {
    id: 9,
    chat_id: 7,
    date: '2026-11-20',
    version: 'v1',
    stale: false,
    task_ids: [1],
    items: [{ id: 1, company: 'Компания' }],
    documents: [],
    document_candidates: [],
  }
  const another = { ...send, id: 6, block_id: 10 }
  api.get.mockImplementation((url: string) =>
    Promise.resolve({ data: url.endsWith('/history') ? { sends: [send, another] } : b }),
  )
  let finish!: (value: unknown) => void
  api.post.mockImplementation(
    () =>
      new Promise((resolve) => {
        finish = resolve
      }),
  )
  const view = mount()
  await userEvent.click(screen.getByRole('button', { name: 'Открыть историю' }))
  await userEvent.click(await screen.findByRole('button', { name: 'Записать повторную передачу блока № 9' }))
  expect(await screen.findByRole('checkbox', { name: 'Компания' })).not.toBeChecked()
  await userEvent.click(screen.getByRole('checkbox', { name: 'Компания' }))
  await userEvent.click(screen.getByRole('checkbox', { name: /Подтверждаю отдельную повторную/ }))
  await userEvent.click(screen.getByRole('button', { name: 'Записать факт передачи' }))
  expect(screen.getByRole('button', { name: 'Записать повторную передачу блока № 10' })).toBeDisabled()
  view.unmount()
  mount()
  await userEvent.click(screen.getByRole('button', { name: 'Открыть историю' }))
  expect(await screen.findByRole('button', { name: 'Записать повторную передачу блока № 10' })).toBeDisabled()
  finish({ data: { id: 10, send_ids: [10], warning: null } })
  await waitFor(() => expect(JSON.parse(sessionStorage.getItem('trading-confirm-v1:a:u:9')!).confirmed).toBe(true))
})

test('malformed history and unrelated block never open repeat form', async () => {
  api.get
    .mockResolvedValueOnce({ data: { sends: 'invalid' } })
    .mockResolvedValueOnce({ data: { sends: [send] } })
    .mockResolvedValueOnce({ data: { id: 10 } })
  mount()
  await userEvent.click(screen.getByRole('button', { name: 'Открыть историю' }))
  expect(await screen.findByText(/Не удалось загрузить историю/)).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Обновить историю' }))
  await userEvent.click(await screen.findByRole('button', { name: 'Записать повторную передачу блока № 9' }))
  expect(await screen.findByText(/Не удалось загрузить блок для повтора/)).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Записать факт передачи' })).not.toBeInTheDocument()
})

test('history tab loads immediately and allows retry after an error', async () => {
  api.get.mockRejectedValueOnce({ status: 500 }).mockResolvedValueOnce({ data: { sends: [send] } })
  render(<TransferHistory owner="a:u" autoOpen />)
  expect(await screen.findByText(/Не удалось загрузить историю/)).toBeInTheDocument()
  expect(api.get).toHaveBeenCalledWith('/api/client/v1/trading/history')
  expect(screen.queryByRole('button', { name: 'Открыть историю' })).not.toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Обновить историю' }))
  expect(await screen.findByText(/Фактическое время: неизвестно/)).toBeInTheDocument()
  expect(api.get).toHaveBeenCalledTimes(2)
})

test('returning to history refreshes and ignores a response from the previous visit', async () => {
  let finish!: (value: unknown) => void
  api.get
    .mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          finish = resolve
        }),
    )
    .mockResolvedValueOnce({ data: { sends: [{ ...send, actual_text: 'Новый факт' }] } })
  const view = render(<TransferHistory owner="a:u" autoOpen active />)
  await waitFor(() => expect(api.get).toHaveBeenCalledTimes(1))
  view.rerender(<TransferHistory owner="a:u" autoOpen active={false} />)
  view.rerender(<TransferHistory owner="a:u" autoOpen active />)
  finish({ data: { sends: [{ ...send, actual_text: 'Устаревший факт' }] } })
  expect(await screen.findByText(/Новый факт/)).toBeInTheDocument()
  expect(screen.queryByText(/Устаревший факт/)).not.toBeInTheDocument()
  expect(api.get).toHaveBeenCalledTimes(2)
})

test('returning during correction reloads history after the POST without repeating it', async () => {
  let complete!: (value: unknown) => void
  api.post.mockImplementation(
    () =>
      new Promise((resolve) => {
        complete = resolve
      }),
  )
  const view = render(<TransferHistory owner="a:u" autoOpen active />)
  await userEvent.click(await screen.findByRole('button', { name: 'Исправить запись № 5' }))
  await userEvent.type(screen.getByLabelText('Причина исправления'), 'Ошибка')
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить исправление' }))
  expect(api.post).toHaveBeenCalledTimes(1)
  view.rerender(<TransferHistory owner="a:u" autoOpen active={false} />)
  view.rerender(<TransferHistory owner="a:u" autoOpen active />)
  complete({ data: { correction_id: 3 } })
  await waitFor(() => expect(api.get).toHaveBeenCalledTimes(2))
  expect(api.post).toHaveBeenCalledTimes(1)
  expect(await screen.findByText(/Сверьте исправления исходной записи/)).toBeInTheDocument()
})
