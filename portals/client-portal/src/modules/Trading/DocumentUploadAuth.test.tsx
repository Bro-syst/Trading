import { webcrypto } from 'node:crypto'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { AxiosError, AxiosHeaders } from 'axios'
import { apiClient } from '@/core/api/apiClient'
import { setCsrfCookieName, clearAuthRuntime, subscribeUnauthorized } from '@/core/auth/authRuntime'
import { DocumentUpload } from './DocumentUpload'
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
  documents: [],
  company_documents: [],
}
test('401 uses CSRF, does not retry upload and preserves owner evidence', async () => {
  sessionStorage.clear()
  Object.defineProperty(crypto, 'subtle', { value: webcrypto.subtle, configurable: true })
  setCsrfCookieName('test_upload_csrf')
  document.cookie = 'test_upload_csrf=csrf-value; path=/'
  const original = apiClient.defaults.adapter
  let calls = 0
  let token: unknown
  let unauthorized = 0
  const unsubscribe = subscribeUnauthorized(() => {
    unauthorized++
  })
  apiClient.defaults.adapter = async (config) => {
    calls++
    token = AxiosHeaders.from(config.headers).get('X-CSRF-Token')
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
    render(<DocumentUpload card={card} onUpdated={vi.fn()} />)
    await userEvent.upload(screen.getByLabelText('Файлы компании'), new File(['abc'], 'a.txt'))
    await userEvent.click(screen.getByRole('button', { name: 'Загрузить файлы' }))
    expect(await screen.findByText(/Результат загрузки не подтверждён или запрос отклонён/)).toBeInTheDocument()
    expect(calls).toBe(1)
    expect(token).toBe('csrf-value')
    expect(unauthorized).toBe(1)
    expect(sessionStorage.getItem('trading-upload-v1:a:u:2026-11-20:1')).toContain('ba7816bf')
  } finally {
    unsubscribe()
    apiClient.defaults.adapter = original
    clearAuthRuntime()
    document.cookie = 'test_upload_csrf=; max-age=0; path=/'
  }
})
