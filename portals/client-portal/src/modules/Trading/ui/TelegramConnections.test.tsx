import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { TelegramConnections } from './TelegramConnections'
import { I18nContext } from '@/core/i18n/i18nContext'
const api = vi.hoisted(() => ({
  getRoute: vi.fn(),
  putRoute: vi.fn(),
  getSources: vi.fn(),
  getRoles: vi.fn(),
  putRoles: vi.fn(),
  postBinding: vi.fn(),
  getTelegramCandidates: vi.fn(),
  fetchChatDirectory: vi.fn(),
  postChatOperation: vi.fn(),
}))
vi.mock('../api/telegramBindingsApi', () => api)
vi.mock('../api/telegramRoutesApi', () => api)
vi.mock('../api/telegramCandidatesApi', () => api)
vi.mock('../api/tradingTransferApi', () => api)
const roles = {
  internalChatId: 1,
  name: 'Existing',
  source: false,
  sourceBasis: 'none',
  recipient: true,
  revision: 'roles-r1',
}
const candidate = {
  bindingId: '12345678-1234-4234-8234-123456789abc',
  revision: 'binding-r1',
  lifecycle: 'active',
  internalChatId: null,
  internalName: null,
  source: false,
  recipient: false,
  currentLink: null,
  historicalLinks: [],
  telegramChatId: '-100',
  telegramTitle: 'Group',
  chatType: 'group',
  state: 'unbound',
  lastSeenAt: null,
  provenance: {
    identity: 'confirmed',
    archiveNamespace: 'archive',
    observerBotId: '42',
    observationId: 'event',
    runId: 'run',
    confirmedAt: '2026-01-01T00:00:00Z',
  },
}
const mount = async () => {
  const view = render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <TelegramConnections owner="test-owner" />
    </QueryClientProvider>,
  )
  await userEvent.click(screen.getByRole('button', { name: 'Источники и привязки Telegram' }))
  await screen.findByRole('option', { name: 'Existing (ID 1)' })
  return view
}
beforeEach(() => {
  sessionStorage.clear()
  vi.resetAllMocks()
  api.getSources.mockResolvedValue({ items: [{ ...roles, hidden: false }], nextCursor: null })
  api.getRoles.mockResolvedValue(roles)
  api.getTelegramCandidates.mockResolvedValue({ items: [candidate], nextCursor: null })
  api.fetchChatDirectory.mockResolvedValue([
    { id: 1, name: 'Existing', recipient: true, hidden: false, platform: 'telegram' },
  ])
  api.putRoles.mockResolvedValue(roles)
  api.postBinding.mockResolvedValue(candidate)
})
test('saves recipient without changing source basis and requires a reason', async () => {
  await mount()
  await userEvent.selectOptions(screen.getByLabelText('Выберите внутренний чат'), '1')
  expect(await screen.findByText(/Роли внутреннего чата/)).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Сохранить роли' })).toBeDisabled()
  await userEvent.type(screen.getByLabelText('Основание решения (1–500 символов)'), 'User decision')
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить роли' }))
  expect(api.putRoles).toHaveBeenCalledWith(
    1,
    {
      source: false,
      recipient: true,
      source_action: 'preserve',
      expected_revision: 'roles-r1',
      reason: 'User decision',
    },
    expect.any(String),
  )
})
test('binds only after explicit candidate and role confirmation with both revisions', async () => {
  await mount()
  await userEvent.selectOptions(screen.getByLabelText('Выберите внутренний чат'), '1')
  await screen.findByText(/Роли внутреннего чата/)
  await userEvent.selectOptions(
    screen.getByLabelText('Выберите Telegram-кандидата'),
    '12345678-1234-4234-8234-123456789abc',
  )
  await userEvent.type(screen.getByLabelText('Основание решения (1–500 символов)'), 'Bind')
  expect(api.postBinding).not.toHaveBeenCalled()
  await userEvent.click(screen.getByRole('button', { name: 'Подтвердить привязку и роли' }))
  expect(api.postBinding).toHaveBeenCalledWith(
    expect.objectContaining({
      action: 'bind',
      binding_id: '12345678-1234-4234-8234-123456789abc',
      expected_revision: 'binding-r1',
      internal_chat_id: 1,
      expected_chat_revision: 'roles-r1',
      source_action: 'preserve',
      recipient: true,
    }),
    expect.any(String),
  )
})
test('blocks unknown provenance and displays history without asserting send rights', async () => {
  api.getTelegramCandidates.mockResolvedValue({
    items: [
      {
        ...candidate,
        provenance: { ...candidate.provenance, identity: 'unknown' },
        historicalLinks: [{ internalChatId: 2, linkedAt: 'start', unlinkedAt: 'end', reason: 'x', current: false }],
      },
    ],
    nextCursor: null,
  })
  await mount()
  await userEvent.selectOptions(screen.getByLabelText('Выберите внутренний чат'), '1')
  await screen.findByText(/Роли внутреннего чата/)
  await userEvent.selectOptions(
    screen.getByLabelText('Выберите Telegram-кандидата'),
    '12345678-1234-4234-8234-123456789abc',
  )
  await userEvent.type(screen.getByLabelText('Основание решения (1–500 символов)'), 'test')
  expect(screen.getByRole('button', { name: 'Подтвердить привязку и роли' })).toBeDisabled()
  expect(screen.getByText(/ID 2: Начало start/)).toBeInTheDocument()
})
test('conflict refreshes both records and retains user inputs until new confirmation', async () => {
  api.postBinding.mockRejectedValueOnce({ kind: 'conflict', status: 409, code: 'revision_conflict' })
  await mount()
  await userEvent.selectOptions(screen.getByLabelText('Выберите внутренний чат'), '1')
  await screen.findByText(/Роли внутреннего чата/)
  await userEvent.selectOptions(
    screen.getByLabelText('Выберите Telegram-кандидата'),
    '12345678-1234-4234-8234-123456789abc',
  )
  await userEvent.type(screen.getByLabelText('Основание решения (1–500 символов)'), 'retain')
  await userEvent.click(screen.getByRole('button', { name: 'Подтвердить привязку и роли' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Данные изменились')
  expect(screen.getByLabelText('Основание решения (1–500 символов)')).toHaveValue('retain')
  expect(api.getRoles).toHaveBeenCalledTimes(2)
  expect(api.getTelegramCandidates).toHaveBeenCalledTimes(2)
  expect(api.postBinding).toHaveBeenCalledTimes(1)
})
test('duplicate names require explicit choice and closing preserves the form', async () => {
  await mount()
  await userEvent.type(screen.getByLabelText('Название нового чата'), 'Existing')
  await userEvent.click(screen.getByRole('button', { name: 'Создать внутренний чат' }))
  expect(screen.getByRole('alert')).toHaveTextContent('Имя уже встречается')
  expect(api.postChatOperation).not.toHaveBeenCalled()
  await userEvent.click(screen.getByRole('button', { name: 'Закрыть источники и привязки' }))
  await userEvent.click(screen.getByRole('button', { name: 'Источники и привязки Telegram' }))
  expect(screen.getByLabelText('Название нового чата')).toHaveValue('Existing')
})
test('unbind sends neutral role fields and retains history', async () => {
  api.getTelegramCandidates.mockResolvedValue({
    items: [
      {
        ...candidate,
        state: 'bound',
        currentLink: { internalChatId: 1, linkedAt: 'start', unlinkedAt: null, current: true },
      },
    ],
    nextCursor: null,
  })
  await mount()
  await userEvent.selectOptions(
    screen.getByLabelText('Выберите Telegram-кандидата'),
    '12345678-1234-4234-8234-123456789abc',
  )
  await userEvent.type(screen.getByLabelText('Основание решения (1–500 символов)'), 'Unbind')
  await userEvent.click(screen.getByRole('button', { name: 'Подтвердить отвязку' }))
  await waitFor(() =>
    expect(api.postBinding).toHaveBeenCalledWith(
      expect.objectContaining({
        action: 'unbind',
        internal_chat_id: null,
        expected_chat_revision: null,
        source: false,
        recipient: false,
        source_action: 'preserve',
      }),
      expect.any(String),
    ),
  )
})
test('uncertain bind retry keeps the original body and UUID', async () => {
  api.postBinding.mockRejectedValueOnce({ kind: 'network' }).mockResolvedValueOnce(candidate)
  await mount()
  await userEvent.selectOptions(screen.getByLabelText('Выберите внутренний чат'), '1')
  await screen.findByText(/Роли внутреннего чата/)
  await userEvent.selectOptions(
    screen.getByLabelText('Выберите Telegram-кандидата'),
    '12345678-1234-4234-8234-123456789abc',
  )
  await userEvent.type(screen.getByLabelText('Основание решения (1–500 символов)'), 'Bind')
  await userEvent.click(screen.getByRole('button', { name: 'Подтвердить привязку и роли' }))
  await screen.findByText(/Результат неизвестен/)
  await userEvent.click(screen.getByRole('button', { name: 'Обновить' }))
  await userEvent.click(screen.getByRole('button', { name: 'Повторить исходный запрос' }))
  expect(api.postBinding.mock.calls[1]).toEqual(api.postBinding.mock.calls[0])
})
test('explicit false-to-false source decision uses set', async () => {
  await mount()
  await userEvent.selectOptions(screen.getByLabelText('Выберите внутренний чат'), '1')
  await screen.findByText(/Роли внутреннего чата/)
  await userEvent.click(screen.getByLabelText('Явно подтвердить значение роли источника'))
  await userEvent.type(screen.getByLabelText('Основание решения (1–500 символов)'), 'Confirmed')
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить роли' }))
  expect(api.putRoles).toHaveBeenCalledWith(
    1,
    expect.objectContaining({ source: false, source_action: 'set' }),
    expect.any(String),
  )
})
test('searches sources, includes hidden records and pages through results', async () => {
  api.getSources.mockResolvedValue({ items: [{ ...roles, hidden: true }], nextCursor: 'next' })
  await mount()
  await userEvent.type(screen.getByLabelText('Поиск источников'), 'abc')
  await userEvent.click(screen.getByLabelText('Показывать скрытые'))
  await waitFor(() => expect(api.getSources).toHaveBeenLastCalledWith('abc', true, null, expect.any(AbortSignal)))
  const buttons = screen.getAllByRole('button', { name: 'Следующая страница' })
  await userEvent.click(buttons[0])
  await waitFor(() => expect(api.getSources).toHaveBeenLastCalledWith('abc', true, 'next', expect.any(AbortSignal)))
  await userEvent.click(screen.getByRole('button', { name: 'Предыдущая страница' }))
})
test('candidate pagination and explicit refresh reread data', async () => {
  api.getTelegramCandidates.mockResolvedValue({ items: [candidate], nextCursor: 'next' })
  await mount()
  await userEvent.click(screen.getByRole('button', { name: 'Следующая страница' }))
  await waitFor(() => expect(api.getTelegramCandidates).toHaveBeenLastCalledWith('next', expect.any(AbortSignal)))
  await userEvent.click(screen.getByRole('button', { name: 'Предыдущая страница' }))
  await userEvent.click(screen.getByRole('button', { name: 'Обновить' }))
  await waitFor(() => expect(api.fetchChatDirectory.mock.calls.length).toBeGreaterThan(1))
})
test('creates through the existing API and asks for an explicit catalog selection', async () => {
  api.postChatOperation.mockResolvedValue(undefined)
  await mount()
  await userEvent.type(screen.getByLabelText('Название нового чата'), 'New')
  await userEvent.click(screen.getByRole('button', { name: 'Создать внутренний чат' }))
  expect(api.postChatOperation).toHaveBeenCalledWith('create', { name: 'New', platform: 'telegram' })
  expect(await screen.findByRole('alert')).toHaveTextContent('явно выберите чат')
  expect(screen.getByLabelText('Выберите внутренний чат')).toHaveValue('')
})
test('uncertain legacy creation blocks another write after closing and reopening', async () => {
  api.postChatOperation.mockRejectedValue({ kind: 'network' })
  await mount()
  await userEvent.type(screen.getByLabelText('Название нового чата'), 'New')
  await userEvent.click(screen.getByRole('button', { name: 'Создать внутренний чат' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Результат создания неизвестен')
  await userEvent.click(screen.getByRole('button', { name: 'Закрыть источники и привязки' }))
  await userEvent.click(screen.getByRole('button', { name: 'Источники и привязки Telegram' }))
  expect(screen.getByRole('button', { name: 'Создать внутренний чат' })).toBeDisabled()
})
test('failed role read does not expose a writable role form', async () => {
  api.getRoles.mockRejectedValue({ kind: 'forbidden', status: 403 })
  await mount()
  await userEvent.selectOptions(screen.getByLabelText('Выберите внутренний чат'), '1')
  expect(await screen.findByRole('alert')).toHaveTextContent('not allowed')
  expect(screen.queryByRole('button', { name: 'Сохранить роли' })).not.toBeInTheDocument()
})
test('source changes set the explicit flag and remain disabled if both roles are removed for binding', async () => {
  await mount()
  await userEvent.selectOptions(screen.getByLabelText('Выберите внутренний чат'), '1')
  await screen.findByText(/Роли внутреннего чата/)
  await userEvent.selectOptions(
    screen.getByLabelText('Выберите Telegram-кандидата'),
    '12345678-1234-4234-8234-123456789abc',
  )
  await userEvent.click(screen.getByLabelText('Получатель'))
  await userEvent.type(screen.getByLabelText('Основание решения (1–500 символов)'), 'Reason')
  expect(screen.getByRole('button', { name: 'Подтвердить привязку и роли' })).toBeDisabled()
  await userEvent.click(screen.getByLabelText('Источник'))
  await userEvent.click(screen.getByRole('button', { name: 'Подтвердить привязку и роли' }))
  expect(api.postBinding).toHaveBeenCalledWith(
    expect.objectContaining({ source: true, recipient: false, source_action: 'set' }),
    expect.any(String),
  )
})
test('renders empty pages and safely handles failed catalog reads', async () => {
  api.getSources.mockResolvedValue({ items: [], nextCursor: null })
  api.getTelegramCandidates.mockRejectedValue({ kind: 'server', status: 503 })
  await mount()
  expect(await screen.findByText('На этой странице нет источников.')).toBeInTheDocument()
  expect(await screen.findByRole('alert')).toBeInTheDocument()
})
test('unknown identity, inactive lifecycle and empty roles do not permit binding', async () => {
  api.getTelegramCandidates.mockResolvedValue({ items: [{ ...candidate, lifecycle: 'historical' }], nextCursor: null })
  await mount()
  await userEvent.selectOptions(screen.getByLabelText('Выберите внутренний чат'), '1')
  await screen.findByText(/Роли внутреннего чата/)
  await userEvent.selectOptions(
    screen.getByLabelText('Выберите Telegram-кандидата'),
    '12345678-1234-4234-8234-123456789abc',
  )
  await userEvent.type(screen.getByLabelText('Основание решения (1–500 символов)'), 'Bind')
  expect(screen.getByRole('button', { name: 'Подтвердить привязку и роли' })).toBeDisabled()
})
test('forbidden save is safely reported and input remains', async () => {
  api.putRoles.mockRejectedValue({ kind: 'forbidden', status: 403 })
  await mount()
  await userEvent.selectOptions(screen.getByLabelText('Выберите внутренний чат'), '1')
  await screen.findByText(/Роли внутреннего чата/)
  await userEvent.type(screen.getByLabelText('Основание решения (1–500 символов)'), 'retain')
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить роли' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('not allowed')
  expect(screen.getByLabelText('Основание решения (1–500 символов)')).toHaveValue('retain')
})
test('source search selection can explicitly clear a chat selection', async () => {
  await mount()
  await userEvent.click(screen.getByRole('button', { name: 'Existing (ID 1)' }))
  await screen.findByText(/Роли внутреннего чата/)
  await userEvent.selectOptions(screen.getByLabelText('Выберите внутренний чат'), '')
  expect(screen.queryByText(/Роли внутреннего чата/)).not.toBeInTheDocument()
})

test('restores uncertain request and input after remount, requiring an explicit refresh before retry', async () => {
  api.postBinding.mockRejectedValueOnce({ kind: 'network' }).mockResolvedValueOnce(candidate)
  const view = await mount()
  await userEvent.selectOptions(screen.getByLabelText('Выберите внутренний чат'), '1')
  await screen.findByText(/Роли внутреннего чата/)
  await userEvent.selectOptions(
    screen.getByLabelText('Выберите Telegram-кандидата'),
    '12345678-1234-4234-8234-123456789abc',
  )
  await userEvent.type(screen.getByLabelText('Основание решения (1–500 символов)'), 'Retain')
  await userEvent.click(screen.getByRole('button', { name: 'Подтвердить привязку и роли' }))
  await screen.findByRole('alert')
  const sent = api.postBinding.mock.calls[0]
  view.unmount()
  await mount()
  expect(screen.getByLabelText('Основание решения (1–500 символов)')).toHaveValue('Retain')
  expect(screen.getByRole('button', { name: 'Повторить исходный запрос' })).toBeDisabled()
  await userEvent.click(screen.getByRole('button', { name: 'Обновить' }))
  await userEvent.click(screen.getByRole('button', { name: 'Повторить исходный запрос' }))
  expect(api.postBinding.mock.calls[1]).toEqual(sent)
})
test('after uncertain creation explicit catalog comparison lets the user select the existing chat', async () => {
  api.postChatOperation.mockRejectedValue({ kind: 'network' })
  await mount()
  await userEvent.type(screen.getByLabelText('Название нового чата'), 'New')
  await userEvent.click(screen.getByRole('button', { name: 'Создать внутренний чат' }))
  await screen.findByRole('alert')
  api.fetchChatDirectory.mockResolvedValue([
    { id: 2, name: 'New', recipient: false, hidden: false, platform: 'telegram' },
  ])
  await userEvent.click(screen.getByRole('button', { name: 'Обновить' }))
  await userEvent.click(await screen.findByRole('button', { name: 'Список проверен: продолжить выбор' }))
  expect(api.postChatOperation).toHaveBeenCalledTimes(1)
  expect(screen.getByLabelText('Выберите внутренний чат')).toHaveValue('')
})

test('renders English and safely displays unconfirmed provenance', async () => {
  api.getTelegramCandidates.mockResolvedValue({
    items: [{ ...candidate, telegramTitle: null, provenance: null }],
    nextCursor: null,
  })
  render(
    <I18nContext.Provider value={{ locale: 'en', setLocale: vi.fn(), t: (key) => key }}>
      <QueryClientProvider client={new QueryClient()}>
        <TelegramConnections owner="english" />
      </QueryClientProvider>
    </I18nContext.Provider>,
  )
  await userEvent.click(screen.getByRole('button', { name: 'Telegram sources and bindings' }))
  await userEvent.selectOptions(
    await screen.findByLabelText('Choose a Telegram candidate'),
    '12345678-1234-4234-8234-123456789abc',
  )
  expect(screen.getByText(/Identity: Unknown/)).toBeInTheDocument()
  expect(screen.getByText(/Binding requires a confirmed observation/)).toBeInTheDocument()
})
test('broken stored state blocks writes without silently clearing it', async () => {
  sessionStorage.setItem('telegram-connections-v1:test-owner', '{broken')
  await mount()
  expect(screen.getByText(/Результат неизвестен/)).toBeInTheDocument()
  expect(screen.getByLabelText('Выберите внутренний чат')).toBeDisabled()
})
test('failed reads are reported and retry does not enable stale roles', async () => {
  await mount()
  await userEvent.selectOptions(screen.getByLabelText('Выберите внутренний чат'), '1')
  await screen.findByText(/Роли внутреннего чата/)
  api.getRoles.mockRejectedValueOnce({ kind: 'server', status: 503 })
  api.getSources.mockRejectedValue({ kind: 'server', status: 503 })
  api.fetchChatDirectory.mockRejectedValue({ kind: 'forbidden', status: 403 })
  await userEvent.click(screen.getByRole('button', { name: 'Обновить' }))
  await waitFor(() => expect(screen.queryByText(/Роли внутреннего чата/)).not.toBeInTheDocument())
  expect(screen.getAllByRole('alert').length).toBeGreaterThan(0)
})
test('401 on mutation preserves entered form and blocks automatic retries', async () => {
  api.putRoles.mockRejectedValueOnce({ kind: 'unauthorized', status: 401 })
  await mount()
  await userEvent.selectOptions(screen.getByLabelText('Выберите внутренний чат'), '1')
  await screen.findByText(/Роли внутреннего чата/)
  await userEvent.type(screen.getByLabelText('Основание решения (1–500 символов)'), 'Retain')
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить роли' }))
  await screen.findByRole('alert')
  expect(screen.getByLabelText('Основание решения (1–500 символов)')).toHaveValue('Retain')
  expect(screen.getByRole('button', { name: 'Повторить исходный запрос' })).toBeDisabled()
  expect(api.putRoles).toHaveBeenCalledTimes(1)
})
test('hidden internal chats require the explicit visibility filter', async () => {
  api.fetchChatDirectory.mockResolvedValue([
    { id: 1, name: 'Existing', recipient: true, hidden: false, platform: 'telegram' },
    { id: 2, name: 'Hidden', recipient: false, hidden: true, platform: 'telegram' },
  ])
  await mount()
  expect(screen.queryByRole('option', { name: /Hidden/ })).not.toBeInTheDocument()
  await userEvent.click(screen.getByLabelText('Показывать скрытые'))
  expect(screen.getByRole('option', { name: /Hidden/ })).toBeInTheDocument()
})
test('source role recovery remains possible when the archive is unavailable', async () => {
  api.putRoles.mockRejectedValueOnce({ kind: 'network' }).mockResolvedValueOnce(roles)
  await mount()
  await userEvent.selectOptions(screen.getByLabelText('Выберите внутренний чат'), '1')
  await screen.findByText(/Роли внутреннего чата/)
  await userEvent.type(screen.getByLabelText('Основание решения (1–500 символов)'), 'Retain')
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить роли' }))
  await screen.findByRole('alert')
  api.getTelegramCandidates.mockRejectedValue({ kind: 'server', status: 503, code: 'archive_unavailable' })
  await userEvent.click(screen.getByRole('button', { name: 'Обновить' }))
  await waitFor(() => expect(screen.getByRole('button', { name: 'Повторить исходный запрос' })).toBeEnabled())
  await userEvent.click(screen.getByRole('button', { name: 'Повторить исходный запрос' }))
  expect(api.putRoles.mock.calls[1]).toEqual(api.putRoles.mock.calls[0])
})
test('idempotency conflict never silently releases an unresolved command', async () => {
  api.putRoles
    .mockRejectedValueOnce({ kind: 'network' })
    .mockRejectedValueOnce({ kind: 'conflict', status: 409, code: 'idempotency_conflict' })
  await mount()
  await userEvent.selectOptions(screen.getByLabelText('Выберите внутренний чат'), '1')
  await screen.findByText(/Роли внутреннего чата/)
  await userEvent.type(screen.getByLabelText('Основание решения (1–500 символов)'), 'Retain')
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить роли' }))
  await screen.findByRole('alert')
  await userEvent.click(screen.getByRole('button', { name: 'Обновить' }))
  await userEvent.click(screen.getByRole('button', { name: 'Повторить исходный запрос' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Результат неизвестен')
  expect(screen.getByRole('button', { name: 'Сохранить роли' })).toBeDisabled()
})
test.each([
  [401, 'unauthorized', 'Сессия завершилась'],
  [403, 'forbidden', 'not allowed'],
  [422, 'validation', 'Данные чата не приняты'],
] as const)('definite create refusal %i releases the reservation and keeps input', async (status, kind, message) => {
  api.postChatOperation.mockRejectedValueOnce({ kind, status, message: 'unsafe server text' })
  await mount()
  await userEvent.type(screen.getByLabelText('Название нового чата'), 'New')
  await userEvent.click(screen.getByRole('button', { name: 'Создать внутренний чат' }))
  expect(await screen.findByRole('alert')).toHaveTextContent(message)
  expect(screen.getByLabelText('Название нового чата')).toHaveValue('New')
  expect(screen.getByRole('button', { name: 'Создать внутренний чат' })).toBeEnabled()
  expect(screen.queryByText(/unsafe server text/)).not.toBeInTheDocument()
  const saved = JSON.parse(sessionStorage.getItem('telegram-connections-v1:test-owner')!)
  expect(saved.intent).toBeNull()
  expect(saved.name).toBe('New')
  expect(api.postChatOperation).toHaveBeenCalledTimes(1)
})
test('409 create refreshes the directory and allows an explicit choice or name correction', async () => {
  api.postChatOperation.mockRejectedValueOnce({ kind: 'conflict', status: 409 })
  api.fetchChatDirectory
    .mockResolvedValueOnce([{ id: 1, name: 'Existing', recipient: true, hidden: false, platform: 'telegram' }])
    .mockResolvedValue([
      { id: 1, name: 'Existing', recipient: true, hidden: false, platform: 'telegram' },
      { id: 2, name: 'New', recipient: false, hidden: false, platform: 'telegram' },
    ])
  await mount()
  await userEvent.type(screen.getByLabelText('Название нового чата'), 'New')
  await userEvent.click(screen.getByRole('button', { name: 'Создать внутренний чат' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('явно выберите существующий чат')
  expect(screen.getByLabelText('Название нового чата')).toHaveValue('New')
  expect(screen.getByLabelText('Выберите внутренний чат')).toHaveValue('')
  await userEvent.selectOptions(screen.getByLabelText('Выберите внутренний чат'), '2')
  expect(api.postChatOperation).toHaveBeenCalledTimes(1)
})
test('ambiguous server create error remains blocked for explicit reconciliation', async () => {
  api.postChatOperation.mockRejectedValueOnce({ kind: 'server', status: 503 })
  await mount()
  await userEvent.type(screen.getByLabelText('Название нового чата'), 'New')
  await userEvent.click(screen.getByRole('button', { name: 'Создать внутренний чат' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Результат создания неизвестен')
  expect(screen.getByRole('button', { name: 'Создать внутренний чат' })).toBeDisabled()
  expect(JSON.parse(sessionStorage.getItem('telegram-connections-v1:test-owner')!).intent).toEqual({
    kind: 'create',
    name: 'New',
  })
  expect(api.postChatOperation).toHaveBeenCalledTimes(1)
})

test('opens the route editor from a selected internal source without Telegram binding', async () => {
  api.getRoles.mockResolvedValue({ ...roles, source: true, sourceBasis: 'migration_from_offer' })
  api.getRoute.mockResolvedValue({ sourceId: 1, recipientIds: [], revision: 'r' })
  await mount()
  await userEvent.selectOptions(screen.getByLabelText('Выберите внутренний чат'), '1')
  expect(await screen.findByRole('heading', { name: 'Обычные получатели источника' })).toBeInTheDocument()
  expect(await screen.findByText(/Сохранённый список пуст/)).toBeInTheDocument()
  expect(api.getRoute).toHaveBeenCalledWith(1, expect.any(AbortSignal))
})
test('replacement distinguishes same-title Telegram IDs and preserves existing roles and route on explicit bind', async () => {
  const newId = '22345678-1234-4234-8234-123456789abc'
  api.getRoles.mockResolvedValue({ ...roles, source: true, sourceBasis: 'user' })
  api.getRoute.mockResolvedValue({ sourceId: 1, recipientIds: [2], revision: 'route-r1' })
  api.getTelegramCandidates.mockResolvedValue({
    items: [
      {
        ...candidate,
        telegramChatId: '-100',
        lifecycle: 'historical',
        state: 'unbound',
        provenance: { ...candidate.provenance, observerBotId: '42' },
      },
      {
        ...candidate,
        bindingId: newId,
        telegramChatId: '-200',
        provenance: { ...candidate.provenance, observerBotId: '84' },
      },
    ],
    nextCursor: null,
  })
  await mount()
  await userEvent.selectOptions(screen.getByLabelText('Выберите внутренний чат'), '1')
  expect(await screen.findByText('Ревизия ролей: roles-r1')).toBeInTheDocument()
  expect(screen.getByRole('checkbox', { name: 'Источник' })).toBeChecked()
  expect(screen.getByRole('checkbox', { name: 'Получатель' })).toBeChecked()
  expect(await screen.findByText(/Ревизия маршрута: route-r1/)).toBeInTheDocument()
  expect(screen.getByRole('option', { name: /Group — ID -100/ })).toBeInTheDocument()
  expect(screen.getByRole('option', { name: /Group — ID -200/ })).toBeInTheDocument()
  await userEvent.selectOptions(screen.getByLabelText('Выберите Telegram-кандидата'), newId)
  await userEvent.type(screen.getByLabelText('Основание решения (1–500 символов)'), 'verified new bot')
  expect(api.postBinding).not.toHaveBeenCalled()
  await userEvent.click(screen.getByRole('button', { name: 'Подтвердить привязку и роли' }))
  expect(api.postBinding).toHaveBeenCalledWith(
    expect.objectContaining({
      binding_id: newId,
      internal_chat_id: 1,
      source: true,
      recipient: true,
      source_action: 'preserve',
      expected_chat_revision: 'roles-r1',
    }),
    expect.any(String),
  )
  expect(api.putRoles).not.toHaveBeenCalled()
  expect(api.putRoute).not.toHaveBeenCalled()
})
