import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { AxiosError, AxiosHeaders } from 'axios'
import { apiClient } from '@/core/api/apiClient'
import { clearAuthRuntime, setCsrfCookieName, subscribeUnauthorized } from '@/core/auth/authRuntime'
import { PublicTextEditor } from './PublicTextEditor'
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
  public_text: { revision: null, text: 'Текст', preview: 'Текст', stale: false, warnings: [] },
}
test('401 keeps public text snapshot and never retries the write', async () => {
  sessionStorage.clear()
  setCsrfCookieName('text_csrf')
  document.cookie = 'text_csrf=token; path=/'
  const original = apiClient.defaults.adapter
  let calls = 0
  let csrf: unknown
  let unauthorized = 0
  const unsubscribe = subscribeUnauthorized(() => {
    unauthorized++
  })
  apiClient.defaults.adapter = async (config) => {
    calls++
    csrf = AxiosHeaders.from(config.headers).get('X-CSRF-Token')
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
    render(<PublicTextEditor card={card} onSaved={vi.fn()} />)
    await userEvent.click(screen.getByText('Редактировать текст для клиента'))
    await userEvent.click(screen.getByRole('button', { name: 'Сохранить текст' }))
    expect(await screen.findByText(/Сохранение не подтверждено/)).toBeInTheDocument()
    expect(calls).toBe(1)
    expect(csrf).toBe('token')
    expect(unauthorized).toBe(1)
    expect(sessionStorage.getItem('trading-public-text-v1:a:u:2026-11-20:1')).toContain('"blocked":true')
  } finally {
    apiClient.defaults.adapter = original
    clearAuthRuntime()
    unsubscribe()
    document.cookie = 'text_csrf=; max-age=0; path=/'
  }
})
