import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { AxiosError, AxiosHeaders } from 'axios'
import { apiClient } from '@/core/api/apiClient'
import { subscribeUnauthorized } from '@/core/auth/authRuntime'
import { Lifecycle } from './Lifecycle'
vi.mock('@/core/auth/useAuth', () => ({ useAuth: () => ({ user: { clientAccountId: 'a', userId: 'u' } }) }))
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
test('actual apiClient 401 emits unauthorized without refresh or write retry and retains intent', async () => {
  sessionStorage.clear()
  const original = apiClient.defaults.adapter
  let calls = 0
  let unauthorized = 0
  const unsubscribe = subscribeUnauthorized(() => {
    unauthorized++
  })
  apiClient.defaults.adapter = async (config) => {
    calls++
    const c = { ...config, headers: AxiosHeaders.from(config.headers) }
    throw new AxiosError('unauthorized', 'ERR_BAD_RESPONSE', c, null, {
      data: {},
      status: 401,
      statusText: 'Unauthorized',
      headers: {},
      config: c,
    })
  }
  try {
    render(<Lifecycle date={card.date} selected={card} onClear={vi.fn()} onUpdated={vi.fn()} />)
    await userEvent.type(screen.getByLabelText('Причина'), 'Причина')
    await userEvent.click(screen.getByRole('button', { name: 'Подтвердить снятие' }))
    expect(await screen.findByText(/Результат не подтверждён/)).toBeInTheDocument()
    expect(calls).toBe(1)
    expect(unauthorized).toBe(1)
    expect(sessionStorage.getItem('trading-lifecycle-v1:a:u')).toContain('Причина')
  } finally {
    unsubscribe()
    apiClient.defaults.adapter = original
  }
})
