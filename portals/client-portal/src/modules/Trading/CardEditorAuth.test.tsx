import { render as rtlRender, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { AxiosError, AxiosHeaders } from 'axios'
import { apiClient } from '@/core/api/apiClient'
import { subscribeUnauthorized } from '@/core/auth/authRuntime'
import { CardEditor } from './CardEditor'
import { QueryClientProvider } from '@tanstack/react-query'
import { createPortalQueryClient } from '@/core/query/createPortalQueryClient'
import type { ReactElement } from 'react'
const render = (ui: ReactElement) =>
  rtlRender(<QueryClientProvider client={createPortalQueryClient()}>{ui}</QueryClientProvider>)
vi.mock('@/core/auth/useAuth', () => ({ useAuth: () => ({ user: { clientAccountId: 'a', userId: 'u' } }) }))
const card = {
  term_id: 1,
  company: 'Компания',
  inn: null,
  source_chat: 'Чат',
  date: '2026-11-20',
  offer_type: 'company',
  terms: {},
  client_fields: { subject: 'Прежнее' },
  unknown: [],
  match: 'full',
  version: 'v1',
  public_text: { revision: null },
  client_comment: { revision: null },
  operator_review: { revision: null },
}
test('401 on non-idempotent save does not auto-refresh or retry and retains locked draft', async () => {
  sessionStorage.clear()
  const original = apiClient.defaults.adapter
  let calls = 0
  let unauthorized = 0
  const unsubscribe = subscribeUnauthorized(() => {
    unauthorized++
  })
  apiClient.defaults.adapter = async (config) => {
    if (String(config.url).includes('product-groups'))
      return { data: { groups: [] }, status: 200, statusText: 'OK', headers: {}, config }
    if (String(config.url).includes('vat-options'))
      return { data: { values: ['не указан'] }, status: 200, statusText: 'OK', headers: {}, config }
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
    render(<CardEditor card={card} onSaved={vi.fn()} />)
    await userEvent.type(screen.getByLabelText('Назначение'), 'X')
    await userEvent.click(screen.getByRole('button', { name: 'Сохранить поля' }))
    expect(await screen.findByText(/Сохранение не подтверждено/)).toBeInTheDocument()
    expect(calls).toBe(1)
    expect(unauthorized).toBe(1)
    expect(sessionStorage.getItem('trading-card-draft-v1:a:u:2026-11-20:1')).toContain('"blocked":true')
  } finally {
    unsubscribe()
    apiClient.defaults.adapter = original
  }
})
