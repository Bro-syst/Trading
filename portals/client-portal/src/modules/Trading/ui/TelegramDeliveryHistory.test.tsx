import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { TelegramArchive } from './TelegramArchive'
import { TelegramDeliveryHistory } from './TelegramDeliveryHistory'
const archiveApi = vi.hoisted(() => ({
  getArchives: vi.fn(),
  getArchiveBindings: vi.fn(),
  getArchiveMessages: vi.fn(),
  getArchiveConflicts: vi.fn(),
  downloadArchiveFile: vi.fn(),
}))
vi.mock('../api/telegramArchiveApi', () => archiveApi)
const migration = vi.hoisted(() => ({ getMigrationReview: vi.fn(), confirmMigrationReview: vi.fn() }))
vi.mock('../api/telegramMigrationApi', () => migration)
const api = vi.hoisted(() => ({ getOperation: vi.fn(), getOperations: vi.fn(), resolveOperation: vi.fn() }))
vi.mock('../api/telegramDeliveryApi', () => api)
const id = '12345678-1234-4234-8234-123456789abc'
const other = '22345678-1234-4234-8234-123456789abc'
const time = '2026-01-01T00:00:00Z'
const attempt = {
  attemptId: id,
  state: 'unknown',
  cancelled: false,
  lateConflict: false,
  conflictObservationIds: [],
  telegramMessageId: null,
  telegramMessageIdZero: true,
  startedAt: time,
  completedAt: time,
  reasonCode: null,
  retryAfterSeconds: null,
  nextAttemptAt: null,
}
const part = {
  partId: id,
  order: 1,
  kind: 'text',
  text: 'Original text',
  file: null,
  status: 'unknown',
  cancelled: false,
  pauseReason: 'ambiguous_delivery',
  attempts: [attempt],
  decisions: [],
  lateObservations: [],
  lateConflict: false,
  duplicateRisk: 'none',
}
const recipient = {
  bindingId: id,
  internalChatId: 1,
  internalName: 'Client',
  telegramTitle: 'Group',
  telegramChatId: '-100',
  botId: '42',
  state: 'unknown',
  pauseReason: null,
  parts: [part],
}
const operation = {
  operationId: id,
  previewId: id,
  botId: '42',
  botName: 'Bot',
  revision: 'r1',
  createdAt: time,
  updatedAt: time,
  deliveryMode: 'separate',
  captionFileId: null,
  status: 'unknown',
  recipients: [recipient],
}
const summary = {
  operationId: id,
  createdAt: time,
  status: 'unknown',
  recipientCount: 1,
  botId: '42',
  botName: 'Bot',
  recipients: [
    { bindingId: id, internalChatId: 1, internalName: 'Client', telegramTitle: 'Group', telegramChatId: '-100' },
  ],
}
function mount(selectedId: string | null = id) {
  return render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <TelegramDeliveryHistory owner="a:u" selectedId={selectedId} onSelect={vi.fn()} />
    </QueryClientProvider>,
  )
}
beforeEach(() => {
  vi.resetAllMocks()
  vi.spyOn(window, 'confirm').mockReturnValue(true)
  api.getOperations.mockResolvedValue({ items: [summary], nextCursor: null })
  api.getOperation.mockResolvedValue(operation)
  api.resolveOperation.mockResolvedValue(operation)
})
afterEach(() => vi.restoreAllMocks())
test('shows full unknown attempt and records a checked decision on that attempt', async () => {
  mount()
  expect(await screen.findByText(/Original text/)).toBeInTheDocument()
  expect(screen.getByText(/Попытка:/)).toHaveTextContent('Неизвестно')
  await userEvent.click(screen.getByRole('button', { name: 'Подтвердить отказ' }))
  await userEvent.type(screen.getByLabelText('Основание фактической проверки'), 'Проверено')
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить решение' }))
  await waitFor(() => expect(api.resolveOperation).toHaveBeenCalledTimes(1))
  expect(api.resolveOperation.mock.calls[0][1]).toMatchObject({
    action: 'confirm_rejected',
    part_id: id,
    binding_id: null,
    attempt_id: id,
    observation_ids: [],
    reason: 'Проверено',
    expected_revision: 'r1',
  })
})
test('lists multiple pages, filters and does not infer absence from an empty page', async () => {
  api.getOperations
    .mockResolvedValueOnce({ items: [summary], nextCursor: 'next' })
    .mockResolvedValueOnce({ items: [], nextCursor: null })
  mount(null)
  await userEvent.click(screen.getByRole('button', { name: 'История доставки Telegram' }))
  expect(await screen.findByText(/Пустой список/)).toBeInTheDocument()
  await userEvent.click(await screen.findByRole('button', { name: 'Следующая страница' }))
  expect(await screen.findByText('На этой странице операций нет.')).toBeInTheDocument()
  await userEvent.selectOptions(screen.getByLabelText('Состояние'), 'unknown')
  await userEvent.click(screen.getByRole('button', { name: 'Применить фильтр' }))
  await waitFor(() => expect(api.getOperations).toHaveBeenCalledWith({ status: 'unknown' }, expect.any(AbortSignal)))
})
test('late conflict sends only the chosen attempt and complete observation identifiers', async () => {
  const conflicted = {
    ...part,
    lateConflict: true,
    attempts: [{ ...attempt, lateConflict: true, conflictObservationIds: [id, other] }],
    lateObservations: [
      { observationId: id, attemptId: id, at: time, result: 'accepted', telegramMessageId: '1', reasonCode: null },
      {
        observationId: other,
        attemptId: id,
        at: time,
        result: 'rejected',
        telegramMessageId: null,
        reasonCode: 'rejected',
      },
    ],
  }
  api.getOperation.mockResolvedValue({ ...operation, recipients: [{ ...recipient, parts: [conflicted] }] })
  mount()
  expect(await screen.findAllByText(/Позднее наблюдение/)).toHaveLength(2)
  await userEvent.click(screen.getByRole('button', { name: 'Разрешить конфликт: отправлено' }))
  await userEvent.type(screen.getByLabelText('Основание фактической проверки'), 'checked')
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить решение' }))
  await waitFor(() => expect(api.resolveOperation).toHaveBeenCalled())
  expect(api.resolveOperation.mock.calls[0][1]).toMatchObject({
    action: 'resolve_late_conflict',
    attempt_id: id,
    observation_ids: [id, other],
    resolution: 'confirm_sent',
  })
})
test('revision conflict refreshes facts and never retries automatically', async () => {
  api.resolveOperation.mockRejectedValue({ kind: 'conflict', status: 409, code: 'revision_conflict' })
  mount()
  await userEvent.click(await screen.findByRole('button', { name: 'Подтвердить отказ' }))
  await userEvent.type(screen.getByLabelText('Основание фактической проверки'), 'checked')
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить решение' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Данные изменились')
  expect(api.resolveOperation).toHaveBeenCalledTimes(1)
  expect(api.getOperation).toHaveBeenCalledTimes(2)
})
test('a rejected part offers retry, recipient cancellation and duplicate acknowledgement only when resolved', async () => {
  const rejected = {
    ...part,
    status: 'rejected',
    duplicateRisk: 'unresolved',
    attempts: [{ ...attempt, state: 'rejected' }],
  }
  api.getOperation.mockResolvedValue({ ...operation, recipients: [{ ...recipient, parts: [rejected] }] })
  mount()
  expect(await screen.findByRole('button', { name: 'Подтвердить ознакомление с риском дубля' })).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Повторить доказанный отказ' })).not.toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Отменить оставшееся для получателя' }))
  await userEvent.type(screen.getByLabelText('Основание фактической проверки'), 'checked')
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить решение' }))
  await waitFor(() => expect(api.resolveOperation).toHaveBeenCalled())
  expect(api.resolveOperation.mock.calls[0][1]).toMatchObject({
    action: 'cancel_remaining',
    binding_id: id,
    part_id: null,
  })
})
test('retry of proven rejection and operation cancellation send scoped actions', async () => {
  const rejected = { ...part, status: 'rejected', attempts: [{ ...attempt, state: 'rejected' }] }
  api.getOperation.mockResolvedValue({
    ...operation,
    status: 'rejected',
    recipients: [{ ...recipient, state: 'rejected', parts: [rejected] }],
  })
  mount()
  await userEvent.click(await screen.findByRole('button', { name: 'Повторить доказанный отказ' }))
  await userEvent.type(screen.getByLabelText('Основание фактической проверки'), 'Причина устранена')
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить решение' }))
  await waitFor(() => expect(api.resolveOperation).toHaveBeenCalledTimes(1))
  expect(api.resolveOperation.mock.calls[0][1]).toMatchObject({
    action: 'retry_rejected',
    part_id: id,
    binding_id: null,
    attempt_id: null,
  })
  await userEvent.click(screen.getByRole('button', { name: 'Отменить оставшееся для операции' }))
  await userEvent.type(screen.getByLabelText('Основание фактической проверки'), 'Отменить')
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить решение' }))
  await waitFor(() => expect(api.resolveOperation).toHaveBeenCalledTimes(2))
  expect(api.resolveOperation.mock.calls[1][1]).toMatchObject({
    action: 'cancel_remaining',
    part_id: null,
    binding_id: null,
  })
})
test('unknown outcome of a decision preserves its key and requires explicit replay', async () => {
  api.resolveOperation.mockRejectedValueOnce({ kind: 'network' }).mockResolvedValueOnce(operation)
  mount()
  await userEvent.click(await screen.findByRole('button', { name: 'Подтвердить отправку' }))
  await userEvent.type(screen.getByLabelText('Основание фактической проверки'), 'Сверено')
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить решение' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Результат решения неизвестен')
  await userEvent.click(screen.getByRole('button', { name: 'Сверить факты' }))
  expect(api.resolveOperation).toHaveBeenCalledTimes(1)
  await userEvent.click(screen.getByRole('button', { name: 'Повторить исходное решение' }))
  await waitFor(() => expect(api.resolveOperation).toHaveBeenCalledTimes(2))
  expect(api.resolveOperation.mock.calls[1]).toEqual(api.resolveOperation.mock.calls[0])
})
test('acknowledges a resolved duplicate risk with an explicit reason', async () => {
  const duplicate = {
    ...part,
    status: 'accepted',
    duplicateRisk: 'unresolved',
    attempts: [
      { ...attempt, state: 'accepted', telegramMessageId: '10', telegramMessageIdZero: false },
      { ...attempt, attemptId: other, state: 'accepted', telegramMessageId: '11', telegramMessageIdZero: false },
    ],
  }
  api.getOperation.mockResolvedValue({ ...operation, recipients: [{ ...recipient, parts: [duplicate] }] })
  mount()
  await userEvent.click(await screen.findByRole('button', { name: 'Подтвердить ознакомление с риском дубля' }))
  await userEvent.type(screen.getByLabelText('Основание фактической проверки'), 'Ознакомлен')
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить решение' }))
  await waitFor(() => expect(api.resolveOperation).toHaveBeenCalledTimes(1))
  expect(api.resolveOperation.mock.calls[0][1]).toMatchObject({
    action: 'acknowledge_duplicate',
    part_id: id,
    attempt_id: null,
  })
})
test('opens and closes history details and can page backward', async () => {
  api.getOperations
    .mockResolvedValueOnce({ items: [summary], nextCursor: 'next' })
    .mockResolvedValueOnce({ items: [], nextCursor: null })
  const select = vi.fn()
  const view = render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <TelegramDeliveryHistory owner="a:u" selectedId={null} onSelect={select} />
    </QueryClientProvider>,
  )
  await userEvent.click(screen.getByRole('button', { name: 'История доставки Telegram' }))
  await userEvent.click(await screen.findByRole('button', { name: 'Открыть' }))
  expect(select).toHaveBeenCalledWith(id)
  await userEvent.click(screen.getByRole('button', { name: 'Следующая страница' }))
  await screen.findByText('На этой странице операций нет.')
  await userEvent.click(screen.getByRole('button', { name: 'Предыдущая страница' }))
  view.unmount()
  render(
    <QueryClientProvider client={new QueryClient()}>
      <TelegramDeliveryHistory owner="a:u" selectedId={id} onSelect={select} />
    </QueryClientProvider>,
  )
  await userEvent.click(await screen.findByRole('button', { name: 'Закрыть детали' }))
  expect(select).toHaveBeenLastCalledWith(null)
})
test('shows past manual decisions, file details, safe pause reasons and excludes resolved unknown attempts', async () => {
  const handled = {
    ...part,
    kind: 'file_caption',
    text: 'Caption',
    file: {
      fileId: id,
      name: 'doc.pdf',
      mimeType: 'application/pdf',
      sizeBytes: 3,
      sha256: 'a'.repeat(64),
      state: 'available',
    },
    attempts: [{ ...attempt, reasonCode: 'telegram_message_id_zero' }],
    decisions: [
      {
        decisionId: id,
        action: 'confirm_sent',
        resolution: null,
        attemptId: id,
        observationIds: [],
        reason: 'checked',
        actorId: 'worker',
        at: time,
      },
    ],
  }
  api.getOperation.mockResolvedValue({
    ...operation,
    recipients: [{ ...recipient, pauseReason: 'manual_review', parts: [handled] }],
  })
  mount()
  expect(await screen.findByText(/doc.pdf/)).toHaveTextContent('application/pdf')
  expect(screen.getByText(/Ручная проверка/)).toBeInTheDocument()
  expect(screen.getByText(/нулевой ID/)).toBeInTheDocument()
  expect(screen.getByText(/Решение:/)).toHaveTextContent('checked')
  expect(screen.queryByRole('button', { name: 'Подтвердить отказ' })).not.toBeInTheDocument()
})
test('validates and applies binding, chat, bot and date filters', async () => {
  mount(null)
  await userEvent.click(screen.getByRole('button', { name: 'История доставки Telegram' }))
  await userEvent.type(screen.getByLabelText('ID привязки'), 'bad')
  await userEvent.click(screen.getByRole('button', { name: 'Применить фильтр' }))
  expect(screen.getByRole('alert')).toHaveTextContent('Проверьте идентификаторы')
  await userEvent.clear(screen.getByLabelText('ID привязки'))
  await userEvent.type(screen.getByLabelText('ID привязки'), id)
  await userEvent.type(screen.getByLabelText('ID внутреннего чата'), '7')
  await userEvent.type(screen.getByLabelText('ID бота'), '9007199254740993')
  await userEvent.type(screen.getByLabelText('С начала (RFC 3339)'), time)
  await userEvent.type(screen.getByLabelText('До (RFC 3339)'), time)
  await userEvent.click(screen.getByRole('button', { name: 'Применить фильтр' }))
  await waitFor(() =>
    expect(api.getOperations).toHaveBeenCalledWith(
      { binding_id: id, internal_chat_id: 7, bot_id: '9007199254740993', from: time, to: time },
      expect.any(AbortSignal),
    ),
  )
})
test('read failures retain the screen and refresh both list and detail explicitly', async () => {
  api.getOperations
    .mockRejectedValueOnce({ kind: 'network' })
    .mockResolvedValueOnce({ items: [summary], nextCursor: null })
  api.getOperation.mockRejectedValueOnce({ kind: 'network' }).mockResolvedValueOnce(operation)
  mount()
  await waitFor(() => expect(screen.getAllByRole('alert')).toHaveLength(2))
  const buttons = screen.getAllByRole('button', { name: 'Обновить' })
  await userEvent.click(buttons[0])
  await userEvent.click(buttons[1])
  expect(await screen.findByText('Original text')).toBeInTheDocument()
})
test('late conflict rejection, null fields and cancelled attempts remain distinct', async () => {
  const conflicted = {
    ...part,
    lateConflict: true,
    attempts: [
      {
        ...attempt,
        lateConflict: true,
        conflictObservationIds: [other],
        startedAt: null,
        completedAt: null,
        telegramMessageIdZero: false,
        reasonCode: 'late_result_conflict',
        retryAfterSeconds: 3,
        nextAttemptAt: time,
      },
      { ...attempt, attemptId: other, state: 'rejected', cancelled: true },
    ],
    lateObservations: [
      {
        observationId: other,
        attemptId: id,
        at: time,
        result: 'rejected',
        telegramMessageId: null,
        reasonCode: 'telegram_rejected',
      },
    ],
  }
  api.getOperation.mockResolvedValue({
    ...operation,
    recipients: [{ ...recipient, telegramTitle: null, parts: [conflicted] }],
  })
  mount()
  expect(await screen.findByText(/Отказ Telegram/)).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Разрешить конфликт: отказ' }))
  await userEvent.type(screen.getByLabelText('Основание фактической проверки'), 'checked')
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить решение' }))
  await waitFor(() => expect(api.resolveOperation).toHaveBeenCalled())
  expect(api.resolveOperation.mock.calls[0][1]).toMatchObject({
    resolution: 'confirm_rejected',
    observation_ids: [other],
  })
})
test('definite access denial preserves reason and does not replay', async () => {
  api.resolveOperation.mockRejectedValue({ kind: 'forbidden', status: 403 })
  mount()
  await userEvent.click(await screen.findByRole('button', { name: 'Подтвердить отказ' }))
  await userEvent.type(screen.getByLabelText('Основание фактической проверки'), 'checked')
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить решение' }))
  await screen.findByRole('alert')
  expect(screen.getByLabelText('Основание фактической проверки')).toHaveValue('checked')
  expect(api.resolveOperation).toHaveBeenCalledTimes(1)
})
test('a new revision after selecting an action requires the operator to choose again', async () => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <TelegramDeliveryHistory owner="a:u" selectedId={id} onSelect={vi.fn()} />
    </QueryClientProvider>,
  )
  await userEvent.click(await screen.findByRole('button', { name: 'Подтвердить отказ' }))
  await userEvent.type(screen.getByLabelText('Основание фактической проверки'), 'checked')
  act(() => client.setQueryData(['telegram', 'operation', 'a:u', id], { ...operation, revision: 'r2' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Данные изменились')
  expect(screen.getByRole('button', { name: 'Сохранить решение' })).toBeDisabled()
  expect(api.resolveOperation).not.toHaveBeenCalled()
  await userEvent.click(screen.getByRole('button', { name: 'Подтвердить отказ' }))
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить решение' }))
  await waitFor(() => expect(api.resolveOperation).toHaveBeenCalled())
  expect(api.resolveOperation.mock.calls[0][1].expected_revision).toBe('r2')
})
test('refresh updates open operation details and preserves the revision guard for a selected decision', async () => {
  const initial = {
    ...operation,
    status: 'partial',
    recipients: [
      { ...recipient, parts: [{ ...part, status: 'rejected', attempts: [{ ...attempt, state: 'rejected' }] }] },
    ],
  }
  const completed = {
    ...operation,
    revision: 'r2',
    status: 'completed',
    recipients: [
      {
        ...recipient,
        state: 'completed',
        parts: [
          {
            ...part,
            status: 'accepted',
            attempts: [{ ...attempt, state: 'accepted', telegramMessageId: '19', telegramMessageIdZero: false }],
          },
        ],
      },
    ],
  }
  api.getOperation.mockResolvedValueOnce(initial).mockResolvedValueOnce(completed)
  api.getOperations
    .mockResolvedValueOnce({ items: [{ ...summary, status: 'partial' }], nextCursor: null })
    .mockResolvedValueOnce({ items: [{ ...summary, status: 'completed' }], nextCursor: null })
  mount()
  await userEvent.click(await screen.findByRole('button', { name: 'Повторить доказанный отказ' }))
  await userEvent.type(screen.getByLabelText('Основание фактической проверки'), 'checked')
  await userEvent.click(screen.getByRole('button', { name: 'Обновить' }))
  await waitFor(() => expect(api.getOperation).toHaveBeenCalledTimes(2))
  expect(await screen.findByRole('alert')).toHaveTextContent('Данные изменились')
  expect(screen.getByRole('button', { name: 'Сохранить решение' })).toBeDisabled()
  expect(screen.getAllByText(/Завершено/).length).toBeGreaterThan(0)
  expect(screen.getByText(/Попытка:/)).toHaveTextContent('19')
  expect(api.resolveOperation).not.toHaveBeenCalled()
})
test('failed refresh does not present the old operation as current', async () => {
  api.getOperation
    .mockResolvedValueOnce(operation)
    .mockRejectedValueOnce({ kind: 'server', status: 503, code: 'storage_unavailable' })
  mount()
  expect(await screen.findByText('Original text')).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Обновить' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Хранилище временно недоступно')
  expect(screen.queryByText('Original text')).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Подтвердить отказ' })).not.toBeInTheDocument()
})
test('failed list refresh hides stale rows and their pagination', async () => {
  api.getOperations
    .mockResolvedValueOnce({ items: [summary], nextCursor: 'next' })
    .mockRejectedValueOnce({ kind: 'server', status: 503, code: 'storage_unavailable' })
  mount(null)
  await userEvent.click(screen.getByRole('button', { name: 'История доставки Telegram' }))
  await screen.findByRole('button', { name: 'Открыть' })
  await userEvent.click(screen.getByRole('button', { name: 'Обновить' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Хранилище временно недоступно')
  expect(screen.queryByRole('button', { name: 'Открыть' })).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Следующая страница' })).not.toBeInTheDocument()
})
test('migration review remains accessible from an operation even after its pause is resolved', async () => {
  migration.getMigrationReview.mockResolvedValue({
    chatIds: ['-100', '-200'],
    attempts: [
      {
        operationId: other,
        partId: id,
        attemptId: id,
        state: 'rejected',
        cancelled: false,
        lateConflict: false,
        duplicateRisk: 'none',
      },
    ],
    decisions: [],
    revision: 'a'.repeat(64),
    conflict: true,
  })
  const select = vi.fn()
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <TelegramDeliveryHistory owner="a:u" selectedId={id} onSelect={select} />
    </QueryClientProvider>,
  )
  await userEvent.click(await screen.findByRole('button', { name: 'Сверить миграцию чата' }))
  expect(await screen.findByText(/Связанные адреса Telegram/)).toHaveTextContent('-100, -200')
  await userEvent.click(screen.getByRole('button', { name: 'Открыть операцию' }))
  expect(select).toHaveBeenCalledWith(other)
})
test('confirmed migration refreshes operation details and keeps its prior results', async () => {
  const migrationReview = {
    chatIds: ['-100', '-200'],
    attempts: [
      {
        operationId: id,
        partId: id,
        attemptId: id,
        state: 'rejected',
        cancelled: false,
        lateConflict: false,
        duplicateRisk: 'none',
      },
    ],
    decisions: [],
    revision: 'a'.repeat(64),
    conflict: true,
  }
  migration.getMigrationReview
    .mockResolvedValueOnce(migrationReview)
    .mockResolvedValueOnce({ ...migrationReview, conflict: false })
  migration.confirmMigrationReview.mockResolvedValue({ ...migrationReview, conflict: false })
  api.getOperation.mockResolvedValueOnce(operation).mockResolvedValueOnce({ ...operation, revision: 'r2' })
  const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true)
  mount()
  await userEvent.click(await screen.findByRole('button', { name: 'Сверить миграцию чата' }))
  await screen.findByText(/Связанные адреса Telegram/)
  await userEvent.type(screen.getByLabelText('Основание фактической сверки'), 'checked')
  await userEvent.click(screen.getByRole('button', { name: 'Подтвердить сверку миграции' }))
  await waitFor(() => expect(api.getOperation).toHaveBeenCalledTimes(2))
  expect(await screen.findByText(/Сверка миграции подтверждена; история обновляется/)).toBeInTheDocument()
  expect(screen.getByText('Original text')).toBeInTheDocument()
  expect(screen.getByText(/Попытка:/)).toHaveTextContent('Неизвестно')
  confirm.mockRestore()
})
test('history lists old and new bot snapshots for the same internal chat without merging their Telegram addresses', async () => {
  const old = {
    ...summary,
    botId: '42',
    botName: 'Old A',
    recipients: [{ ...summary.recipients[0], telegramChatId: '-100' }],
  }
  const fresh = {
    ...summary,
    operationId: other,
    botId: '84',
    botName: 'New B',
    recipients: [{ ...summary.recipients[0], telegramChatId: '-200' }],
  }
  api.getOperations.mockResolvedValue({ items: [old, fresh], nextCursor: null })
  mount(null)
  await userEvent.click(screen.getByRole('button', { name: 'История доставки Telegram' }))
  expect(await screen.findByText(/Old A \(42\)/)).toHaveTextContent('-100')
  expect(screen.getByText(/New B \(84\)/)).toHaveTextContent('-200')
  await userEvent.type(screen.getByLabelText('ID внутреннего чата'), '1')
  await userEvent.click(screen.getByRole('button', { name: 'Применить фильтр' }))
  await waitFor(() => expect(api.getOperations).toHaveBeenCalledWith({ internal_chat_id: 1 }, expect.any(AbortSignal)))
  expect(screen.getByText(/Old A \(42\)/)).toBeInTheDocument()
  expect(screen.getByText(/New B \(84\)/)).toBeInTheDocument()
})
test('outgoing history stays available when the incoming archive is unavailable', async () => {
  archiveApi.getArchives.mockRejectedValue({ kind: 'server', status: 503, code: 'archive_unavailable' })
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <TelegramArchive />
      <TelegramDeliveryHistory owner="a:u" selectedId={null} onSelect={vi.fn()} />
    </QueryClientProvider>,
  )
  await userEvent.click(screen.getByRole('button', { name: 'Входящие Telegram' }))
  await screen.findByRole('alert')
  await userEvent.click(screen.getByRole('button', { name: 'История доставки Telegram' }))
  expect(await screen.findByText(/Bot \(42\)/)).toHaveTextContent('-100')
  expect(api.getOperations).toHaveBeenCalled()
})
