import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { TelegramRouteEditor } from './TelegramRouteEditor'
import { I18nContext } from '@/core/i18n/i18nContext'
const api = vi.hoisted(() => ({ getRoute: vi.fn(), putRoute: vi.fn(), getTelegramCandidates: vi.fn() }))
vi.mock('../api/telegramRoutesApi', () => api)
vi.mock('../api/telegramCandidatesApi', () => api)
const directory = [
  { id: 2, name: 'Same', recipient: true, hidden: false, platform: null },
  { id: 3, name: 'Same', recipient: true, hidden: true, platform: 'telegram' },
  { id: 4, name: 'Former', recipient: false, hidden: false, platform: 'telegram' },
]
const base = { sourceId: 1, recipientIds: [4], revision: 'r1' }
const mount = (ready = true) =>
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <TelegramRouteEditor
        owner="account:user"
        sourceId={1}
        sourceName="Source"
        directory={directory}
        directoryReady={ready}
        includeHidden
      />
    </QueryClientProvider>,
  )
beforeEach(() => {
  sessionStorage.clear()
  vi.resetAllMocks()
  api.getRoute.mockResolvedValue(base)
  api.putRoute.mockResolvedValue({ ...base, revision: 'r2' })
  api.getTelegramCandidates.mockResolvedValue({ items: [], nextCursor: null })
})
test('shows role changes and hidden chats without discarding saved entries', async () => {
  mount()
  expect(await screen.findByText(/Сохранённый выбор: 4/)).toBeInTheDocument()
  expect(screen.getByRole('checkbox', { name: 'Former (ID 4)' })).toBeChecked()
  expect(screen.getByText(/Роль получателя снята/)).toBeInTheDocument()
  expect(screen.getByText(/Скрыт/)).toBeInTheDocument()
  expect(screen.getAllByText(/Нет подтверждённой привязки/)).toHaveLength(3)
  await userEvent.click(screen.getByRole('checkbox', { name: 'Same (ID 2)' }))
  await userEvent.click(screen.getByRole('checkbox', { name: 'Same (ID 3)' }))
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить выбор' }))
  expect(api.putRoute).toHaveBeenCalledWith(1, [4, 2, 3], 'r1', expect.any(String))
})
test('saves an explicit empty selection', async () => {
  mount()
  await screen.findByText(/Сохранённый выбор: 4/)
  await userEvent.click(screen.getByRole('checkbox', { name: 'Former (ID 4)' }))
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить выбор' }))
  expect(api.putRoute).toHaveBeenCalledWith(1, [], 'r1', expect.any(String))
})
test('conflict rereads revision but keeps selection for a new decision', async () => {
  api.putRoute
    .mockRejectedValueOnce({ kind: 'conflict', status: 409, code: 'revision_conflict' })
    .mockResolvedValueOnce({ ...base, revision: 'r3' })
  api.getRoute.mockResolvedValueOnce(base).mockResolvedValue({ ...base, recipientIds: [3], revision: 'r2' })
  mount()
  await screen.findByText(/Сохранённый выбор: 4/)
  await userEvent.click(screen.getByRole('checkbox', { name: 'Same (ID 2)' }))
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить выбор' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Маршрут изменился')
  expect(screen.getByRole('checkbox', { name: 'Same (ID 2)' })).toBeChecked()
  expect(screen.getByText(/Сохранённый выбор: 3/)).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить выбор' }))
  expect(api.putRoute.mock.calls[1][2]).toBe('r2')
  expect(api.putRoute).toHaveBeenCalledTimes(2)
})
test.each([
  { kind: 'unauthorized', status: 401 },
  { kind: 'forbidden', status: 403 },
  { kind: 'network' },
  { kind: 'server', status: 503 },
])('keeps input after a write error', async (error) => {
  api.putRoute.mockRejectedValueOnce(error)
  mount()
  await screen.findByText(/Сохранённый выбор: 4/)
  await userEvent.click(screen.getByRole('checkbox', { name: 'Same (ID 2)' }))
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить выбор' }))
  await screen.findByRole('alert')
  expect(screen.getByRole('checkbox', { name: 'Same (ID 2)' })).toBeChecked()
  expect(api.putRoute).toHaveBeenCalledTimes(1)
})
test('unknown result survives remount; explicit refresh and retry retain key and body', async () => {
  api.putRoute.mockRejectedValueOnce({ kind: 'network' }).mockResolvedValueOnce({ ...base, revision: 'r2' })
  const view = mount()
  await screen.findByText(/Сохранённый выбор: 4/)
  await userEvent.click(screen.getByRole('checkbox', { name: 'Same (ID 2)' }))
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить выбор' }))
  await screen.findByRole('alert')
  const initialCall = api.putRoute.mock.calls[0]
  view.unmount()
  mount()
  await screen.findByText(/Сохранённый выбор: 4/)
  expect(screen.getByRole('button', { name: 'Повторить исходный запрос' })).toBeDisabled()
  await userEvent.click(screen.getByRole('button', { name: 'Перечитать маршрут' }))
  await userEvent.click(screen.getByRole('button', { name: 'Повторить исходный запрос' }))
  await waitFor(() => expect(api.putRoute.mock.calls[1]).toEqual(initialCall))
})

test('reads all binding pages and distinguishes denied, bound and unknown', async () => {
  api.getTelegramCandidates
    .mockResolvedValueOnce({
      items: [{ currentLink: { internalChatId: 2 }, lifecycle: 'active', state: 'bound', sendCapability: 'denied' }],
      nextCursor: 'next',
    })
    .mockResolvedValueOnce({
      items: [{ currentLink: { internalChatId: 3 }, lifecycle: 'active', state: 'bound', sendCapability: 'allowed' }],
      nextCursor: null,
    })
  mount()
  expect(await screen.findByText(/Привязка недоступна или конфликтует/)).toBeInTheDocument()
  expect(screen.getByText(/Привязка найдена/)).toBeInTheDocument()
  expect(api.getTelegramCandidates.mock.calls[1][0]).toBe('next')
})
test('failed archive does not claim there is no binding', async () => {
  api.getTelegramCandidates.mockRejectedValue({ kind: 'server', status: 503 })
  mount()
  await screen.findByText(/Сохранённый выбор: 4/)
  expect(screen.getAllByText(/Состояние привязки неизвестно/)).toHaveLength(3)
  expect(screen.queryByText(/Нет подтверждённой привязки/)).not.toBeInTheDocument()
})
test('incomplete pagination cannot be mistaken for absent bindings', async () => {
  api.getTelegramCandidates.mockResolvedValue({ items: [], nextCursor: 'same' })
  mount()
  await screen.findByText(/Сохранённый выбор: 4/)
  await waitFor(() => expect(screen.getAllByText(/Состояние привязки неизвестно/)).toHaveLength(3))
  expect(api.getTelegramCandidates).toHaveBeenCalledTimes(2)
})
test('selected missing chat is removable and unavailable directory is not described as missing', async () => {
  api.getRoute.mockResolvedValue({ ...base, recipientIds: [55] })
  const view = mount(false)
  await screen.findByText(/Данные недоступны/)
  expect(screen.queryByText(/Чат отсутствует/)).not.toBeInTheDocument()
  view.unmount()
  mount()
  await screen.findByText(/Чат отсутствует/)
  await userEvent.click(screen.getByRole('checkbox', { name: 'Чат отсутствует в справочнике (ID 55)' }))
  expect(screen.queryByText(/Чат отсутствует/)).not.toBeInTheDocument()
})
test('damaged saved draft blocks changes instead of overwriting it', async () => {
  sessionStorage.setItem('telegram-route-v1:account:user:1', '{bad')
  mount()
  expect(await screen.findByText(/Не удалось сохранить черновик/)).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Сохранить выбор' })).toBeDisabled()
})
test('failed status refresh hides stale route while preserving the draft', async () => {
  api.getRoute.mockResolvedValueOnce(base).mockRejectedValueOnce({ kind: 'server', status: 503 })
  mount()
  await screen.findByText(/Сохранённый выбор: 4/)
  await userEvent.click(screen.getByRole('checkbox', { name: 'Same (ID 2)' }))
  await userEvent.click(screen.getByRole('button', { name: 'Перечитать маршрут' }))
  await screen.findAllByRole('alert')
  expect(screen.queryByText(/Сохранённый выбор: 4/)).not.toBeInTheDocument()
  expect(screen.getByRole('checkbox', { name: 'Same (ID 2)' })).toBeChecked()
  expect(screen.getByRole('button', { name: 'Сохранить выбор' })).toBeDisabled()
})
test('English presents an empty route and explicit preselection warning', async () => {
  api.getRoute.mockResolvedValue({ sourceId: 1, recipientIds: [], revision: 'r' })
  render(
    <I18nContext.Provider value={{ locale: 'en', setLocale: vi.fn(), t: (key) => key }}>
      <QueryClientProvider client={new QueryClient()}>
        <TelegramRouteEditor
          owner="en"
          sourceId={1}
          sourceName="Source"
          directory={[]}
          directoryReady
          includeHidden={false}
        />
      </QueryClientProvider>
    </I18nContext.Provider>,
  )
  expect(await screen.findByText(/The saved list is empty/)).toBeInTheDocument()
  expect(screen.getByText(/not permission to send/)).toBeInTheDocument()
})
test('unknown send capability remains unknown even for a bound chat', async () => {
  api.getTelegramCandidates.mockResolvedValue({
    items: [{ currentLink: { internalChatId: 2 }, lifecycle: 'active', state: 'bound', sendCapability: 'unknown' }],
    nextCursor: null,
  })
  mount()
  expect(await screen.findByText(/Состояние привязки неизвестно/)).toBeInTheDocument()
})
test('a 409 followed by a failed read retains the selection and blocks a stale save', async () => {
  api.putRoute.mockRejectedValue({ kind: 'conflict', status: 409, code: 'revision_conflict' })
  api.getRoute.mockResolvedValueOnce(base).mockRejectedValueOnce({ kind: 'server', status: 503 })
  mount()
  await screen.findByText(/Сохранённый выбор: 4/)
  await userEvent.click(screen.getByRole('checkbox', { name: 'Same (ID 2)' }))
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить выбор' }))
  expect(await screen.findAllByText(/Данные недоступны/)).not.toHaveLength(0)
  expect(screen.getByRole('checkbox', { name: 'Same (ID 2)' })).toBeChecked()
  expect(screen.getByRole('button', { name: 'Сохранить выбор' })).toBeDisabled()
})
test('a failed read after a confirmed save does not claim current state is available', async () => {
  api.getRoute.mockResolvedValueOnce(base).mockRejectedValueOnce({ kind: 'server', status: 503 })
  mount()
  await screen.findByText(/Сохранённый выбор: 4/)
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить выбор' }))
  expect(await screen.findAllByText(/Данные недоступны/)).not.toHaveLength(0)
  expect(screen.getByRole('button', { name: 'Сохранить выбор' })).toBeDisabled()
})
test('enforces the 1000 recipient selection limit without dropping saved IDs', async () => {
  api.getRoute.mockResolvedValue({
    sourceId: 1,
    recipientIds: Array.from({ length: 1000 }, (_, i) => i + 100),
    revision: 'r',
  })
  mount()
  expect(await screen.findByText('Можно выбрать не более 1000 получателей.')).toBeInTheDocument()
  expect(screen.getByRole('checkbox', { name: 'Same (ID 2)' })).toBeDisabled()
  expect(screen.getByText('Выбранный набор: 1000')).toBeInTheDocument()
})
test('a definite 401 preserves selection after a remount', async () => {
  api.putRoute.mockRejectedValueOnce({ kind: 'unauthorized', status: 401 })
  const view = mount()
  await screen.findByText(/Сохранённый выбор: 4/)
  await userEvent.click(screen.getByRole('checkbox', { name: 'Same (ID 2)' }))
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить выбор' }))
  await screen.findByRole('alert')
  view.unmount()
  mount()
  await screen.findByText(/Сохранённый выбор: 4/)
  expect(screen.getByRole('checkbox', { name: 'Same (ID 2)' })).toBeChecked()
  expect(screen.queryByRole('button', { name: 'Повторить исходный запрос' })).not.toBeInTheDocument()
})

test('hidden recipients require an explicit filter, while a saved hidden recipient stays visible', async () => {
  const view = render(
    <QueryClientProvider client={new QueryClient()}>
      <TelegramRouteEditor
        owner="hidden-test"
        sourceId={1}
        sourceName="Source"
        directory={directory}
        directoryReady
        includeHidden={false}
      />
    </QueryClientProvider>,
  )
  await screen.findByText(/Сохранённый выбор: 4/)
  expect(screen.queryByRole('checkbox', { name: 'Same (ID 3)' })).not.toBeInTheDocument()
  view.unmount()
  api.getRoute.mockResolvedValue({ sourceId: 1, recipientIds: [3], revision: 'r' })
  render(
    <QueryClientProvider client={new QueryClient()}>
      <TelegramRouteEditor
        owner="hidden-test-2"
        sourceId={1}
        sourceName="Source"
        directory={directory}
        directoryReady
        includeHidden={false}
      />
    </QueryClientProvider>,
  )
  expect(await screen.findByRole('checkbox', { name: 'Same (ID 3)' })).toBeChecked()
  expect(screen.getByText(/Скрыт/)).toBeInTheDocument()
})
test.each([
  { kind: 'unauthorized', status: 401 },
  { kind: 'forbidden', status: 403 },
  { kind: 'validation', status: 422 },
])('a refused retry retains the original unknown operation across remount', async (refusal) => {
  api.putRoute
    .mockRejectedValueOnce({ kind: 'network' })
    .mockRejectedValueOnce(refusal)
    .mockResolvedValueOnce({ ...base, revision: 'r2' })
  const view = mount()
  await screen.findByText(/Сохранённый выбор: 4/)
  await userEvent.click(screen.getByRole('checkbox', { name: 'Same (ID 2)' }))
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить выбор' }))
  await screen.findByRole('alert')
  const original = api.putRoute.mock.calls[0]
  await userEvent.click(screen.getByRole('button', { name: 'Перечитать маршрут' }))
  await userEvent.click(screen.getByRole('button', { name: 'Повторить исходный запрос' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Результат неизвестен')
  expect(api.putRoute.mock.calls[1]).toEqual(original)
  view.unmount()
  mount()
  await screen.findByText(/Сохранённый выбор: 4/)
  expect(screen.getByRole('button', { name: 'Повторить исходный запрос' })).toBeDisabled()
  await userEvent.click(screen.getByRole('button', { name: 'Перечитать маршрут' }))
  await userEvent.click(screen.getByRole('button', { name: 'Повторить исходный запрос' }))
  await waitFor(() => expect(api.putRoute.mock.calls[2]).toEqual(original))
})
test('compose transition uses the saved route and leaves an unsaved edit untouched', async () => {
  const onCompose = vi.fn()
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <TelegramRouteEditor
        owner="account:user"
        sourceId={1}
        sourceName="Source"
        directory={directory}
        directoryReady
        includeHidden
        onCompose={onCompose}
      />
    </QueryClientProvider>,
  )
  await screen.findByText(/Сохранённый выбор: 4/)
  await userEvent.click(screen.getByRole('checkbox', { name: 'Same (ID 2)' }))
  await userEvent.click(screen.getByRole('button', { name: 'Подготовить сообщение с этим маршрутом' }))
  expect(onCompose).toHaveBeenCalledWith(1, [4])
  expect(api.putRoute).not.toHaveBeenCalled()
  expect(screen.getByRole('checkbox', { name: 'Same (ID 2)' })).toBeChecked()
})
