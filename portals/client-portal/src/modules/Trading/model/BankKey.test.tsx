import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClientProvider } from '@tanstack/react-query'
import { createPortalQueryClient } from '@/core/query/createPortalQueryClient'
import { bankKeyStatus } from './bankKey'
import { OfferCard } from '../ui/OfferCard'
import { CardDetails } from '../ui/CardDetails'
const api = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }))
vi.mock('@/core/api/apiClient', () => ({ apiClient: api }))
vi.mock('@/core/auth/useAuth', () => ({ useAuth: () => ({ user: { userId: 'u', clientAccountId: 'a' } }) }))
const card = {
  term_id: 1,
  company: 'Компания',
  inn: null,
  source_chat: 'Чат',
  date: '2026-11-20',
  offer_type: 'company',
  terms: {},
  client_fields: {},
  unknown: [],
  match: 'full',
  version: 'v1',
  public_text: { revision: null },
  client_comment: { revision: null },
  operator_review: { revision: null },
}
beforeEach(() => {
  sessionStorage.clear()
  api.get.mockReset()
  api.post.mockReset()
  api.get.mockImplementation((url: string) =>
    Promise.resolve({ data: url.includes('product-groups') ? { groups: [] } : { values: ['не указан'] } }),
  )
})
test.each([
  ['', '', 'unchecked'],
  ['049805746', '40602810700000000025', 'valid'],
  ['049805746', '40602810700000000026', 'invalid'],
  ['049805746', '30101810400000000225', 'invalid'],
])('bank key uses actual legacy algorithm for %s %s', (bik, account, expected) => {
  expect(bankKeyStatus(bik, account)).toBe(expected)
})
test('draft changes update summary and editor and invalid checksum does not prevent saving', async () => {
  api.post.mockResolvedValue({ data: { item: card } })
  render(
    <QueryClientProvider client={createPortalQueryClient()}>
      <ul>
        <OfferCard card={card} onSaved={vi.fn()} onUpdated={vi.fn()} />
      </ul>
    </QueryClientProvider>,
  )
  const summary = screen.getByText('Компания', { selector: 'strong' }).closest('summary')!
  // Without bank data there is nothing to judge, and nothing is shown.
  expect(within(summary).queryByText(/Ключ счёта/)).not.toBeInTheDocument()
  await userEvent.click(summary)
  await userEvent.type(screen.getByLabelText('БИК'), '049805746')
  await userEvent.type(screen.getByLabelText('Расчётный счёт'), '40602810700000000025')
  expect(within(summary).getByText(/Ключ счёта/)).toHaveTextContent('сошёлся')
  expect(screen.getByText(/^Ключ счёта: сошёлся/, { selector: 'p' })).toBeInTheDocument()
  await userEvent.clear(screen.getByLabelText('Расчётный счёт'))
  await userEvent.type(screen.getByLabelText('Расчётный счёт'), '40602810700000000026')
  expect(within(summary).getByText(/Ключ счёта/)).toHaveTextContent('не сошёлся')
  expect(screen.getByText(/^Ключ счёта: не сошёлся/, { selector: 'p' })).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить поля' }))
  await waitFor(() => expect(api.post).toHaveBeenCalled())
  expect(api.post.mock.calls[0][1].changes.client_fields).toEqual({ bik: '049805746', account: '40602810700000000026' })
})
test('discarding the card changes shows the bank summary of the saved card again', async () => {
  render(
    <QueryClientProvider client={createPortalQueryClient()}>
      <ul>
        <OfferCard card={card} onSaved={vi.fn()} onUpdated={vi.fn()} />
      </ul>
    </QueryClientProvider>,
  )
  const summary = screen.getByText('Компания', { selector: 'strong' }).closest('summary')!
  await userEvent.click(summary)
  await userEvent.type(screen.getByLabelText('БИК'), '049805746')
  await userEvent.type(screen.getByLabelText('Расчётный счёт'), '40602810700000000025')
  expect(within(summary).getByText(/Ключ счёта/)).toHaveTextContent('сошёлся')
  await userEvent.click(screen.getByRole('button', { name: 'Отменить несохранённые изменения карточки' }))
  expect(screen.getByLabelText('БИК')).toHaveValue('')
  expect(within(summary).queryByText(/Ключ счёта/)).not.toBeInTheDocument()
})
test('invoice ID is separate from invoice number and missing ID remains unknown', () => {
  const { rerender } = render(
    <CardDetails card={{ ...card, offer_type: 'invoice', invoice: { id: 17, number: '42' } }} open />,
  )
  expect(screen.getByText('ID счёта в реестре').nextElementSibling).toHaveTextContent('17')
  expect(screen.getByText('Номер счёта').nextElementSibling).toHaveTextContent('42')
  rerender(<CardDetails card={{ ...card, offer_type: 'invoice', invoice: { number: '42' } }} open />)
  expect(screen.getByText('ID счёта в реестре').nextElementSibling).toHaveTextContent('Не указано')
})
