import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClientProvider } from '@tanstack/react-query'
import { createPortalQueryClient } from '@/core/query/createPortalQueryClient'
import { TradingPage } from './TradingPage'
const state = vi.hoisted(() => ({
  user: { clientAccountId: 'a', userId: 'u' } as { clientAccountId: string; userId: string } | null,
  work: false,
  get: vi.fn(),
}))
vi.mock('@/core/auth/useAuth', () => ({ useAuth: () => ({ user: state.user }) }))
vi.mock('@/core/api/apiClient', () => ({ apiClient: { get: state.get, post: vi.fn() } }))
vi.mock('../ui/DocumentUpload', async (original) => ({
  ...(await original<typeof import('../ui/DocumentUpload')>()),
  hasAnyDocumentWork: () => state.work,
}))
const card = {
  term_id: 1,
  company: 'Выбор',
  inn: null,
  source_chat: 'Источник',
  date: '2026-11-20',
  offer_type: 'company',
  terms: {},
  client_fields: {},
  unknown: [],
  match: 'full',
  version: 'v1',
  public_text: { revision: null, stale: false },
  client_comment: { revision: null, text: '' },
  operator_review: { revision: null, accepted: false },
  documents: [],
  company_documents: [],
}
const mount = () =>
  render(
    <QueryClientProvider client={createPortalQueryClient()}>
      <TradingPage />
    </QueryClientProvider>,
  )
beforeEach(() => {
  sessionStorage.clear()
  state.user = { clientAccountId: 'a', userId: 'u' }
  state.work = false
  state.get.mockReset()
  state.get.mockImplementation((url: string) =>
    Promise.resolve({
      data: url.includes('/sources')
        ? { sources: [] }
        : url.includes('/product-groups')
          ? { groups: [] }
          : url.includes('/vat-options')
            ? { values: ['не указан'] }
            : url.includes('/chats')
              ? { chats: [], past_dates: [] }
              : url.includes('/review')
                ? { items: [], documents: [], requests: [], document_issues: [] }
                : { results: [card], coverage_warning: 'История неполная' },
    }),
  )
})
test('opens and closes review without changing selected search results', async () => {
  mount()
  await screen.findByText('Выбор', { selector: 'strong' })
  await userEvent.click(screen.getByRole('button', { name: 'Проверка файлов' }))
  expect(await screen.findByText(/Открытых вопросов в загруженных данных нет/)).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Предложения по источникам' }))
  expect(screen.getByText(/Открытых вопросов в загруженных данных нет/)).not.toBeVisible()
  expect(screen.getByText('Выбор', { selector: 'strong' })).toBeInTheDocument()
})
test('handoff opens selected queue and changing search clears handoff', async () => {
  mount()
  await screen.findByText('Выбор', { selector: 'strong' })
  await userEvent.click(screen.getByRole('button', { name: 'Выбрать все предложения' }))
  await userEvent.click(screen.getByRole('button', { name: 'Выбрать получателя для предложений' }))
  expect(await screen.findByText(/Выберите получателя и проверьте доступность/)).toBeInTheDocument()
  expect(screen.getByRole('heading', { name: 'Чаты и очередь получателей' })).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Предложения по источникам' }))
  await userEvent.type(screen.getByLabelText('Поиск'), 'новое')
  expect(screen.getByText(/Выбор для получателя сброшен/)).toBeInTheDocument()
})
test('selected files prevent changing handoff or closing the queue', async () => {
  mount()
  await screen.findByText('Выбор', { selector: 'strong' })
  await userEvent.click(screen.getByRole('button', { name: 'Выбрать все предложения' }))
  await userEvent.click(screen.getByRole('button', { name: 'Выбрать получателя для предложений' }))
  await screen.findByRole('heading', { name: 'Чаты и очередь получателей' })
  state.work = true
  await userEvent.click(screen.getByRole('button', { name: 'Предложения по источникам' }))
  expect(screen.getByText(/перед сменой раздела/)).toBeInTheDocument()
  expect(screen.getByRole('heading', { name: 'Чаты и очередь получателей' })).toBeVisible()
})
test('a damaged created-file record remains visible for manual review', async () => {
  sessionStorage.setItem('trading-create-result-v2:a:u', JSON.stringify(card))
  sessionStorage.setItem('trading-create-attachment-result-v1:a:u:1', '{')
  mount()
  expect(screen.getByText(/Сведения о выбранных файлах повреждены/)).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Закрыть результат' })).toBeDisabled()
})
test('a corrupt saved result cannot impersonate a created card', async () => {
  sessionStorage.setItem('trading-create-result-v2:a:u', '{')
  mount()
  await screen.findByText('Выбор', { selector: 'strong' })
  expect(screen.queryByRole('heading', { name: /Предложение создано/ })).not.toBeInTheDocument()
})
test('absence of an authenticated owner does not open review data', async () => {
  state.user = null
  mount()
  await userEvent.click(screen.getByRole('button', { name: 'Проверка файлов' }))
  expect(screen.queryByRole('heading', { name: 'Вопросы для проверки' })).not.toBeInTheDocument()
  expect(state.get.mock.calls.some(([url]: unknown[]) => typeof url === 'string' && url.endsWith('/review'))).toBe(
    false,
  )
})
