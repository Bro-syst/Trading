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

// The page opens on the local day; a notice of another day is dropped by itself.
const date = new Date().toLocaleDateString('sv')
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
  expect(screen.getByText('Предложение создано: Результат')).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Закрыть результат' }))
  expect(screen.queryByText('Предложение создано: Результат')).not.toBeInTheDocument()
  expect(sessionStorage.getItem(resultKey)).toBeNull()
})

describe('file work started on a listed card', () => {
  // The page lists the cards of its default date: pin the date (only Date, as in TradingPage.test).
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.setSystemTime(new Date('2026-11-20T12:00:00'))
  })
  afterEach(() => {
    vi.useRealTimers()
  })
  test('a share change on a listed card puts the page into file work, so the created offer review stays locked', async () => {
    const answer = deferred()
    api.post.mockReturnValueOnce(answer.promise)
    const listed = {
      ...created,
      term_id: 1,
      company: 'Из списка',
      offer_type: 'invoice',
      invoice: { id: 9 },
      documents: [{ id: 3, name: 'Счёт.pdf', intact: true, status: 'unverified', share_selected: false }],
      company_documents: [],
    }
    api.get.mockImplementation((url: string) =>
      Promise.resolve({
        data: url.includes('/sources')
          ? { sources: [] }
          : url.includes('/product-groups')
            ? { groups: [] }
            : url.includes('/vat-options')
              ? { values: ['не указан'] }
              : { results: [listed], coverage_warning: 'История неполная' },
      }),
    )
    render(
      <QueryClientProvider client={createPortalQueryClient()}>
        <TradingPage />
      </QueryClientProvider>,
    )
    expect(review()).toBeEnabled()
    await userEvent.click((await screen.findByText('Из списка', { selector: 'strong' })).closest('summary')!)
    await userEvent.click(screen.getByRole('checkbox', { name: 'Для отправки: Счёт.pdf' }))
    await waitFor(() => expect(api.post).toHaveBeenCalledTimes(1))
    // The key of the listed card differs from the key of the created offer: only the page's own follow-up of the
    // file work (the Sharing announcement) makes the page lock the review.
    expect(sessionStorage.getItem(`trading-upload-v1:a:u:${date}:1:share`)).not.toBeNull()
    await waitFor(() => expect(review()).toBeDisabled())
    answer.resolve({ data: { term_id: 1, document_id: 3, selected: true, url: null } })
    await screen.findByText('Отметка сохранена. Публичный адрес файлов не настроен.')
  })
})
