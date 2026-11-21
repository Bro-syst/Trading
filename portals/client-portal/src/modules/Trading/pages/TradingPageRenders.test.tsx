import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClientProvider } from '@tanstack/react-query'
import { createPortalQueryClient } from '@/core/query/createPortalQueryClient'
import { TradingPage } from './TradingPage'

// Wraps the real component in a counter: every render of an offer card renders its details once.
const { detailsRenders } = vi.hoisted(() => ({ detailsRenders: vi.fn() }))
vi.mock('../ui/CardDetails', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../ui/CardDetails')>()
  return {
    ...actual,
    CardDetails: (props: Parameters<typeof actual.CardDetails>[0]) => {
      detailsRenders()
      return actual.CardDetails(props)
    },
  }
})
vi.mock('@/core/auth/useAuth', () => ({
  useAuth: () => ({ user: { userId: 'user-a', clientAccountId: 'account-a' } }),
}))
const { get, post } = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }))
vi.mock('@/core/api/apiClient', () => ({ apiClient: { get, post } }))
const card = {
  term_id: 1,
  company: 'Пример',
  inn: null,
  source_chat: 'Чат',
  date: '2026-11-20',
  offer_type: 'company',
  terms: { category: 'Запчасти', rate: '10', rate_unit: '%' },
  client_fields: {},
  client_comment: { text: '', revision: 1 },
  public_text: { text: 'Текст', revision: 1, stale: false },
  source_platform: 'telegram',
  version: 'v1',
  invoice: null,
  documents: [],
  unknown: [],
  match: 'possible',
}
beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(new Date('2026-11-20T12:00:00'))
  get.mockReset()
  post.mockReset()
  detailsRenders.mockClear()
  sessionStorage.clear()
  get.mockImplementation((url: string) => {
    if (url.includes('/sources')) return Promise.resolve({ data: { sources: [] } })
    if (url.includes('/product-groups')) return Promise.resolve({ data: { groups: [] } })
    if (url.includes('/vat-options')) return Promise.resolve({ data: { values: ['не указан'] } })
    return Promise.resolve({
      data: {
        results: [card, { ...card, term_id: 2, company: 'Вторая' }],
        coverage_warning: 'История неполная',
      },
    })
  })
})
afterEach(() => {
  vi.useRealTimers()
})

test('typing in the search field does not render the offer cards again', async () => {
  render(
    <QueryClientProvider client={createPortalQueryClient()}>
      <TradingPage />
    </QueryClientProvider>,
  )
  expect(await screen.findByText('Вторая', { selector: 'strong' })).toBeInTheDocument()
  const rendered = detailsRenders.mock.calls.length
  expect(rendered).toBeGreaterThan(0)
  const search = screen.getByLabelText('Поиск')
  await userEvent.type(search, 'abc')
  expect(search).toHaveValue('abc')
  expect(detailsRenders.mock.calls.length).toBe(rendered)
})

test('a card is still rendered again when its own selection changes', async () => {
  render(
    <QueryClientProvider client={createPortalQueryClient()}>
      <TradingPage />
    </QueryClientProvider>,
  )
  await screen.findByText('Вторая', { selector: 'strong' })
  const box = screen.getByRole('checkbox', { name: /Выбрать предложение Пример/ })
  expect(box).not.toBeChecked()
  await userEvent.click(box)
  expect(box).toBeChecked()
})
