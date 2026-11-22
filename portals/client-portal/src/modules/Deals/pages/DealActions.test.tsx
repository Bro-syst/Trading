import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { I18nProvider } from '@/core/i18n/I18nProvider'
import { DealActions } from './DealActions'
import type { DealDetail } from '../api/dealsApi'
const api = vi.hoisted(() => ({
  fetchDealChats: vi.fn(),
  fetchDeal: vi.fn(),
  editDeal: vi.fn(),
  transitionDeal: vi.fn(),
  uploadDealDocuments: vi.fn(),
  downloadDealDocument: vi.fn(),
}))
vi.mock('../api/dealsApi', () => api)
vi.mock('@/core/auth/useAuth', () => ({ useAuth: () => ({ user: { clientAccountId: 'a', userId: 'u' } }) }))
const item = {
  id: 1,
  version: 'v1',
  status: 'in_progress',
  archived: false,
  executor: { id: 4, name: 'Исполнитель', type: 'chat', platform: null },
  payer: null,
  amount: null,
  currency: null,
  source_percent: null,
  sale_percent: null,
  comment: null,
  next_action: { text: null, due_date: null, party: null },
}
const detail = { item, history: [], documents: [] } as unknown as DealDetail
function mount(value = detail) {
  return render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <I18nProvider>
        <DealActions detail={value} />
      </I18nProvider>
    </QueryClientProvider>,
  )
}
beforeEach(() => {
  vi.clearAllMocks()
  sessionStorage.clear()
  api.fetchDeal.mockResolvedValue(detail)
  api.fetchDealChats.mockResolvedValue([{ id: 4, name: 'Исполнитель', hidden: false, platform: null }])
  api.editDeal.mockResolvedValue({})
  api.transitionDeal.mockResolvedValue({})
})
test('keeps edit draft after a stale conflict and requires comparing the latest version', async () => {
  api.editDeal.mockRejectedValueOnce({ kind: 'conflict', status: 409, code: 'deal_stale' }).mockResolvedValueOnce({})
  api.fetchDeal.mockResolvedValue({ ...detail, item: { ...item, version: 'v2', payer: 'Новый плательщик' } })
  mount()
  await userEvent.click(screen.getByText('Редактировать'))
  await userEvent.type(screen.getByLabelText('Плательщик'), 'Черновик')
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить' }))
  expect(await screen.findByText(/Новый плательщик/)).toBeInTheDocument()
  expect(screen.getByLabelText('Плательщик')).toHaveValue('Черновик')
  await userEvent.click(screen.getByRole('button', { name: 'Использовать актуальную версию' }))
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить' }))
  await waitFor(() => expect(api.editDeal).toHaveBeenCalledTimes(2))
  expect(api.editDeal.mock.calls[1][1]).toMatchObject({ version: 'v2', fields: { payer: 'Черновик' } })
})
test('marks an unknown transition and requires a refresh and explicit reconciliation before another write', async () => {
  api.transitionDeal.mockRejectedValue({ kind: 'network' })
  mount()
  await userEvent.click(screen.getByRole('button', { name: 'Отметить оплату' }))
  await userEvent.click(screen.getByRole('button', { name: 'Подтвердить' }))
  expect(await screen.findByText(/Результат записи неизвестен/)).toBeInTheDocument()
  expect(sessionStorage.getItem('deals-write-pending-v1:a:u:1')).toBe('pending')
  expect(screen.getByRole('button', { name: 'Отметить оплату' })).toBeDisabled()
  await userEvent.click(screen.getByRole('button', { name: 'Обновить для ручной сверки' }))
  await userEvent.click(await screen.findByRole('button', { name: 'Я сверил результат записи' }))
  expect(sessionStorage.getItem('deals-write-pending-v1:a:u:1')).toBeNull()
})
test('requires a reason to correct an erroneous payment mark and identifies it separately from a refund', async () => {
  mount({ ...detail, item: { ...detail.item, status: 'paid' } })
  await userEvent.click(screen.getByRole('button', { name: 'Исправить отметку оплаты' }))
  expect(screen.getByText(/не возврат денег/)).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Подтвердить' }))
  expect(api.transitionDeal).not.toHaveBeenCalled()
  await userEvent.type(screen.getByLabelText('Причина'), 'Ошибочная отметка')
  await userEvent.click(screen.getByRole('button', { name: 'Подтвердить' }))
  await waitFor(() =>
    expect(api.transitionDeal).toHaveBeenCalledWith(1, {
      version: 'v1',
      command: 'correct_paid',
      reason: 'Ошибочная отметка',
      confirmed: true,
    }),
  )
})
test('shows the previous action when restoring a mistaken cancellation', async () => {
  const before = {
    ...detail.item,
    next_action: { text: 'Связаться', due_date: '2026-11-23', party: 'source' as const },
  }
  mount({
    ...detail,
    item: { ...detail.item, status: 'cancelled' },
    history: [
      {
        id: 1,
        at: '2026-11-22T00:00:00Z',
        actor: { id: 'u', name: null },
        kind: 'cancelled',
        before,
        after: detail.item,
        reason: null,
        corrected_event_id: null,
        document_ids: [],
      },
    ],
  })
  await userEvent.click(screen.getByRole('button', { name: 'Вернуть ошибочно отменённую' }))
  expect(screen.getByText(/Прежнее действие: Связаться/)).toBeInTheDocument()
})
test('uploads a new file with the current version and an operation UUID', async () => {
  api.uploadDealDocuments.mockResolvedValue({ documents: [], version: 'v2', duplicate: false })
  mount()
  const file = new File(['hello'], 'invoice.txt', { type: 'text/plain' })
  Object.defineProperty(file, 'arrayBuffer', { value: async () => new TextEncoder().encode('hello').buffer })
  await userEvent.upload(screen.getByLabelText('Новые файлы'), file)
  await userEvent.selectOptions(screen.getByLabelText('Тип'), 'invoice')
  fireEvent.submit(screen.getByRole('button', { name: 'Загрузить' }).closest('form')!)
  await waitFor(() => expect(api.uploadDealDocuments).toHaveBeenCalledTimes(1))
  expect(api.uploadDealDocuments.mock.calls[0][1]).toMatchObject({
    version: 'v1',
    operation_id: expect.stringMatching(/^[0-9a-f-]{36}$/),
    files: [{ name: 'invoice.txt', data: 'aGVsbG8=', kind: 'invoice' }],
  })
})
test('does not claim an unchecked file is available and marks HTTP 410 unavailable', async () => {
  api.downloadDealDocument.mockRejectedValue({ kind: 'unknown', status: 410 })
  mount({
    ...detail,
    documents: [
      {
        id: 8,
        name: 'file.pdf',
        kind: null,
        created_at: '2026-11-22T00:00:00Z',
        actor: { id: 'u', name: null },
        availability: 'unchecked',
      },
    ],
  })
  expect(screen.getByText(/Доступность не проверена/)).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Скачать' }))
  expect(await screen.findByText('Недоступен')).toBeInTheDocument()
})

test('does not advance the draft version after a background detail update', async () => {
  const view = mount()
  await userEvent.click(screen.getByText('Редактировать'))
  await userEvent.type(screen.getByLabelText('Плательщик'), 'Мой черновик')
  view.rerender(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <I18nProvider>
        <DealActions detail={{ ...detail, item: { ...detail.item, version: 'v2', payer: 'Чужое изменение' } }} />
      </I18nProvider>
    </QueryClientProvider>,
  )
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить' }))
  await waitFor(() =>
    expect(api.editDeal).toHaveBeenCalledWith(
      1,
      expect.objectContaining({ version: 'v1', fields: expect.objectContaining({ payer: 'Мой черновик' }) }),
    ),
  )
})
test('starts a new draft from the latest detail when editing is first opened after a transition', async () => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const view = render(
    <QueryClientProvider client={client}>
      <I18nProvider>
        <DealActions detail={detail} />
      </I18nProvider>
    </QueryClientProvider>,
  )
  view.rerender(
    <QueryClientProvider client={client}>
      <I18nProvider>
        <DealActions detail={{ ...detail, item: { ...detail.item, version: 'v2', payer: 'После возврата' } }} />
      </I18nProvider>
    </QueryClientProvider>,
  )
  await userEvent.click(screen.getByText('Редактировать'))
  expect(screen.getByLabelText('Плательщик')).toHaveValue('После возврата')
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить' }))
  await waitFor(() =>
    expect(api.editDeal).toHaveBeenCalledWith(
      1,
      expect.objectContaining({ version: 'v2', fields: expect.objectContaining({ payer: 'После возврата' }) }),
    ),
  )
})
test('preserves an opened draft and its base version through cancellation and restoration', async () => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const view = render(
    <QueryClientProvider client={client}>
      <I18nProvider>
        <DealActions detail={detail} />
      </I18nProvider>
    </QueryClientProvider>,
  )
  await userEvent.click(screen.getByText('Редактировать'))
  await userEvent.type(screen.getByLabelText('Плательщик'), 'Старый черновик')
  view.rerender(
    <QueryClientProvider client={client}>
      <I18nProvider>
        <DealActions detail={{ ...detail, item: { ...detail.item, status: 'cancelled', version: 'v2' } }} />
      </I18nProvider>
    </QueryClientProvider>,
  )
  expect(screen.getByText('Редактировать').closest('details')).toBeVisible()
  expect(screen.queryByLabelText('Исполнитель')).not.toBeInTheDocument()
  view.rerender(
    <QueryClientProvider client={client}>
      <I18nProvider>
        <DealActions detail={{ ...detail, item: { ...detail.item, version: 'v3', payer: 'После возврата' } }} />
      </I18nProvider>
    </QueryClientProvider>,
  )
  expect(screen.getByLabelText('Плательщик')).toHaveValue('Старый черновик')
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить' }))
  await waitFor(() =>
    expect(api.editDeal).toHaveBeenCalledWith(
      1,
      expect.objectContaining({ version: 'v1', fields: expect.objectContaining({ payer: 'Старый черновик' }) }),
    ),
  )
})
test('keeps an unknown write blocked when the reconciliation read fails', async () => {
  sessionStorage.setItem('deals-write-pending-v1:a:u:1', 'pending')
  api.fetchDeal.mockRejectedValue({ kind: 'network' })
  mount()
  await userEvent.click(screen.getByRole('button', { name: 'Обновить для ручной сверки' }))
  expect(await screen.findByText(/Не удалось обновить карточку/)).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Я сверил результат записи' })).not.toBeInTheDocument()
  expect(sessionStorage.getItem('deals-write-pending-v1:a:u:1')).toBe('pending')
})
test('warns before changing an executor for an action addressed to the previous chat', async () => {
  api.fetchDealChats.mockResolvedValue([
    { id: 4, name: 'Первый', hidden: false, platform: null },
    { id: 6, name: 'Второй', hidden: false, platform: null },
  ])
  mount({ ...detail, item: { ...detail.item, next_action: { text: 'Написать', due_date: null, party: 'executor' } } })
  await userEvent.click(screen.getByText('Редактировать'))
  await userEvent.selectOptions(screen.getByLabelText('Исполнитель'), '6')
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить' }))
  expect(screen.getByText(/Действие для исполнителя будет относиться к новому чату/)).toBeInTheDocument()
  expect(api.editDeal).not.toHaveBeenCalled()
  await userEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Сохранить' }))
  await waitFor(() =>
    expect(api.editDeal).toHaveBeenCalledWith(
      1,
      expect.objectContaining({ fields: expect.objectContaining({ executor_chat_id: 6 }) }),
    ),
  )
})
test('accepts an optional reason when cancelling', async () => {
  mount()
  await userEvent.click(screen.getByRole('button', { name: 'Отменить' }))
  await userEvent.type(screen.getByLabelText('Причина'), 'Клиент отказался')
  await userEvent.click(screen.getByRole('button', { name: 'Подтвердить' }))
  await waitFor(() =>
    expect(api.transitionDeal).toHaveBeenCalledWith(1, {
      version: 'v1',
      command: 'cancel',
      reason: 'Клиент отказался',
      confirmed: true,
    }),
  )
})
test('rejects oversized upload before attempting a write', async () => {
  mount()
  const file = new File(['x'], 'huge.bin')
  Object.defineProperty(file, 'size', { value: 11 * 1024 * 1024 })
  await userEvent.upload(screen.getByLabelText('Новые файлы'), file)
  fireEvent.submit(screen.getByRole('button', { name: 'Загрузить' }).closest('form')!)
  expect(screen.getByText(/Выберите 1–10 файлов/)).toBeInTheDocument()
  expect(api.uploadDealDocuments).not.toHaveBeenCalled()
})
test('refreshes the chat catalog and keeps the draft after executor visibility conflict', async () => {
  api.editDeal.mockRejectedValueOnce({ kind: 'conflict', status: 409, code: 'deal_executor_hidden' })
  mount()
  await userEvent.click(screen.getByText('Редактировать'))
  await userEvent.type(screen.getByLabelText('Плательщик'), 'Черновик')
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить' }))
  await waitFor(() => expect(api.fetchDealChats).toHaveBeenCalledTimes(2))
  expect(screen.getByLabelText('Плательщик')).toHaveValue('Черновик')
  expect(sessionStorage.getItem('deals-write-pending-v1:a:u:1')).toBeNull()
})
test('reports HTTP 413 even when the server sends no application code', async () => {
  api.editDeal.mockRejectedValueOnce({ kind: 'validation', status: 413 })
  mount()
  await userEvent.click(screen.getByText('Редактировать'))
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить' }))
  expect(await screen.findByText(/Превышен размер загрузки/)).toBeInTheDocument()
})
test('keeps a failed session write marked for reconciliation', async () => {
  api.transitionDeal.mockRejectedValueOnce({ kind: 'unauthorized', status: 401 })
  mount()
  await userEvent.click(screen.getByRole('button', { name: 'Отметить оплату' }))
  await userEvent.click(screen.getByRole('button', { name: 'Подтвердить' }))
  expect(await screen.findByText(/Результат записи неизвестен/)).toBeInTheDocument()
  expect(sessionStorage.getItem('deals-write-pending-v1:a:u:1')).toBe('pending')
  expect(api.transitionDeal).toHaveBeenCalledTimes(1)
})
test('unarchives an archived deal without exposing edit or upload controls', async () => {
  mount({ ...detail, item: { ...detail.item, archived: true } })
  expect(screen.queryByText('Редактировать')).not.toBeVisible()
  expect(screen.queryByLabelText('Новые файлы')).not.toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Восстановить из архива' }))
  await userEvent.click(screen.getByRole('button', { name: 'Подтвердить' }))
  await waitFor(() =>
    expect(api.transitionDeal).toHaveBeenCalledWith(1, {
      version: 'v1',
      command: 'unarchive',
      reason: null,
      confirmed: true,
    }),
  )
})
test('prevents an unsafe write if session storage is unavailable', async () => {
  const spy = vi.spyOn(Storage.prototype, 'setItem').mockImplementationOnce(() => {
    throw new Error('unavailable')
  })
  mount()
  await userEvent.click(screen.getByRole('button', { name: 'Отметить оплату' }))
  await userEvent.click(screen.getByRole('button', { name: 'Подтвердить' }))
  expect(await screen.findAllByText(/Хранилище недоступно/)).toHaveLength(2)
  expect(api.transitionDeal).not.toHaveBeenCalled()
  spy.mockRestore()
})
test('shows a previously hidden executor while editing other fields', async () => {
  api.fetchDealChats.mockResolvedValue([{ id: 4, name: 'Скрытый исполнитель', hidden: true, platform: null }])
  mount()
  await userEvent.click(screen.getByText('Редактировать'))
  expect(await screen.findByRole('option', { name: 'Скрытый исполнитель (скрыт)' })).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить' }))
  await waitFor(() =>
    expect(api.editDeal).toHaveBeenCalledWith(
      1,
      expect.objectContaining({ fields: expect.objectContaining({ executor_chat_id: 4 }) }),
    ),
  )
})
test('warns that completion clears the current action', async () => {
  mount({ ...detail, item: { ...detail.item, status: 'paid' } })
  await userEvent.click(screen.getByRole('button', { name: 'Завершить' }))
  expect(screen.getByText('Текущее действие будет очищено.')).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Подтвердить' }))
  await waitFor(() =>
    expect(api.transitionDeal).toHaveBeenCalledWith(
      1,
      expect.objectContaining({ command: 'complete', confirmed: true }),
    ),
  )
})
test('shows the action before completion when correcting it', async () => {
  const before = { ...detail.item, status: 'paid' as const, next_action: { text: null, due_date: null, party: null } }
  const after = { ...detail.item, status: 'completed' as const }
  mount({
    ...detail,
    item: after,
    history: [
      {
        id: 2,
        at: '2026-11-22T00:00:00Z',
        actor: { id: 'u', name: null },
        kind: 'transitioned',
        before,
        after,
        reason: null,
        corrected_event_id: null,
        document_ids: [],
      },
    ],
  })
  await userEvent.click(screen.getByRole('button', { name: 'Исправить завершение' }))
  expect(screen.getByText(/Прежнее действие: Не указано · Дата не указана · Сторона не указана/)).toBeInTheDocument()
})
test('keeps a stale draft when the latest detail cannot be read', async () => {
  api.editDeal.mockRejectedValueOnce({ kind: 'conflict', status: 409, code: 'deal_stale' })
  api.fetchDeal.mockRejectedValueOnce({ kind: 'network' })
  mount()
  await userEvent.click(screen.getByText('Редактировать'))
  await userEvent.type(screen.getByLabelText('Плательщик'), 'Черновик')
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить' }))
  expect(await screen.findByText(/Не удалось загрузить актуальные данные/)).toBeInTheDocument()
  expect(screen.getByLabelText('Плательщик')).toHaveValue('Черновик')
  expect(screen.getByRole('button', { name: 'Сохранить' })).toBeDisabled()
  api.fetchDeal.mockResolvedValueOnce({ ...detail, item: { ...item, version: 'v2', status: 'paid', archived: true } })
  await userEvent.click(screen.getByRole('button', { name: 'Повторить загрузку актуальной сделки' }))
  expect(await screen.findByText('Статус: Оплачена · В архиве')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Сохранить' })).toBeDisabled()
  await userEvent.click(screen.getByRole('button', { name: 'Использовать актуальную версию' }))
  expect(screen.getByLabelText('Плательщик')).toHaveValue('Черновик')
})
test('offers the current executor even when it is absent from the directory', async () => {
  api.fetchDealChats.mockResolvedValue([])
  mount()
  await userEvent.click(screen.getByText('Редактировать'))
  expect(within(screen.getByLabelText('Исполнитель')).getByRole('option', { name: 'Исполнитель' })).toHaveValue('4')
})

test('edits only informational fields on a completed deal', async () => {
  mount({ ...detail, item: { ...detail.item, status: 'completed' } })
  await userEvent.click(screen.getByText('Редактировать'))
  expect(screen.queryByLabelText('Исполнитель')).not.toBeInTheDocument()
  expect(screen.queryByLabelText('Действие')).not.toBeInTheDocument()
  await userEvent.type(screen.getByLabelText('Плательщик'), 'Плательщик')
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить' }))
  await waitFor(() => expect(api.editDeal).toHaveBeenCalled())
  expect(api.editDeal.mock.calls[0][1].fields).not.toHaveProperty('executor_chat_id')
  expect(api.editDeal.mock.calls[0][1].fields).not.toHaveProperty('next_action')
})
test('warns when archiving an unfinished deal', async () => {
  mount()
  await userEvent.click(screen.getByRole('button', { name: 'В архив' }))
  expect(screen.getByText(/исчезнет из работы и напоминаний/)).toBeInTheDocument()
})

test('shows the status steps and makes the forward transition the main button, above the edit form', () => {
  mount()
  const steps = screen.getByRole('list', { name: 'Этапы сделки' })
  expect(steps.querySelector('[aria-current="step"]')).toHaveTextContent('На исполнении')
  expect(steps.children).toHaveLength(5)
  expect(screen.getByRole('button', { name: 'Отметить оплату' })).toHaveClass('primary')
  expect(screen.getByRole('button', { name: 'Отменить' })).not.toHaveClass('primary')
  expect(
    screen.getByRole('button', { name: 'Отметить оплату' }).compareDocumentPosition(screen.getByText('Редактировать')) &
      Node.DOCUMENT_POSITION_FOLLOWING,
  ).toBeTruthy()
})
test('shows a cancelled deal as one cancelled step', () => {
  mount({ ...detail, item: { ...item, status: 'cancelled' } } as unknown as DealDetail)
  const steps = screen.getByRole('list', { name: 'Этапы сделки' })
  expect(steps.children).toHaveLength(1)
  expect(steps).toHaveTextContent('Отменена')
})
