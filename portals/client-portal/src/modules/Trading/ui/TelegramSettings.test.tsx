import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { TelegramSettings } from './TelegramSettings'
import { getTelegramCandidates } from '../api/telegramCandidatesApi'
const api = vi.hoisted(() => ({ getTelegramStatus: vi.fn(), saveTelegramBot: vi.fn(), revealTelegramToken: vi.fn() }))
vi.mock('../api/telegramApi', () => api)
vi.mock('../api/telegramCandidatesApi', () => ({ getTelegramCandidates: vi.fn() }))
const status = {
  bot: { botId: '123', displayName: 'Test', username: null, revision: 'r', enabled: true },
  botSettingsRevision: 'r',
  collector: { archiveAccess: 'unconfigured', identity: 'unknown', webhook: 'unknown', lastObservedAt: null },
  quarantine: { receiving: { state: 'unknown', restrictions: [] }, delivery: { state: 'unknown', restrictions: [] } },
  localTokenRevealAllowed: true,
}
const mount = () =>
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <TelegramSettings />
    </QueryClientProvider>,
  )
beforeEach(() => {
  vi.resetAllMocks()
  api.getTelegramStatus.mockResolvedValue(status)
  api.saveTelegramBot.mockResolvedValue(undefined)
  api.revealTelegramToken.mockResolvedValue('revealed-secret')
})
test('checks and saves explicitly, reloads status and clears the input', async () => {
  mount()
  await userEvent.click(screen.getByRole('button', { name: 'Настройка Telegram' }))
  await screen.findByText('Test (—, ID: 123)')
  expect(screen.getByText(/Приём: Неизвестно/)).toBeInTheDocument()
  await userEvent.type(screen.getByLabelText('Токен бота'), 'secret')
  await userEvent.click(screen.getByRole('button', { name: 'Проверить и сохранить' }))
  expect(api.saveTelegramBot).toHaveBeenCalledWith(
    { action: 'connect', token: 'secret', expected_revision: 'r' },
    expect.any(String),
  )
  await waitFor(() => expect(api.getTelegramStatus).toHaveBeenCalledTimes(2))
  expect(screen.getByLabelText('Токен бота')).toHaveValue('')
})
test('reveal requires permission and action; closing clears the secret', async () => {
  mount()
  await userEvent.click(screen.getByRole('button', { name: 'Настройка Telegram' }))
  await userEvent.click(await screen.findByRole('button', { name: 'Показать сохранённый токен' }))
  expect(await screen.findByText('revealed-secret')).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Закрыть' }))
  expect(screen.queryByText('revealed-secret')).not.toBeInTheDocument()
})
test('conflict reloads revision without resubmitting or clearing input', async () => {
  api.saveTelegramBot.mockRejectedValue({ kind: 'conflict', status: 409, code: 'revision_conflict' })
  mount()
  await userEvent.click(screen.getByRole('button', { name: 'Настройка Telegram' }))
  await screen.findByLabelText('Токен бота')
  await userEvent.type(screen.getByLabelText('Токен бота'), 'secret')
  await userEvent.click(screen.getByRole('button', { name: 'Проверить и сохранить' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Настройка изменилась')
  expect(screen.getByLabelText('Токен бота')).toHaveValue('secret')
  expect(api.saveTelegramBot).toHaveBeenCalledTimes(1)
  expect(api.getTelegramStatus).toHaveBeenCalledTimes(2)
})
test.each([
  [{ kind: 'validation', status: 422, code: 'invalid_bot_token' }, 'Токен не принят'],
  [{ kind: 'server', status: 503, code: 'telegram_unavailable' }, 'Сервис проверки Telegram недоступен'],
  [{ kind: 'network' }, 'service could not be reached'],
])('shows a safe error and retains the input', async (failure, message) => {
  api.saveTelegramBot.mockRejectedValue(failure)
  mount()
  await userEvent.click(screen.getByRole('button', { name: 'Настройка Telegram' }))
  await screen.findByLabelText('Токен бота')
  await userEvent.type(screen.getByLabelText('Токен бота'), 'secret')
  await userEvent.click(screen.getByRole('button', { name: 'Проверить и сохранить' }))
  expect(await screen.findByRole('alert')).toHaveTextContent(message)
  expect(screen.getByLabelText('Токен бота')).toHaveValue('secret')
})
test('401 clears input and revealed secret', async () => {
  api.saveTelegramBot.mockRejectedValue({ kind: 'unauthorized', status: 401 })
  mount()
  await userEvent.click(screen.getByRole('button', { name: 'Настройка Telegram' }))
  await userEvent.click(await screen.findByRole('button', { name: 'Показать сохранённый токен' }))
  await screen.findByText('revealed-secret')
  await userEvent.type(screen.getByLabelText('Токен бота'), 'secret')
  await userEvent.click(screen.getByRole('button', { name: 'Проверить и сохранить' }))
  await screen.findByRole('alert')
  expect(screen.getByLabelText('Токен бота')).toHaveValue('')
  expect(screen.queryByText('revealed-secret')).not.toBeInTheDocument()
})
test('disconnects explicitly and can hide a revealed secret', async () => {
  mount()
  await userEvent.click(screen.getByRole('button', { name: 'Настройка Telegram' }))
  await userEvent.click(await screen.findByRole('button', { name: 'Показать сохранённый токен' }))
  await screen.findByText('revealed-secret')
  await userEvent.click(screen.getByRole('button', { name: 'Скрыть токен' }))
  expect(screen.queryByText('revealed-secret')).not.toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Отключить' }))
  expect(api.saveTelegramBot).toHaveBeenCalledWith({ action: 'disconnect', expected_revision: 'r' }, expect.any(String))
})
test('no bot and forbidden reveal are rendered safely', async () => {
  api.getTelegramStatus.mockResolvedValue({ ...status, bot: null, localTokenRevealAllowed: false })
  mount()
  await userEvent.click(screen.getByRole('button', { name: 'Настройка Telegram' }))
  expect(await screen.findByText('Бот не настроен')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Показать сохранённый токен' })).not.toBeInTheDocument()
})
test('read error can be retried', async () => {
  api.getTelegramStatus.mockRejectedValueOnce({ kind: 'network' })
  mount()
  await userEvent.click(screen.getByRole('button', { name: 'Настройка Telegram' }))
  await screen.findByRole('alert')
  await userEvent.click(screen.getByRole('button', { name: 'Обновить состояние' }))
  expect(await screen.findByText('Test (—, ID: 123)')).toBeInTheDocument()
})
test('reveal failure is safe', async () => {
  api.revealTelegramToken.mockRejectedValue({ kind: 'forbidden', status: 403 })
  mount()
  await userEvent.click(screen.getByRole('button', { name: 'Настройка Telegram' }))
  await userEvent.click(await screen.findByRole('button', { name: 'Показать сохранённый токен' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('not allowed')
})
test('displays known restrictions, observed time and unavailable archive', async () => {
  api.getTelegramStatus.mockResolvedValue({
    ...status,
    collector: {
      ...status.collector,
      archiveAccess: 'unavailable',
      identity: 'confirmed',
      webhook: 'different',
      lastObservedAt: '2026-01-01T00:00:00Z',
    },
    quarantine: {
      receiving: { state: 'restricted', restrictions: [{ scope: 'instance', reason: 'restore_review' }] },
      delivery: { state: 'clear', restrictions: [] },
    },
  })
  mount()
  await userEvent.click(screen.getByRole('button', { name: 'Настройка Telegram' }))
  expect(await screen.findByText('Архив: Недоступен')).toBeInTheDocument()
  expect(screen.getByText(/Весь экземпляр: Сверка восстановления/)).toBeInTheDocument()
  expect(screen.getByText(/2026-01-01T00:00:00Z/)).toBeInTheDocument()
})
test('an expired session on read clears the form', async () => {
  api.getTelegramStatus.mockResolvedValueOnce(status).mockRejectedValueOnce({ kind: 'unauthorized', status: 401 })
  mount()
  await userEvent.click(screen.getByRole('button', { name: 'Настройка Telegram' }))
  await screen.findByLabelText('Токен бота')
  await userEvent.type(screen.getByLabelText('Токен бота'), 'secret')
  await userEvent.click(screen.getByRole('button', { name: 'Обновить состояние' }))
  await screen.findByRole('alert')
  await waitFor(() => expect(screen.getByLabelText('Токен бота')).toHaveValue(''))
})

test('retries an uncertain request with the same key', async () => {
  api.saveTelegramBot.mockRejectedValueOnce({ kind: 'network' }).mockResolvedValueOnce(undefined)
  mount()
  await userEvent.click(screen.getByRole('button', { name: 'Настройка Telegram' }))
  await screen.findByLabelText('Токен бота')
  await userEvent.type(screen.getByLabelText('Токен бота'), 'secret')
  await userEvent.click(screen.getByRole('button', { name: 'Проверить и сохранить' }))
  await screen.findByRole('alert')
  await userEvent.click(screen.getByRole('button', { name: 'Проверить и сохранить' }))
  expect(api.saveTelegramBot.mock.calls[1][1]).toBe(api.saveTelegramBot.mock.calls[0][1])
})
test('uncertain disconnect retains its key and blocks changed input', async () => {
  api.saveTelegramBot.mockRejectedValueOnce({ kind: 'timeout' }).mockResolvedValueOnce(undefined)
  mount()
  await userEvent.click(screen.getByRole('button', { name: 'Настройка Telegram' }))
  await userEvent.click(await screen.findByRole('button', { name: 'Отключить' }))
  await screen.findByRole('alert')
  await userEvent.type(screen.getByLabelText('Токен бота'), 'changed')
  expect(screen.getByRole('button', { name: 'Проверить и сохранить' })).toBeDisabled()
  await userEvent.clear(screen.getByLabelText('Токен бота'))
  await userEvent.click(screen.getByRole('button', { name: 'Отключить' }))
  expect(api.saveTelegramBot.mock.calls[1][1]).toBe(api.saveTelegramBot.mock.calls[0][1])
})
test('uncertain connect blocks changes and disconnect', async () => {
  api.saveTelegramBot.mockRejectedValue({ kind: 'server', status: 500, code: 'internal_error' })
  mount()
  await userEvent.click(screen.getByRole('button', { name: 'Настройка Telegram' }))
  await screen.findByLabelText('Токен бота')
  await userEvent.type(screen.getByLabelText('Токен бота'), 'secret')
  await userEvent.click(screen.getByRole('button', { name: 'Проверить и сохранить' }))
  await screen.findByRole('alert')
  expect(screen.getByRole('button', { name: 'Отключить' })).toBeDisabled()
  await userEvent.type(screen.getByLabelText('Токен бота'), 'x')
  expect(screen.getByRole('button', { name: 'Проверить и сохранить' })).toBeDisabled()
})
test.each([
  { kind: 'unknown', status: 503 },
  { kind: 'server', status: 503, code: 'storage_unavailable' },
  { kind: 'server', status: 500, code: 'internal_error' },
])('retains unresolved command through close and changed revision', async (failure) => {
  api.saveTelegramBot.mockRejectedValueOnce(failure).mockResolvedValueOnce(undefined)
  api.getTelegramStatus
    .mockResolvedValueOnce(status)
    .mockResolvedValue({ ...status, botSettingsRevision: 'new-revision' })
  mount()
  await userEvent.click(screen.getByRole('button', { name: 'Настройка Telegram' }))
  await screen.findByLabelText('Токен бота')
  await userEvent.type(screen.getByLabelText('Токен бота'), 'secret')
  await userEvent.click(screen.getByRole('button', { name: 'Проверить и сохранить' }))
  await screen.findByRole('alert')
  const key = api.saveTelegramBot.mock.calls[0][1]
  await userEvent.click(screen.getByRole('button', { name: 'Закрыть' }))
  await userEvent.click(screen.getByRole('button', { name: 'Настройка Telegram' }))
  await screen.findByLabelText('Токен бота')
  expect(screen.getByLabelText('Токен бота')).toHaveValue('')
  await userEvent.click(screen.getByRole('button', { name: 'Обновить состояние' }))
  await screen.findByText('Ревизия настройки: new-revision')
  expect(screen.getByRole('button', { name: 'Отключить' })).toBeDisabled()
  await userEvent.type(screen.getByLabelText('Токен бота'), 'secret')
  await userEvent.click(screen.getByRole('button', { name: 'Проверить и сохранить' }))
  expect(api.saveTelegramBot.mock.calls[1]).toEqual([
    { action: 'connect', token: 'secret', expected_revision: 'r' },
    key,
  ])
})
test.each([
  { ...status, bot: null },
  { ...status, localTokenRevealAllowed: false },
])('removes revealed token when refreshed status revokes it', async (next) => {
  api.getTelegramStatus.mockResolvedValueOnce(status).mockResolvedValue(next)
  mount()
  await userEvent.click(screen.getByRole('button', { name: 'Настройка Telegram' }))
  await userEvent.click(await screen.findByRole('button', { name: 'Показать сохранённый токен' }))
  await screen.findByText('revealed-secret')
  await userEvent.click(screen.getByRole('button', { name: 'Обновить состояние' }))
  await waitFor(() => expect(screen.queryByText('revealed-secret')).not.toBeInTheDocument())
})
test('clears revealed token on forbidden status refresh', async () => {
  api.getTelegramStatus.mockResolvedValueOnce(status).mockRejectedValueOnce({ kind: 'forbidden', status: 403 })
  mount()
  await userEvent.click(screen.getByRole('button', { name: 'Настройка Telegram' }))
  await userEvent.click(await screen.findByRole('button', { name: 'Показать сохранённый токен' }))
  await screen.findByText('revealed-secret')
  await userEvent.click(screen.getByRole('button', { name: 'Обновить состояние' }))
  await screen.findByRole('alert')
  await waitFor(() => expect(screen.queryByText('revealed-secret')).not.toBeInTheDocument())
})
test('wrong token after reopening does not release an unresolved command', async () => {
  api.saveTelegramBot
    .mockRejectedValueOnce({ kind: 'network' })
    .mockRejectedValueOnce({ kind: 'conflict', status: 409, code: 'idempotency_conflict' })
  mount()
  await userEvent.click(screen.getByRole('button', { name: 'Настройка Telegram' }))
  await screen.findByLabelText('Токен бота')
  await userEvent.type(screen.getByLabelText('Токен бота'), 'original')
  await userEvent.click(screen.getByRole('button', { name: 'Проверить и сохранить' }))
  await screen.findByRole('alert')
  await userEvent.click(screen.getByRole('button', { name: 'Закрыть' }))
  await userEvent.click(screen.getByRole('button', { name: 'Настройка Telegram' }))
  await screen.findByLabelText('Токен бота')
  await userEvent.type(screen.getByLabelText('Токен бота'), 'wrong')
  await userEvent.click(screen.getByRole('button', { name: 'Проверить и сохранить' }))
  await screen.findByRole('alert')
  expect(screen.getByRole('button', { name: 'Отключить' })).toBeDisabled()
  expect(api.saveTelegramBot.mock.calls[1][1]).toBe(api.saveTelegramBot.mock.calls[0][1])
})
test('401 on retry clears the secret but preserves the unresolved intent', async () => {
  api.saveTelegramBot
    .mockRejectedValueOnce({ kind: 'network' })
    .mockRejectedValueOnce({ kind: 'unauthorized', status: 401 })
  mount()
  await userEvent.click(screen.getByRole('button', { name: 'Настройка Telegram' }))
  await screen.findByLabelText('Токен бота')
  await userEvent.type(screen.getByLabelText('Токен бота'), 'original')
  await userEvent.click(screen.getByRole('button', { name: 'Проверить и сохранить' }))
  await screen.findByRole('alert')
  await userEvent.click(screen.getByRole('button', { name: 'Проверить и сохранить' }))
  await waitFor(() => expect(screen.getByLabelText('Токен бота')).toHaveValue(''))
  expect(screen.getByRole('button', { name: 'Отключить' })).toBeDisabled()
})
test('uncertain disconnect can be retried after bot disappears from status', async () => {
  api.saveTelegramBot.mockRejectedValueOnce({ kind: 'network' }).mockResolvedValueOnce(undefined)
  api.getTelegramStatus
    .mockResolvedValueOnce(status)
    .mockResolvedValue({ ...status, bot: null, botSettingsRevision: 'new' })
  mount()
  await userEvent.click(screen.getByRole('button', { name: 'Настройка Telegram' }))
  await userEvent.click(await screen.findByRole('button', { name: 'Отключить' }))
  await screen.findByRole('alert')
  await userEvent.click(screen.getByRole('button', { name: 'Обновить состояние' }))
  await screen.findByText('Бот не настроен')
  await userEvent.click(screen.getByRole('button', { name: 'Отключить' }))
  expect(api.saveTelegramBot.mock.calls[1]).toEqual([
    { action: 'disconnect', expected_revision: 'r' },
    api.saveTelegramBot.mock.calls[0][1],
  ])
})
test('conflict with failed status refresh does not claim a successful refresh', async () => {
  api.saveTelegramBot.mockRejectedValueOnce({ kind: 'conflict', status: 409, code: 'revision_conflict' })
  api.getTelegramStatus.mockResolvedValueOnce(status).mockRejectedValueOnce({ kind: 'network' })
  mount()
  await userEvent.click(screen.getByRole('button', { name: 'Настройка Telegram' }))
  await screen.findByLabelText('Токен бота')
  await userEvent.type(screen.getByLabelText('Токен бота'), 'secret')
  await userEvent.click(screen.getByRole('button', { name: 'Проверить и сохранить' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('service could not be reached')
})

test('a failed status refresh hides stale guards and candidates while retaining the token', async () => {
  const availableStatus = {
    ...status,
    collector: { ...status.collector, archiveAccess: 'available' },
    quarantine: {
      receiving: { state: 'clear', restrictions: [], checkedAt: '2026-11-23T10:00:00Z' },
      delivery: { state: 'unknown', restrictions: [], checkedAt: null },
    },
  }
  api.getTelegramStatus
    .mockResolvedValueOnce(availableStatus)
    .mockRejectedValueOnce({ kind: 'server', status: 503, code: 'storage_unavailable' })
    .mockResolvedValue(availableStatus)
  vi.mocked(getTelegramCandidates).mockResolvedValue({
    items: [
      {
        botId: null,
        bindingId: 'candidate-1',
        revision: 'r',
        lifecycle: 'active',
        internalChatId: null,
        internalName: null,
        source: false,
        recipient: false,
        currentLink: null,
        historicalLinks: [],
        telegramChatId: '-100',
        telegramTitle: 'Candidate',
        chatType: 'group',
        lastSeenAt: null,
        state: 'unbound',
        sendCapability: 'unknown',
        provenance: null,
      },
    ],
    nextCursor: null,
  })
  mount()
  await userEvent.click(screen.getByRole('button', { name: 'Настройка Telegram' }))
  await screen.findByText('Candidate')
  expect(screen.getByText(/Приём: Ограничения не обнаружены/)).toBeInTheDocument()
  await userEvent.type(screen.getByLabelText('Токен бота'), 'secret')
  await userEvent.click(screen.getByRole('button', { name: 'Обновить состояние' }))
  await screen.findByRole('alert')
  expect(screen.queryByText('Candidate')).not.toBeInTheDocument()
  expect(screen.queryByText(/Приём: Ограничения не обнаружены/)).not.toBeInTheDocument()
  expect(screen.getByText(/диагностика скрыта/)).toBeInTheDocument()
  expect(screen.getByLabelText('Токен бота')).toHaveValue('secret')
  expect(screen.getByRole('button', { name: 'Проверить и сохранить' })).toBeDisabled()
  await userEvent.click(screen.getByRole('button', { name: 'Обновить состояние' }))
  await screen.findByText('Candidate')
  expect(screen.getByLabelText('Токен бота')).toHaveValue('secret')
})
test('same bot token and a different bot ID are distinguished by the write response', async () => {
  api.saveTelegramBot
    .mockResolvedValueOnce({ bot: { ...status.bot, botId: '123' } })
    .mockResolvedValueOnce({ bot: { ...status.bot, botId: '456' } })
  mount()
  await userEvent.click(screen.getByRole('button', { name: 'Настройка Telegram' }))
  await screen.findByText('Test (—, ID: 123)')
  expect(screen.getByText(/Новый токен может принадлежать/)).toHaveTextContent('уже начатый HTTP не отменяется')
  expect(screen.getByText('Ревизия бота: r')).toBeInTheDocument()
  await userEvent.type(screen.getByLabelText('Токен бота'), 'first-secret')
  await userEvent.click(screen.getByRole('button', { name: 'Проверить и сохранить' }))
  expect(await screen.findByText(/новый токен того же bot_id/)).toBeInTheDocument()
  await userEvent.type(screen.getByLabelText('Токен бота'), 'second-secret')
  await userEvent.click(screen.getByRole('button', { name: 'Проверить и сохранить' }))
  expect(await screen.findByText(/Сохранён новый bot_id/)).toHaveTextContent('новый Start')
  expect(JSON.stringify(sessionStorage)).not.toMatch(/first-secret|second-secret/)
})
test('retry after unknown outcome compares with original bot ID rather than refreshed state', async () => {
  api.saveTelegramBot
    .mockRejectedValueOnce({ kind: 'network' })
    .mockResolvedValueOnce({ bot: { ...status.bot, botId: '456' } })
  api.getTelegramStatus
    .mockResolvedValueOnce(status)
    .mockResolvedValue({ ...status, bot: { ...status.bot, botId: '456' }, botSettingsRevision: 'new-revision' })
  mount()
  await userEvent.click(screen.getByRole('button', { name: 'Настройка Telegram' }))
  await screen.findByText('Test (—, ID: 123)')
  await userEvent.type(screen.getByLabelText('Токен бота'), 'sensitive')
  await userEvent.click(screen.getByRole('button', { name: 'Проверить и сохранить' }))
  await screen.findByRole('alert')
  await userEvent.click(screen.getByRole('button', { name: 'Обновить состояние' }))
  await screen.findByText('Test (—, ID: 456)')
  await userEvent.click(screen.getByRole('button', { name: 'Проверить и сохранить' }))
  expect(await screen.findByText(/Сохранён новый bot_id/)).toBeInTheDocument()
  expect(api.saveTelegramBot.mock.calls[1]).toEqual(api.saveTelegramBot.mock.calls[0])
})
test('separately shows unknown receiving with known guards and restricted delivery after restore', async () => {
  api.getTelegramStatus.mockResolvedValue({
    ...status,
    quarantine: {
      receiving: {
        state: 'unknown',
        checkedAt: null,
        restrictions: [
          { scope: 'affected', reason: 'webhook_unconfirmed' },
          { scope: 'instance', reason: 'restore_review' },
        ],
      },
      delivery: {
        state: 'restricted',
        checkedAt: '2026-01-01T00:00:00Z',
        restrictions: [
          { scope: 'instance', reason: 'history_incomplete' },
          { scope: 'instance', reason: 'owner_unconfirmed' },
        ],
      },
    },
  })
  mount()
  await userEvent.click(screen.getByRole('button', { name: 'Настройка Telegram' }))
  const receiving = await screen.findByText(/Приём: Неизвестно/)
  expect(receiving).toHaveTextContent('Затронутая часть: Webhook не подтверждён')
  expect(receiving).toHaveTextContent('Весь экземпляр: Сверка восстановления')
  expect(screen.getByText(/Доставка: Есть ограничения/)).toHaveTextContent('История требует сверки')
  expect(api.saveTelegramBot).not.toHaveBeenCalled()
})
test('503 after a clear status hides stale facts and marks both directions unknown', async () => {
  api.getTelegramStatus
    .mockResolvedValueOnce({
      ...status,
      quarantine: {
        receiving: { state: 'clear', restrictions: [], checkedAt: '2026-01-01T00:00:00Z' },
        delivery: { state: 'clear', restrictions: [], checkedAt: '2026-01-01T00:00:00Z' },
      },
    })
    .mockRejectedValueOnce({ kind: 'server', status: 503 })
  mount()
  await userEvent.click(screen.getByRole('button', { name: 'Настройка Telegram' }))
  await screen.findByText(/Приём: Ограничения не обнаружены/)
  await userEvent.click(screen.getByRole('button', { name: 'Обновить состояние' }))
  await screen.findByRole('alert')
  expect(screen.getByText('Приём: Неизвестно')).toBeInTheDocument()
  expect(screen.getByText('Доставка: Неизвестно')).toBeInTheDocument()
  expect(screen.queryByText(/Ограничения не обнаружены/)).not.toBeInTheDocument()
  expect(screen.queryByText('Test (—, ID: 123)')).not.toBeInTheDocument()
  expect(api.saveTelegramBot).not.toHaveBeenCalled()
})
test('operator guide explains pauses without applying webhook or restore changes', async () => {
  mount()
  await userEvent.click(screen.getByRole('button', { name: 'Настройка Telegram' }))
  await userEvent.click(screen.getByText('Последовательная замена и восстановление'))
  expect(screen.getByText(/Пока остановка не доказана/)).toBeInTheDocument()
  expect(
    screen.getByText(/старое свидетельство само не доказывает|прежнее свидетельство само не доказывает/),
  ).toBeInTheDocument()
  expect(screen.getByText(/неполный независимый журнал не доказывают/)).toBeInTheDocument()
  expect(api.saveTelegramBot).not.toHaveBeenCalled()
})
test.each([403, 422, 503])('a refusal %s of a retry does not erase the earlier unknown change', async (statusCode) => {
  api.saveTelegramBot
    .mockRejectedValueOnce({ kind: 'network' })
    .mockRejectedValueOnce({ kind: statusCode === 403 ? 'forbidden' : 'validation', status: statusCode })
    .mockResolvedValueOnce({ bot: { ...status.bot, botId: '456' } })
  mount()
  await userEvent.click(screen.getByRole('button', { name: 'Настройка Telegram' }))
  await screen.findByLabelText('Токен бота')
  await userEvent.type(screen.getByLabelText('Токен бота'), 'original')
  await userEvent.click(screen.getByRole('button', { name: 'Проверить и сохранить' }))
  await screen.findByRole('alert')
  await userEvent.click(screen.getByRole('button', { name: 'Обновить состояние' }))
  await screen.findByText('Ревизия настройки: r')
  await userEvent.click(screen.getByRole('button', { name: 'Проверить и сохранить' }))
  await waitFor(() => expect(api.saveTelegramBot).toHaveBeenCalledTimes(2))
  expect(screen.getByText(/Результат неизвестен/)).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Закрыть' }))
  await userEvent.click(screen.getByRole('button', { name: 'Настройка Telegram' }))
  await screen.findByLabelText('Токен бота')
  await userEvent.type(screen.getByLabelText('Токен бота'), 'original')
  await userEvent.click(screen.getByRole('button', { name: 'Проверить и сохранить' }))
  await waitFor(() => expect(api.saveTelegramBot).toHaveBeenCalledTimes(3))
  expect(api.saveTelegramBot.mock.calls[2]).toEqual(api.saveTelegramBot.mock.calls[0])
})
test.each([
  [{ kind: 'validation', status: 422, code: 'invalid_bot_token' }, 'Токен не принят'],
  [{ kind: 'server', status: 503, code: 'telegram_unavailable' }, 'Сервис проверки Telegram недоступен'],
  [{ kind: 'conflict', status: 409, code: 'revision_conflict' }, 'Настройка изменилась'],
] as const)('terminal result after an unknown write releases the original intent', async (failure, message) => {
  api.saveTelegramBot
    .mockRejectedValueOnce({ kind: 'network' })
    .mockRejectedValueOnce(failure)
    .mockResolvedValueOnce({ bot: { ...status.bot, botId: '456' } })
  mount()
  await userEvent.click(screen.getByRole('button', { name: 'Настройка Telegram' }))
  await screen.findByLabelText('Токен бота')
  await userEvent.type(screen.getByLabelText('Токен бота'), 'original')
  await userEvent.click(screen.getByRole('button', { name: 'Проверить и сохранить' }))
  await screen.findByRole('alert')
  const firstCall = api.saveTelegramBot.mock.calls[0]
  await userEvent.click(screen.getByRole('button', { name: 'Проверить и сохранить' }))
  await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent(message))
  expect(api.saveTelegramBot.mock.calls[1]).toEqual(firstCall)
  expect(screen.queryByText(/Результат неизвестен/)).not.toBeInTheDocument()
  await userEvent.clear(screen.getByLabelText('Токен бота'))
  await userEvent.type(screen.getByLabelText('Токен бота'), 'new-token')
  await userEvent.click(screen.getByRole('button', { name: 'Проверить и сохранить' }))
  await waitFor(() => expect(api.saveTelegramBot).toHaveBeenCalledTimes(3))
  expect(api.saveTelegramBot.mock.calls[2][1]).not.toBe(firstCall[1])
})
test.each([
  { kind: 'conflict', status: 409, code: 'operation_blocked' },
  { kind: 'conflict', status: 409, code: 'idempotency_conflict' },
  { kind: 'server', status: 503, code: 'storage_unavailable' },
  { kind: 'unknown', status: 422 },
])('nonterminal or malformed retry response retains the unresolved key', async (failure) => {
  api.saveTelegramBot.mockRejectedValueOnce({ kind: 'network' }).mockRejectedValueOnce(failure)
  mount()
  await userEvent.click(screen.getByRole('button', { name: 'Настройка Telegram' }))
  await screen.findByLabelText('Токен бота')
  await userEvent.type(screen.getByLabelText('Токен бота'), 'original')
  await userEvent.click(screen.getByRole('button', { name: 'Проверить и сохранить' }))
  await screen.findByRole('alert')
  await userEvent.click(screen.getByRole('button', { name: 'Проверить и сохранить' }))
  await waitFor(() => expect(api.saveTelegramBot).toHaveBeenCalledTimes(2))
  expect(api.saveTelegramBot.mock.calls[1]).toEqual(api.saveTelegramBot.mock.calls[0])
  expect(screen.getByText(/Результат неизвестен/)).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Отключить' })).toBeDisabled()
})
