import { render, screen } from '@testing-library/react'
import { QueryClientProvider } from '@tanstack/react-query'
import { createPortalQueryClient } from '@/core/query/createPortalQueryClient'
import { OfferCard } from './OfferCard'
vi.mock('@/core/auth/useAuth', () => ({ useAuth: () => ({ user: { clientAccountId: 'a', userId: 'u' } }) }))
vi.mock('@/core/api/apiClient', () => ({
  apiClient: { get: vi.fn().mockResolvedValue({ data: { values: ['не указан'], groups: [] } }), post: vi.fn() },
}))
test('corrupt bank draft does not replace stored bank values, zero price remains explicit', () => {
  sessionStorage.clear()
  sessionStorage.setItem('trading-card-draft-v1:a:u:2026-11-20:1', '{')
  const card = {
    term_id: 1,
    company: 'Проверка банка',
    inn: null,
    source_chat: 'Источник',
    date: '2026-11-20',
    offer_type: 'company',
    terms: { rate_unit: '%' },
    client_fields: { bik: '043601607', account: '40702810154400007376' },
    final_rate: 0,
    unknown: [],
    match: 'full',
  }
  render(
    <QueryClientProvider client={createPortalQueryClient()}>
      <ul>
        <OfferCard card={card} onSaved={vi.fn()} onUpdated={vi.fn()} />
      </ul>
    </QueryClientProvider>,
  )
  const summary = screen.getByText('Проверка банка', { selector: 'strong' }).closest('summary')!
  expect(summary).toHaveTextContent('Цена: 0 %')
  expect(summary).toHaveTextContent('Ключ счёта: сошёлся')
})
