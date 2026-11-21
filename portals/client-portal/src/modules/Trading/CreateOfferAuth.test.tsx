import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClientProvider } from '@tanstack/react-query'
import { AxiosError, AxiosHeaders, type AxiosRequestConfig } from 'axios'
import { createPortalQueryClient } from '@/core/query/createPortalQueryClient'
import { apiClient } from '@/core/api/apiClient'
import { clearAuthRuntime, setCsrfCookieName } from '@/core/auth/authRuntime'
import { CreateOffer } from './CreateOffer'

vi.mock('@/core/auth/useAuth', () => ({ useAuth: () => ({ user: { userId: 'u1', clientAccountId: 'a1' } }) }))
const card = {
  term_id: 1,
  company: 'Тест',
  inn: null,
  source_chat: 'Источник',
  date: '2026-11-20',
  offer_type: 'company',
  terms: {},
  client_fields: {},
  unknown: [],
  match: 'full',
}
const ok = (config: AxiosRequestConfig, data: unknown) => ({
  data,
  status: 200,
  statusText: 'OK',
  headers: {},
  config: { ...config, headers: AxiosHeaders.from(config.headers as AxiosHeaders) },
})
const unauthorized = (config: AxiosRequestConfig) => {
  const c = { ...config, headers: AxiosHeaders.from(config.headers as AxiosHeaders) }
  return Promise.reject(
    new AxiosError('unauthorized', 'ERR_BAD_RESPONSE', c, null, {
      data: {},
      status: 401,
      statusText: 'Unauthorized',
      headers: {},
      config: c,
    }),
  )
}
const oldAdapter = apiClient.defaults.adapter
beforeEach(() => {
  sessionStorage.clear()
  clearAuthRuntime()
  setCsrfCookieName('test_csrf')
  document.cookie = 'test_csrf=before; path=/'
})
afterEach(() => {
  apiClient.defaults.adapter = oldAdapter
  clearAuthRuntime()
  document.cookie = 'test_csrf=; max-age=0; path=/'
})
async function prepare() {
  render(
    <QueryClientProvider client={createPortalQueryClient()}>
      <CreateOffer date="2026-11-20" onCreated={vi.fn()} />
    </QueryClientProvider>,
  )
  await screen.findByRole('option', { name: 'Источник' })
  await userEvent.selectOptions(screen.getByLabelText('Тип предложения'), 'company')
  await userEvent.selectOptions(screen.getByLabelText('Чат-источник'), '1')
  await userEvent.type(screen.getByLabelText('Название компании'), 'Тест')
}
function catalog(url: string) {
  if (url.includes('chat-directory')) return { chats: [{ id: 1, name: 'Источник', hidden: false }] }
  if (url.includes('product-groups')) return { groups: [] }
  return { values: ['не указан'] }
}
test('creation refreshes a 401 and retries exact payload with current CSRF', async () => {
  const attempts: { body: string; csrf: unknown }[] = []
  apiClient.defaults.adapter = async (config) => {
    const url = String(config.url)
    if (url.includes('/auth/refresh')) {
      document.cookie = 'test_csrf=after; path=/'
      return ok(config, {})
    }
    if (url.includes('/offers/create')) {
      attempts.push({ body: String(config.data), csrf: AxiosHeaders.from(config.headers).get('X-CSRF-Token') })
      return attempts.length === 1
        ? unauthorized(config)
        : ok(config, { item: card, term_id: card.term_id, invoice_id: null, duplicate: false })
    }
    return ok(config, catalog(url))
  }
  await prepare()
  await userEvent.click(screen.getByRole('button', { name: 'Создать предложение' }))
  await waitFor(() => expect(attempts).toHaveLength(2))
  expect(JSON.parse(attempts[0].body)).toEqual(JSON.parse(attempts[1].body))
  expect(JSON.parse(attempts[0].body).operation_id).toMatch(/^[a-f0-9]{32}$/)
  expect(attempts.map((a) => a.csrf)).toEqual(['before', 'after'])
  await waitFor(() => expect(sessionStorage.getItem('trading-create-pending-v2:a1:u1')).toBeNull())
})
test('retry after unknown outcome retains operation through a 401 refresh', async () => {
  const attempts: string[] = []
  let refreshes = 0
  apiClient.defaults.adapter = async (config) => {
    const url = String(config.url)
    if (url.includes('/auth/refresh')) {
      refreshes++
      return ok(config, {})
    }
    if (url.includes('/offers/create')) {
      attempts.push(String(config.data))
      if (attempts.length === 1) throw new AxiosError('network', 'ERR_NETWORK', config)
      if (attempts.length === 2) return unauthorized(config)
      return ok(config, { item: card, term_id: card.term_id, invoice_id: null, duplicate: true })
    }
    return ok(config, catalog(url))
  }
  await prepare()
  await userEvent.click(screen.getByRole('button', { name: 'Создать предложение' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Результат предыдущей попытки неизвестен')
  const pending = JSON.parse(sessionStorage.getItem('trading-create-pending-v2:a1:u1')!)
  await userEvent.click(screen.getByRole('button', { name: 'Повторить создание' }))
  await waitFor(() => expect(attempts).toHaveLength(3))
  expect(refreshes).toBe(1)
  expect(attempts.map((body) => JSON.parse(body))).toEqual([pending, pending, pending])
  await waitFor(() => expect(sessionStorage.getItem('trading-create-pending-v2:a1:u1')).toBeNull())
})

test.each(['network', 'server'] as const)(
  'retains creation snapshot when retry after refresh fails with %s',
  async (failure) => {
    let attempts = 0
    let refreshes = 0
    apiClient.defaults.adapter = async (config) => {
      const url = String(config.url)
      if (url.includes('/auth/refresh')) {
        refreshes++
        return ok(config, {})
      }
      if (url.includes('/offers/create')) {
        attempts++
        if (attempts === 1) return unauthorized(config)
        if (failure === 'network') throw new AxiosError('network', 'ERR_NETWORK', config)
        const c = { ...config, headers: AxiosHeaders.from(config.headers) }
        throw new AxiosError('server', 'ERR_BAD_RESPONSE', c, null, {
          data: {},
          status: 500,
          statusText: 'Server error',
          headers: {},
          config: c,
        })
      }
      return ok(config, catalog(url))
    }
    await prepare()
    await userEvent.click(screen.getByRole('button', { name: 'Создать предложение' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Результат предыдущей попытки неизвестен')
    expect(refreshes).toBe(1)
    expect(attempts).toBe(2)
    const pending = JSON.parse(sessionStorage.getItem('trading-create-pending-v2:a1:u1')!)
    expect(pending.company.name).toBe('Тест')
    expect(pending.operation_id).toMatch(/^[a-f0-9]{32}$/)
    expect(screen.getByLabelText('Название компании')).toBeDisabled()
  },
)
