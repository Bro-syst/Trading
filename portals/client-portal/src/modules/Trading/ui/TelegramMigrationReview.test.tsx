import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { I18nContext } from '@/core/i18n/i18nContext'
import { clearMigrationOwner } from '../model/telegramMigrationPending'
import { TelegramMigrationReview } from './TelegramMigrationReview'
const api = vi.hoisted(() => ({ getMigrationReview: vi.fn(), confirmMigrationReview: vi.fn() }))
vi.mock('../api/telegramMigrationApi', () => api)
const id = '12345678-1234-4234-8234-123456789abc'
const other = '22345678-1234-4234-8234-123456789abc'
const review = {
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
    {
      operationId: other,
      partId: other,
      attemptId: other,
      state: 'accepted',
      cancelled: false,
      lateConflict: false,
      duplicateRisk: 'acknowledged',
    },
  ],
  decisions: [{ id: '1', actorId: 'worker', reason: 'prior review', at: '2026-01-01T00:00:00Z' }],
  revision: 'a'.repeat(64),
  conflict: true,
}
const onOpenOperation = vi.fn()
const mount = () =>
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <TelegramMigrationReview owner="a:u" chatId="-100" onOpenOperation={onOpenOperation} />
    </QueryClientProvider>,
  )
async function open() {
  const view = mount()
  await userEvent.click(screen.getByRole('button', { name: 'Сверить миграцию чата' }))
  await screen.findByText(/Связанные адреса Telegram/)
  return view
}
beforeEach(() => {
  vi.resetAllMocks()
  vi.spyOn(window, 'confirm').mockReturnValue(true)
  api.getMigrationReview.mockResolvedValue(review)
  api.confirmMigrationReview.mockResolvedValue({ ...review, revision: 'b'.repeat(64), conflict: false })
})
afterEach(() => {
  clearMigrationOwner('a:u')
  vi.restoreAllMocks()
})
test('displays both addresses and attempts, opens a linked operation and explicitly records a reason', async () => {
  api.getMigrationReview
    .mockResolvedValueOnce(review)
    .mockResolvedValue({ ...review, revision: 'b'.repeat(64), conflict: false })
  await open()
  expect(screen.getByText(/Связанные адреса Telegram/)).toHaveTextContent('-100, -200')
  expect(screen.getByText(new RegExp(other))).toHaveTextContent('Принята')
  expect(screen.getByText(/prior review/)).toHaveTextContent('worker')
  await userEvent.click(screen.getAllByRole('button', { name: 'Открыть операцию' })[1])
  expect(onOpenOperation).toHaveBeenCalledWith(other)
  expect(screen.getByRole('button', { name: 'Подтвердить сверку миграции' })).toBeDisabled()
  await userEvent.type(screen.getByLabelText('Основание фактической сверки'), 'Проверено')
  await userEvent.click(screen.getByRole('button', { name: 'Подтвердить сверку миграции' }))
  expect(await screen.findByText(/Сверка подтверждена сервером/)).toBeInTheDocument()
  expect(api.confirmMigrationReview).toHaveBeenCalledWith(
    '-100',
    { expected_revision: review.revision, reason: 'Проверено' },
    expect.stringMatching(/^[0-9a-f-]{36}$/),
  )
  expect(screen.getByText(/Активного конфликта миграции нет/)).toBeInTheDocument()
})
test.each([
  ['unknown', false, 'none'],
  ['in_flight', false, 'none'],
  ['accepted', true, 'none'],
  ['accepted', false, 'unresolved'],
] as const)('unsafe attempt %s blocks confirmation', async (state, lateConflict, duplicateRisk) => {
  api.getMigrationReview.mockResolvedValue({
    ...review,
    attempts: [{ ...review.attempts[0], state, lateConflict, duplicateRisk }],
  })
  await open()
  await userEvent.type(screen.getByLabelText('Основание фактической сверки'), 'checked')
  expect(screen.getByRole('button', { name: 'Подтвердить сверку миграции' })).toBeDisabled()
  expect(screen.getByText(/Есть неизвестная/)).toBeInTheDocument()
  expect(api.confirmMigrationReview).not.toHaveBeenCalled()
})
test('cancelled attempt with no conflict does not block confirmation', async () => {
  api.getMigrationReview.mockResolvedValue({
    ...review,
    attempts: [{ ...review.attempts[0], state: 'unknown', cancelled: true }],
  })
  await open()
  await userEvent.type(screen.getByLabelText('Основание фактической сверки'), 'checked')
  expect(screen.getByRole('button', { name: 'Подтвердить сверку миграции' })).toBeEnabled()
})
test('revision conflict refreshes facts and requires renewed acknowledgement without replay', async () => {
  api.getMigrationReview.mockResolvedValueOnce(review).mockResolvedValueOnce({ ...review, revision: 'b'.repeat(64) })
  api.confirmMigrationReview
    .mockRejectedValueOnce({ kind: 'conflict', status: 409, code: 'revision_conflict' })
    .mockResolvedValueOnce({ ...review, conflict: false })
  await open()
  await userEvent.type(screen.getByLabelText('Основание фактической сверки'), 'checked')
  await userEvent.click(screen.getByRole('button', { name: 'Подтвердить сверку миграции' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Факты изменились')
  expect(screen.getByLabelText('Основание фактической сверки')).toHaveValue('checked')
  expect(screen.getByRole('button', { name: 'Подтвердить сверку миграции' })).toBeDisabled()
  expect(api.confirmMigrationReview).toHaveBeenCalledTimes(1)
  await userEvent.click(screen.getByRole('button', { name: 'Я проверил обновлённые факты' }))
  await userEvent.click(screen.getByRole('button', { name: 'Подтвердить сверку миграции' }))
  await waitFor(() => expect(api.confirmMigrationReview).toHaveBeenCalledTimes(2))
  expect(api.confirmMigrationReview.mock.calls[1][1].expected_revision).toBe('b'.repeat(64))
})
test('unknown outcome requires a successful read and explicit same-key retry', async () => {
  api.confirmMigrationReview
    .mockRejectedValueOnce({ kind: 'network' })
    .mockResolvedValueOnce({ ...review, conflict: false })
  await open()
  await userEvent.type(screen.getByLabelText('Основание фактической сверки'), 'checked')
  await userEvent.click(screen.getByRole('button', { name: 'Подтвердить сверку миграции' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Результат подтверждения неизвестен')
  expect(screen.getByRole('button', { name: 'Повторить исходное подтверждение' })).toBeDisabled()
  expect(screen.getByRole('button', { name: 'Закрыть сверку миграции' })).toBeDisabled()
  await userEvent.click(screen.getByRole('button', { name: 'Обновить факты миграции' }))
  await waitFor(() => expect(screen.getByRole('button', { name: 'Повторить исходное подтверждение' })).toBeEnabled())
  expect(api.confirmMigrationReview).toHaveBeenCalledTimes(1)
  await userEvent.click(screen.getByRole('button', { name: 'Повторить исходное подтверждение' }))
  await screen.findByText(/Сверка подтверждена сервером/)
  expect(api.confirmMigrationReview.mock.calls[1]).toEqual(api.confirmMigrationReview.mock.calls[0])
})
test('failed refresh hides stale facts and keeps reason', async () => {
  api.getMigrationReview
    .mockResolvedValueOnce(review)
    .mockRejectedValueOnce({ kind: 'server', status: 503, code: 'storage_unavailable' })
  await open()
  await userEvent.type(screen.getByLabelText('Основание фактической сверки'), 'checked')
  await userEvent.click(screen.getByRole('button', { name: 'Обновить факты миграции' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Хранилище временно недоступно')
  expect(screen.queryByText(/Связанные адреса Telegram/)).not.toBeInTheDocument()
  expect(screen.getByLabelText('Основание фактической сверки')).toHaveValue('checked')
  expect(screen.getByRole('button', { name: 'Подтвердить сверку миграции' })).toBeDisabled()
})
test('English rendering and keyboard confirmation are accessible', async () => {
  render(
    <I18nContext.Provider value={{ locale: 'en', setLocale: vi.fn(), t: (key) => key }}>
      <QueryClientProvider client={new QueryClient()}>
        <TelegramMigrationReview owner="a:u" chatId="-100" onOpenOperation={onOpenOperation} />
      </QueryClientProvider>
    </I18nContext.Provider>,
  )
  await userEvent.click(screen.getByRole('button', { name: 'Review chat migration' }))
  await screen.findByText(/Linked Telegram addresses/)
  fireEvent.change(screen.getByLabelText('Basis of factual review'), { target: { value: 'checked' } })
  const button = screen.getByRole('button', { name: 'Confirm migration review' })
  button.focus()
  expect(button).toHaveFocus()
  await userEvent.keyboard('{Enter}')
  expect(await screen.findByText(/server confirmed the review/)).toBeInTheDocument()
})
test('unknown outcome survives unmount in memory without storing the reason in browser storage', async () => {
  api.confirmMigrationReview
    .mockRejectedValueOnce({ kind: 'network' })
    .mockResolvedValueOnce({ ...review, conflict: false })
  const view = await open()
  await userEvent.type(screen.getByLabelText('Основание фактической сверки'), 'sensitive evidence')
  await userEvent.click(screen.getByRole('button', { name: 'Подтвердить сверку миграции' }))
  await screen.findByRole('alert')
  expect(JSON.stringify(sessionStorage)).not.toContain('sensitive evidence')
  view.unmount()
  await open()
  expect(screen.getByLabelText('Основание фактической сверки')).toHaveValue('sensitive evidence')
  expect(screen.getByRole('button', { name: 'Повторить исходное подтверждение' })).toBeDisabled()
  expect(api.confirmMigrationReview).toHaveBeenCalledTimes(1)
  await userEvent.click(screen.getByRole('button', { name: 'Обновить факты миграции' }))
  await waitFor(() => expect(screen.getByRole('button', { name: 'Повторить исходное подтверждение' })).toBeEnabled())
  await userEvent.click(screen.getByRole('button', { name: 'Повторить исходное подтверждение' }))
  await screen.findByText(/Сверка подтверждена сервером/)
  expect(api.confirmMigrationReview.mock.calls[1]).toEqual(api.confirmMigrationReview.mock.calls[0])
})
test('401 and blocked action keep input and never retry automatically', async () => {
  api.confirmMigrationReview
    .mockRejectedValueOnce({ kind: 'unauthorized', status: 401 })
    .mockRejectedValueOnce({ kind: 'conflict', status: 409, code: 'operation_blocked' })
  await open()
  await userEvent.type(screen.getByLabelText('Основание фактической сверки'), 'checked')
  await userEvent.click(screen.getByRole('button', { name: 'Подтвердить сверку миграции' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Войдите снова')
  expect(screen.getByLabelText('Основание фактической сверки')).toHaveValue('checked')
  await userEvent.click(screen.getByRole('button', { name: 'Подтвердить сверку миграции' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Операция заблокирована')
  expect(api.confirmMigrationReview).toHaveBeenCalledTimes(2)
})
test('cancelled user confirmation does not send or create an intent', async () => {
  vi.mocked(window.confirm).mockReturnValue(false)
  await open()
  await userEvent.type(screen.getByLabelText('Основание фактической сверки'), 'checked')
  await userEvent.click(screen.getByRole('button', { name: 'Подтвердить сверку миграции' }))
  expect(api.confirmMigrationReview).not.toHaveBeenCalled()
  expect(screen.getByRole('button', { name: 'Закрыть сверку миграции' })).toBeEnabled()
})
test('empty history is shown without guessing facts', async () => {
  api.getMigrationReview.mockResolvedValue({ ...review, attempts: [], decisions: [] })
  await open()
  expect(screen.getByText('Записанных попыток нет.')).toBeInTheDocument()
  expect(screen.getByText('История сверок')).toBeInTheDocument()
})
test('an idempotent replay response never overwrites newer late facts', async () => {
  const later = {
    ...review,
    revision: 'c'.repeat(64),
    conflict: true,
    attempts: [{ ...review.attempts[0], state: 'unknown' }],
  }
  api.getMigrationReview.mockResolvedValueOnce(review).mockResolvedValueOnce(review).mockResolvedValueOnce(later)
  api.confirmMigrationReview
    .mockRejectedValueOnce({ kind: 'network' })
    .mockResolvedValueOnce({ ...review, conflict: false })
  await open()
  await userEvent.type(screen.getByLabelText('Основание фактической сверки'), 'checked')
  await userEvent.click(screen.getByRole('button', { name: 'Подтвердить сверку миграции' }))
  await screen.findByRole('alert')
  await userEvent.click(screen.getByRole('button', { name: 'Обновить факты миграции' }))
  await waitFor(() => expect(screen.getByRole('button', { name: 'Повторить исходное подтверждение' })).toBeEnabled())
  await userEvent.click(screen.getByRole('button', { name: 'Повторить исходное подтверждение' }))
  await screen.findByText(/Сверка подтверждена сервером/)
  expect(screen.getByText('Сверка требуется')).toBeInTheDocument()
  expect(screen.getByText(/Есть неизвестная/)).toBeInTheDocument()
  expect(screen.queryByText('Активного конфликта миграции нет')).not.toBeInTheDocument()
  expect(api.getMigrationReview).toHaveBeenCalledTimes(3)
})
test('a denied retry cannot discard the original unknown outcome', async () => {
  api.confirmMigrationReview
    .mockRejectedValueOnce({ kind: 'network' })
    .mockRejectedValueOnce({ kind: 'forbidden', status: 403 })
  await open()
  await userEvent.type(screen.getByLabelText('Основание фактической сверки'), 'checked')
  await userEvent.click(screen.getByRole('button', { name: 'Подтвердить сверку миграции' }))
  await screen.findByRole('alert')
  await userEvent.click(screen.getByRole('button', { name: 'Обновить факты миграции' }))
  await waitFor(() => expect(screen.getByRole('button', { name: 'Повторить исходное подтверждение' })).toBeEnabled())
  await userEvent.click(screen.getByRole('button', { name: 'Повторить исходное подтверждение' }))
  await waitFor(() => expect(api.confirmMigrationReview).toHaveBeenCalledTimes(2))
  expect(screen.getByRole('button', { name: 'Закрыть сверку миграции' })).toBeDisabled()
  expect(screen.getByLabelText('Основание фактической сверки')).toHaveValue('checked')
  expect(api.confirmMigrationReview.mock.calls[1]).toEqual(api.confirmMigrationReview.mock.calls[0])
})
