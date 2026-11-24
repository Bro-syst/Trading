import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { TelegramDiagnostics } from './TelegramDiagnostics'
import { I18nContext } from '@/core/i18n/i18nContext'
const api = vi.hoisted(() => ({ getTelegramCandidates: vi.fn() }))
vi.mock('../api/telegramCandidatesApi', () => api)
const item = {
  bindingId: 'candidate-1',
  telegramChatId: '-100',
  telegramTitle: 'Same',
  chatType: 'group',
  lastSeenAt: '2026-11-23T10:00:00Z',
  state: 'unbound',
  provenance: {
    identity: 'unknown',
    archiveNamespace: 'archive-1',
    observerBotId: 'secret-not-proven',
    observationId: 'observation-1',
    runId: null,
    confirmedAt: null,
  },
}
const mount = (archiveAccess = 'available') =>
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <TelegramDiagnostics archiveAccess={archiveAccess} />
    </QueryClientProvider>,
  )
beforeEach(() => {
  vi.resetAllMocks()
  api.getTelegramCandidates.mockResolvedValue({ items: [], nextCursor: null })
})
test('distinguishes unavailable and unconfigured archive from an empty page', () => {
  const view = mount('unavailable')
  expect(screen.getByText(/Архив недоступен/)).toBeInTheDocument()
  expect(api.getTelegramCandidates).not.toHaveBeenCalled()
  view.rerender(
    <QueryClientProvider client={new QueryClient()}>
      <TelegramDiagnostics archiveAccess="unconfigured" />
    </QueryClientProvider>,
  )
  expect(screen.getByText(/Архив не настроен/)).toBeInTheDocument()
  expect(screen.queryByText(/На этой странице нет/)).not.toBeInTheDocument()
})
test('empty is explicit and does not imply absence of chat', async () => {
  mount()
  expect(await screen.findByText(/На этой странице нет/)).toBeInTheDocument()
  expect(screen.getByText(/не полный список/)).toBeInTheDocument()
})
test('shows distinct IDs and only confirmed observer identity; navigates pages', async () => {
  api.getTelegramCandidates
    .mockResolvedValueOnce({
      items: [
        item,
        {
          ...item,
          bindingId: 'candidate-2',
          telegramChatId: '-101',
          provenance: { ...item.provenance, identity: 'mismatch' },
        },
      ],
      nextCursor: 'next',
    })
    .mockResolvedValueOnce({
      items: [
        {
          ...item,
          bindingId: 'candidate-3',
          provenance: { ...item.provenance, identity: 'confirmed', observerBotId: '42' },
        },
      ],
      nextCursor: null,
    })
  mount()
  expect(await screen.findAllByText('Same')).toHaveLength(2)
  expect(screen.getByText('-100')).toBeInTheDocument()
  expect(screen.getByText('-101')).toBeInTheDocument()
  expect(screen.queryByText('secret-not-proven')).not.toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Следующая страница' }))
  expect(await screen.findByText('42')).toBeInTheDocument()
  expect(api.getTelegramCandidates.mock.calls[1][0]).toBe('next')
  api.getTelegramCandidates.mockResolvedValueOnce({
    items: [item, { ...item, bindingId: 'candidate-2', telegramChatId: '-101' }],
    nextCursor: 'next',
  })
  await userEvent.click(screen.getByRole('button', { name: 'Предыдущая страница' }))
  expect(await screen.findByText('-101')).toBeInTheDocument()
})
test.each([
  { kind: 'forbidden', status: 403 },
  { kind: 'unauthorized', status: 401 },
  { kind: 'server', status: 503, code: 'archive_unavailable' },
  { kind: 'unknown', code: 'api_response_contract_invalid' },
])('error is not empty and can be retried safely', async (error) => {
  api.getTelegramCandidates.mockRejectedValueOnce(error).mockResolvedValueOnce({ items: [], nextCursor: null })
  mount()
  expect(await screen.findByRole('alert')).toBeInTheDocument()
  expect(screen.queryByText(/На этой странице нет/)).not.toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Повторить чтение' }))
  expect(await screen.findByText(/На этой странице нет/)).toBeInTheDocument()
})
test('loading and unknown provenance are presented safely', async () => {
  let resolve: (value: unknown) => void = () => {}
  api.getTelegramCandidates.mockReturnValue(
    new Promise((done) => {
      resolve = done
    }),
  )
  mount()
  expect(screen.getByText('Загрузка кандидатов…')).toBeInTheDocument()
  resolve({
    items: [
      { ...item, telegramTitle: null, provenance: null, lastSeenAt: null, chatType: 'other', state: 'unavailable' },
    ],
    nextCursor: null,
  })
  await waitFor(() => expect(screen.getByText('Название неизвестно')).toBeInTheDocument())
  expect(screen.getByText('Недоступен')).toBeInTheDocument()
})

test('renders English guidance and empty state', async () => {
  render(
    <I18nContext.Provider value={{ locale: 'en', setLocale: vi.fn(), t: (key) => key }}>
      <QueryClientProvider client={new QueryClient()}>
        <TelegramDiagnostics archiveAccess="available" />
      </QueryClientProvider>
    </I18nContext.Provider>,
  )
  expect(await screen.findByText('There are no recorded candidates on this page.')).toBeInTheDocument()
  expect(screen.getByText(/privacy mode/)).toBeInTheDocument()
})
test('refreshes a successful page on explicit action', async () => {
  mount()
  await screen.findByText(/На этой странице нет/)
  await userEvent.click(screen.getByRole('button', { name: 'Повторить чтение' }))
  await waitFor(() => expect(api.getTelegramCandidates).toHaveBeenCalledTimes(2))
})
test('a failed later page offers an explicit return to the first page', async () => {
  api.getTelegramCandidates
    .mockResolvedValueOnce({ items: [item], nextCursor: 'next' })
    .mockRejectedValueOnce({ kind: 'validation', status: 422, code: 'invalid_cursor' })
    .mockResolvedValue({ items: [item], nextCursor: null })
  mount()
  await userEvent.click(await screen.findByRole('button', { name: 'Следующая страница' }))
  await screen.findByRole('alert')
  await userEvent.click(screen.getByRole('button', { name: 'Вернуться к первой странице' }))
  expect(await screen.findByText('-100')).toBeInTheDocument()
})
