// The page follows the file work of the created offer through the persisted-state store: its review and "new offer"
// buttons stay locked while an upload runs or an unknown outcome has not been reviewed, and unlock when it ends.
import { webcrypto } from 'node:crypto'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClientProvider } from '@tanstack/react-query'
import { createPortalQueryClient } from '@/core/query/createPortalQueryClient'
import { TradingPage } from './TradingPage'

const api = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }))
vi.mock('@/core/api/apiClient', () => ({ apiClient: api }))
vi.mock('@/core/auth/useAuth', () => ({ useAuth: () => ({ user: { clientAccountId: 'a', userId: 'u' } }) }))

const date = '2026-11-20'
const created = {
  term_id: 10,
  company: 'Результат',
  inn: null,
  source_chat: 'Источник',
  date,
  offer_type: 'company',
  terms: {},
  client_fields: {},
  unknown: [],
  match: 'full',
  version: 'v1',
  documents: [],
  company_documents: [],
}
const resultKey = 'trading-create-result-v2:a:u'
const attachmentKey = 'trading-create-attachment-result-v1:a:u:10'
const uploadKey = `trading-upload-v1:a:u:${date}:10`
const review = () => screen.getByRole('button', { name: 'Сверил выбранные файлы и продолжить' })
const deferred = () => {
  let resolve!: (value: unknown) => void
  const promise = new Promise((ok) => {
    resolve = ok
  })
  return { promise, resolve }
}

beforeEach(() => {
  sessionStorage.clear()
  api.get.mockReset()
  api.post.mockReset()
  Object.defineProperty(crypto, 'subtle', { value: webcrypto.subtle, configurable: true })
  api.get.mockImplementation((url: string) =>
    Promise.resolve({
      data: url.includes('/sources')
        ? { sources: [] }
        : url.includes('/product-groups')
          ? { groups: [] }
          : url.includes('/vat-options')
            ? { values: ['не указан'] }
            : { results: [{ ...created, version: 'v2', documents: [{ id: 5, name: 'Файл.txt', intact: true }] }] },
    }),
  )
  sessionStorage.setItem(resultKey, JSON.stringify(created))
  sessionStorage.setItem(
    attachmentKey,
    JSON.stringify({ termId: 10, files: [{ name: 'Файл.txt', size: 3 }], operationId: 'fixture-operation' }),
  )
})

test('the review of the created offer stays locked during an upload and unlocks after the explicit comparison', async () => {
  const answer = deferred()
  api.post.mockReturnValueOnce(answer.promise)
  render(
    <QueryClientProvider client={createPortalQueryClient()}>
      <TradingPage />
    </QueryClientProvider>,
  )
  expect(review()).toBeEnabled()
  await userEvent.upload(screen.getByLabelText('Файлы компании'), new File(['abc'], 'Файл.txt', { type: 'text/plain' }))
  await userEvent.click(screen.getByRole('button', { name: 'Загрузить файлы' }))
  expect(review()).toBeDisabled()
  await waitFor(() => expect(api.post).toHaveBeenCalledTimes(1))
  expect(sessionStorage.getItem(uploadKey)).not.toBeNull()
  answer.resolve({ data: { version: 'v2', documents: [{ document_id: 5, status: 'unverified' }] } })
  await screen.findByText(/Загрузка подтверждена сервером/)
  expect(review()).toBeDisabled()
  await userEvent.click(screen.getByRole('button', { name: 'Обновить карточку для сверки файлов' }))
  await userEvent.click(await screen.findByRole('button', { name: 'Сверил документы и завершить попытку' }))
  expect(sessionStorage.getItem(uploadKey)).toBeNull()
  await waitFor(() => expect(review()).toBeEnabled())
})

test('closing the result removes it from the page and from the storage', async () => {
  sessionStorage.removeItem(attachmentKey)
  render(
    <QueryClientProvider client={createPortalQueryClient()}>
      <TradingPage />
    </QueryClientProvider>,
  )
  expect(screen.getByRole('heading', { name: 'Предложение создано: Результат' })).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Закрыть результат' }))
  expect(screen.queryByRole('heading', { name: 'Предложение создано: Результат' })).not.toBeInTheDocument()
  expect(sessionStorage.getItem(resultKey)).toBeNull()
})
