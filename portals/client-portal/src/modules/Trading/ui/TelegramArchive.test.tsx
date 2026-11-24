import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { I18nContext } from '@/core/i18n/i18nContext'
import { TelegramArchive } from './TelegramArchive'
const api = vi.hoisted(() => ({
  getArchives: vi.fn(),
  getArchiveBindings: vi.fn(),
  getArchiveMessages: vi.fn(),
  getArchiveConflicts: vi.fn(),
  downloadArchiveFile: vi.fn(),
}))
vi.mock('../api/telegramArchiveApi', () => api)
const ns = '12345678-1234-4234-8234-123456789abc'
const candidate = {
  bindingId: 'binding',
  botId: null,
  revision: 'r',
  lifecycle: 'active',
  internalChatId: 2,
  internalName: 'B',
  source: true,
  recipient: false,
  currentLink: { internalChatId: 2, linkedAt: '2026-02-01T00:00:00Z', unlinkedAt: null, current: true },
  historicalLinks: [
    {
      internalChatId: 1,
      linkedAt: '2026-01-01T00:00:00Z',
      unlinkedAt: '2026-01-15T00:00:00Z',
      reason: 'test',
      current: false,
    },
  ],
  telegramChatId: '-100',
  telegramTitle: 'Group',
  chatType: 'group',
  lastSeenAt: null,
  state: 'bound',
  sendCapability: 'unknown',
  provenance: null,
}
const file = {
  fileId: 'file',
  fileVersionRef: 'version',
  name: 'a.txt',
  mimeType: 'text/plain',
  sizeBytes: 3,
  sha256: 'hash',
  state: 'saved',
}
const msg = {
  observationId: 'event',
  messageRef: 'ref',
  archiveNamespace: ns,
  telegramChatId: '-100',
  messageId: '9007199254740993',
  updateId: '9007199254740994',
  eventKind: 'message',
  revision: 'r',
  originalAt: '2026-01-10T00:00:00Z',
  editAt: null,
  receivedAt: '2026-02-10T00:00:00Z',
  currentVersion: true,
  currentVersionConfidence: 'preliminary',
  conflict: 'detected',
  provenance: { identity: 'unknown', observerBotId: 'not-confirmed', runId: null },
  author: 'Author',
  text: 'Original <script>unsafe</script>',
  replyMessageId: null,
  mediaGroupId: null,
  files: [file],
  completeness: 'partial',
}
const archive = {
  archiveNamespace: ns,
  botId: null,
  label: 'Archive',
  role: 'active',
  access: 'available',
  historyComplete: false,
}
const mount = () =>
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <TelegramArchive />
    </QueryClientProvider>,
  )
async function open() {
  const view = mount()
  await userEvent.click(screen.getByRole('button', { name: 'Входящие Telegram' }))
  await screen.findByLabelText('Выберите архив')
  await userEvent.selectOptions(screen.getByLabelText('Выберите архив'), ns)
  await screen.findByLabelText('Выберите внешний чат / привязку')
  await userEvent.selectOptions(screen.getByLabelText('Выберите внешний чат / привязку'), 'binding')
  return view
}
beforeEach(() => {
  vi.resetAllMocks()
  api.getArchives.mockResolvedValue([archive])
  api.getArchiveBindings.mockResolvedValue({ items: [candidate], nextCursor: null })
  api.getArchiveMessages.mockResolvedValue({ items: [msg], nextCursor: null, coverage: 'partial' })
  api.getArchiveConflicts.mockResolvedValue({
    originalSha256: 'hash-original',
    originalUpdateJson: '{"id":9007199254740993}',
    alternatives: [{ sha256: 'hash-alt', receivedAt: '2026-01-01T00:00:00Z', updateJson: '<script>bad</script>' }],
    nextCursor: null,
  })
  api.downloadArchiveFile.mockResolvedValue(new Blob(['abc']))
})
test('shows provenance, version, IDs and separate periods without inferring source history', async () => {
  await open()
  expect(await screen.findByText(/9007199254740993/)).toBeInTheDocument()
  expect(screen.getByText(/Прошлая связь: Внутренний чат 1/)).toBeInTheDocument()
  expect(screen.getByText(/Текущая связь: Внутренний чат 2/)).toBeInTheDocument()
  expect(screen.getByText(/Внутренний чат 1: Время попадает/)).toBeInTheDocument()
  expect(screen.getByText(/Внутренний чат 2: Время вне периода/)).toBeInTheDocument()
  expect(screen.getByText(/Происхождение события не подтверждено/)).toBeInTheDocument()
  expect(screen.queryByText(/not-confirmed/)).not.toBeInTheDocument()
  expect(screen.getByText('Original <script>unsafe</script>')).toBeInTheDocument()
  expect(document.querySelector('script')).toBeNull()
})
test('unknown time and edits are not attributed using receipt time', async () => {
  api.getArchiveMessages.mockResolvedValue({
    items: [
      { ...msg, originalAt: null, conflict: 'unknown', files: [] },
      {
        ...msg,
        observationId: 'edit',
        eventKind: 'edited_message',
        editAt: '2026-02-05T00:00:00Z',
        originalAt: '2026-01-10T00:00:00Z',
        files: [],
      },
    ],
    nextCursor: null,
    coverage: 'unknown',
  })
  await open()
  expect(await screen.findAllByText(/Время события неизвестно/)).toHaveLength(2)
  expect(screen.getByText(/Внутренний чат 2: Время попадает/)).toBeInTheDocument()
  expect(screen.getAllByText(/известных файлов не обнаружено/)).toHaveLength(2)
})
test('conflict displays raw evidence as text and supports close', async () => {
  await open()
  await userEvent.click(await screen.findByRole('button', { name: 'Открыть доказательства конфликта' }))
  expect(await screen.findByText('{"id":9007199254740993}')).toBeInTheDocument()
  expect(screen.getByText('<script>bad</script>')).toBeInTheDocument()
  expect(document.querySelector('script')).toBeNull()
  await userEvent.click(screen.getByRole('button', { name: 'Закрыть доказательства' }))
  expect(screen.queryByText('<script>bad</script>')).not.toBeInTheDocument()
})
test('only verified saved files can be downloaded using their version', async () => {
  api.getArchiveMessages.mockResolvedValue({
    items: [
      {
        ...msg,
        files: [
          file,
          { ...file, fileId: null, fileVersionRef: null, name: 'pending', state: 'pending' },
          { ...file, name: 'corrupt', state: 'corrupt' },
        ],
      },
    ],
    nextCursor: null,
    coverage: 'partial',
  })
  const create = vi.fn(() => 'blob:test')
  const revoke = vi.fn()
  URL.createObjectURL = create
  URL.revokeObjectURL = revoke
  const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
  await open()
  const buttons = await screen.findAllByRole('button', { name: 'Скачать проверенную версию' })
  expect(buttons).toHaveLength(1)
  await userEvent.click(buttons[0])
  await waitFor(() =>
    expect(api.downloadArchiveFile).toHaveBeenCalledWith('event', 'file', ns, 'version', expect.any(AbortSignal)),
  )
  expect(create).toHaveBeenCalled()
  expect(revoke).toHaveBeenCalledWith('blob:test')
  click.mockRestore()
})
test('unavailable archive differs from empty history and does not request events', async () => {
  api.getArchives.mockResolvedValue([{ ...archive, access: 'unavailable' }])
  await open()
  expect(screen.getByText(/Архив недоступен/)).toBeInTheDocument()
  expect(api.getArchiveMessages).not.toHaveBeenCalled()
  expect(screen.queryByText(/На этой странице нет наблюдений/)).not.toBeInTheDocument()
})
test('message error is not an empty history and refresh retries', async () => {
  api.getArchiveMessages
    .mockRejectedValueOnce({ kind: 'server', status: 503 })
    .mockResolvedValueOnce({ items: [], nextCursor: null, coverage: 'unknown' })
  await open()
  expect(await screen.findByRole('alert')).toBeInTheDocument()
  expect(screen.queryByText(/На этой странице нет наблюдений/)).not.toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Начать выборку заново' }))
  expect(await screen.findByText(/На этой странице нет наблюдений/)).toBeInTheDocument()
})
test('pages restart and date filter retains explicit boundaries', async () => {
  api.getArchiveMessages.mockResolvedValue({ items: [msg], nextCursor: 'next', coverage: 'partial' })
  await open()
  await screen.findByText(/9007199254740993/)
  await userEvent.click(screen.getByRole('button', { name: 'Следующая страница' }))
  await waitFor(() => expect(api.getArchiveMessages.mock.calls.some((call) => call[3] === 'next')).toBe(true))
  await userEvent.click(screen.getByRole('button', { name: 'Начать выборку заново' }))
  await waitFor(() => expect(api.getArchiveMessages.mock.calls.at(-1)?.[3]).toBe(null))
  await userEvent.type(screen.getByLabelText('Дата с'), '2026-03-01')
  await userEvent.type(screen.getByLabelText('Дата по'), '2026-02-01')
  expect(screen.getByRole('alert')).toHaveTextContent('Начало периода позже окончания')
})
test('English archive empty state and safe error', async () => {
  api.getArchives.mockResolvedValue([])
  render(
    <I18nContext.Provider value={{ locale: 'en', setLocale: vi.fn(), t: (key) => key }}>
      <QueryClientProvider client={new QueryClient()}>
        <TelegramArchive />
      </QueryClientProvider>
    </I18nContext.Provider>,
  )
  await userEvent.click(screen.getByRole('button', { name: 'Telegram incoming' }))
  expect(await screen.findByText('No archives are registered.')).toBeInTheDocument()
})
test('source-specific view asks for historical links of the selected internal chat', async () => {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <TelegramArchive internalChatId={1} />
    </QueryClientProvider>,
  )
  await userEvent.click(screen.getByRole('button', { name: 'Входящие Telegram' }))
  await screen.findByLabelText('Выберите архив')
  await userEvent.selectOptions(screen.getByLabelText('Выберите архив'), ns)
  await screen.findByLabelText('Выберите внешний чат / привязку')
  expect(api.getArchiveBindings).toHaveBeenCalledWith(ns, null, expect.any(AbortSignal), 1)
})
test('unbound candidate is viewable without invented linkage or identity', async () => {
  api.getArchiveBindings.mockResolvedValue({
    items: [
      {
        ...candidate,
        currentLink: null,
        historicalLinks: [],
        internalChatId: null,
        internalName: null,
        state: 'unbound',
      },
    ],
    nextCursor: null,
  })
  await open()
  expect(await screen.findByText('Связь не установлена; это кандидат архива.')).toBeInTheDocument()
  expect(await screen.findByText(/9007199254740993/)).toBeInTheDocument()
  expect(screen.queryByText(/Время попадает в период/)).not.toBeInTheDocument()
})
test('binding read error is not an empty list and can be retried', async () => {
  api.getArchiveBindings
    .mockRejectedValueOnce({ kind: 'forbidden', status: 403 })
    .mockResolvedValueOnce({ items: [candidate], nextCursor: null })
  mount()
  await userEvent.click(screen.getByRole('button', { name: 'Входящие Telegram' }))
  await screen.findByLabelText('Выберите архив')
  await userEvent.selectOptions(screen.getByLabelText('Выберите архив'), ns)
  expect(await screen.findByRole('alert')).toBeInTheDocument()
  expect(screen.queryByText('На этой странице нет чатов.')).not.toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Начать выборку заново' }))
  expect(await screen.findByLabelText('Выберите внешний чат / привязку')).toBeInTheDocument()
})
test('download failure reveals only a safe localized message', async () => {
  api.downloadArchiveFile.mockRejectedValue({ kind: 'forbidden', status: 403, message: 'secret path' })
  await open()
  await userEvent.click(await screen.findByRole('button', { name: 'Скачать проверенную версию' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Файл не удалось получить')
  expect(screen.queryByText(/secret path/)).not.toBeInTheDocument()
})
test('archive read 503 hides stale candidates rather than reporting an empty archive', async () => {
  api.getArchives.mockResolvedValueOnce([archive]).mockRejectedValueOnce({ kind: 'server', status: 503 })
  await open()
  await screen.findByText(/9007199254740993/)
  await userEvent.click(screen.getByRole('button', { name: 'Повторить чтение' }))
  expect(await screen.findByRole('alert')).toBeInTheDocument()
  expect(screen.queryByText(/9007199254740993/)).not.toBeInTheDocument()
  expect(screen.queryByText(/нет наблюдений/)).not.toBeInTheDocument()
})
test('paginates chat bindings and can go back without merging archives', async () => {
  api.getArchiveBindings.mockImplementation(async (_namespace, cursor) =>
    cursor === null
      ? { items: [candidate], nextCursor: 'next' }
      : { items: [{ ...candidate, bindingId: 'second', telegramTitle: null }], nextCursor: null },
  )
  mount()
  await userEvent.click(screen.getByRole('button', { name: 'Входящие Telegram' }))
  await screen.findByLabelText('Выберите архив')
  await userEvent.selectOptions(screen.getByLabelText('Выберите архив'), ns)
  await userEvent.click(await screen.findByRole('button', { name: 'Следующая страница' }))
  await screen.findByRole('option', { name: /second/ })
  await userEvent.click(screen.getByRole('button', { name: 'Предыдущая страница' }))
  expect(await screen.findByRole('option', { name: /binding/ })).toBeInTheDocument()
})
test('conflict evidence paginates, handles an unavailable page and restarts', async () => {
  const first = { originalSha256: 'hash', originalUpdateJson: '{}', alternatives: [], nextCursor: 'next' }
  api.getArchiveConflicts
    .mockResolvedValueOnce(first)
    .mockRejectedValueOnce({ kind: 'server', status: 503 })
    .mockResolvedValue(first)
  await open()
  await userEvent.click(await screen.findByRole('button', { name: 'Открыть доказательства конфликта' }))
  await screen.findByText('На этой странице альтернатив нет.')
  const conflict = screen.getByText('Оригинал').closest('section')!
  await userEvent.click(within(conflict).getByRole('button', { name: 'Следующая страница' }))
  expect(await within(conflict).findByRole('alert')).toBeInTheDocument()
  await userEvent.click(within(conflict).getByRole('button', { name: 'Начать выборку заново' }))
  expect(await within(conflict).findByText('На этой странице альтернатив нет.')).toBeInTheDocument()
})
test('conflict evidence goes to the next and previous page', async () => {
  api.getArchiveConflicts.mockResolvedValue({
    originalSha256: 'hash',
    originalUpdateJson: '{}',
    alternatives: [],
    nextCursor: 'next',
  })
  await open()
  await userEvent.click(await screen.findByRole('button', { name: 'Открыть доказательства конфликта' }))
  const conflict = screen.getByText('Оригинал').closest('section')!
  await userEvent.click(within(conflict).getByRole('button', { name: 'Следующая страница' }))
  await waitFor(() => expect(api.getArchiveConflicts.mock.calls.some((call) => call[2] === 'next')).toBe(true))
  await userEvent.click(within(conflict).getByRole('button', { name: 'Предыдущая страница' }))
  await waitFor(() => expect(api.getArchiveConflicts.mock.calls.at(-1)?.[2]).toBe(null))
})
test('message pagination allows returning to the previous page', async () => {
  api.getArchiveMessages.mockResolvedValue({ items: [msg], nextCursor: 'next', coverage: 'partial' })
  await open()
  await screen.findByText(/9007199254740993/)
  await userEvent.click(screen.getByRole('button', { name: 'Следующая страница' }))
  await waitFor(() => expect(api.getArchiveMessages.mock.calls.at(-1)?.[3]).toBe('next'))
  await userEvent.click(screen.getByRole('button', { name: 'Предыдущая страница' }))
  await waitFor(() => expect(api.getArchiveMessages.mock.calls.at(-1)?.[3]).toBe(null))
})
test('confirmed provenance and absent metadata are shown without guessing', async () => {
  api.getArchiveBindings.mockResolvedValue({
    items: [{ ...candidate, botId: '42', provenance: { identity: 'confirmed' } }],
    nextCursor: null,
  })
  api.getArchiveMessages.mockResolvedValue({
    items: [
      {
        ...msg,
        author: null,
        replyMessageId: null,
        mediaGroupId: null,
        text: null,
        currentVersion: false,
        currentVersionConfidence: 'confirmed_order',
        conflict: 'none_observed',
        provenance: { identity: 'confirmed', observerBotId: null, runId: null },
        files: [
          {
            ...file,
            fileId: null,
            fileVersionRef: null,
            name: null,
            mimeType: null,
            sizeBytes: null,
            sha256: null,
            state: 'unsupported',
          },
        ],
      },
    ],
    nextCursor: null,
    coverage: 'partial',
  })
  await open()
  expect(await screen.findByText(/ID бота привязки: 42/)).toBeInTheDocument()
  expect(screen.getByText(/Автор: Неизвестно/)).toBeInTheDocument()
  expect(screen.getByText(/Происхождение: Подтверждено/)).toBeInTheDocument()
  expect(screen.getByText(/Не поддерживается/)).toBeInTheDocument()
})
test('conflict error can be retried without displaying raw data', async () => {
  api.getArchiveConflicts
    .mockRejectedValueOnce({ kind: 'forbidden', status: 403, message: 'raw secret' })
    .mockResolvedValueOnce({ originalSha256: 'hash', originalUpdateJson: '{}', alternatives: [], nextCursor: null })
  await open()
  await userEvent.click(await screen.findByRole('button', { name: 'Открыть доказательства конфликта' }))
  const alert = await screen.findByRole('alert')
  expect(alert).not.toHaveTextContent('raw secret')
  const scope = alert.closest('section')!
  await userEvent.click(within(scope).getByRole('button', { name: 'Повторить чтение' }))
  expect(await within(scope).findByText('На этой странице альтернатив нет.')).toBeInTheDocument()
})
test('binding pagination failure offers a first-page restart', async () => {
  api.getArchiveBindings
    .mockResolvedValueOnce({ items: [candidate], nextCursor: 'next' })
    .mockRejectedValueOnce({ kind: 'validation', status: 422 })
    .mockResolvedValue({ items: [candidate], nextCursor: null })
  mount()
  await userEvent.click(screen.getByRole('button', { name: 'Входящие Telegram' }))
  await screen.findByLabelText('Выберите архив')
  await userEvent.selectOptions(screen.getByLabelText('Выберите архив'), ns)
  await userEvent.click(await screen.findByRole('button', { name: 'Следующая страница' }))
  await screen.findByRole('alert')
  await userEvent.click(screen.getByRole('button', { name: 'Начать выборку заново' }))
  expect(await screen.findByLabelText('Выберите внешний чат / привязку')).toBeInTheDocument()
})
test('source-specific selection displays the selected source and unknown bot identity', async () => {
  api.getArchiveBindings.mockResolvedValue({
    items: [{ ...candidate, botId: null, provenance: { identity: 'confirmed' } }],
    nextCursor: null,
  })
  render(
    <QueryClientProvider client={new QueryClient()}>
      <TelegramArchive internalChatId={1} />
    </QueryClientProvider>,
  )
  await userEvent.click(screen.getByRole('button', { name: 'Входящие Telegram' }))
  await screen.findByLabelText('Выберите архив')
  await userEvent.selectOptions(screen.getByLabelText('Выберите архив'), ns)
  await screen.findByLabelText('Выберите внешний чат / привязку')
  await userEvent.selectOptions(screen.getByLabelText('Выберите внешний чат / привязку'), 'binding')
  expect(await screen.findByText('Внутренний чат: 1')).toBeInTheDocument()
  expect(screen.getByText('ID бота привязки: Неизвестно')).toBeInTheDocument()
})
test('empty binding page is distinct from a failed read', async () => {
  api.getArchiveBindings.mockResolvedValue({ items: [], nextCursor: null })
  mount()
  await userEvent.click(screen.getByRole('button', { name: 'Входящие Telegram' }))
  await screen.findByLabelText('Выберите архив')
  await userEvent.selectOptions(screen.getByLabelText('Выберите архив'), ns)
  expect(await screen.findByText('На этой странице нет чатов.')).toBeInTheDocument()
})
test('explicitly selects historical or active archive and does not equate an unavailable archive with empty history', async () => {
  const nextNs = '22345678-1234-4234-8234-123456789abc'
  api.getArchives.mockResolvedValue([
    { ...archive, label: 'Old A', botId: '42', role: 'historical', access: 'unavailable' },
    { ...archive, archiveNamespace: nextNs, label: 'New B', botId: '84', role: 'active', access: 'available' },
  ])
  mount()
  await userEvent.click(screen.getByRole('button', { name: 'Входящие Telegram' }))
  const picker = await screen.findByLabelText('Выберите архив')
  await userEvent.selectOptions(picker, ns)
  expect(screen.getByText(/Архив недоступен/)).toBeInTheDocument()
  expect(screen.getByText('ID бота архива: 42')).toBeInTheDocument()
  expect(api.getArchiveMessages).not.toHaveBeenCalled()
  await userEvent.selectOptions(picker, nextNs)
  expect(screen.getByText('ID бота архива: 84')).toBeInTheDocument()
  expect(await screen.findByLabelText('Выберите внешний чат / привязку')).toBeInTheDocument()
  expect(screen.queryByText(/Архив недоступен/)).not.toBeInTheDocument()
})
