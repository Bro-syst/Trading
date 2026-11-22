import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClientProvider } from '@tanstack/react-query'
import { createPortalQueryClient } from '@/core/query/createPortalQueryClient'
import { TradingPage } from './TradingPage'
const api = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }))
vi.mock('@/core/api/apiClient', () => ({ apiClient: api }))
vi.mock('@/core/auth/useAuth', () => ({ useAuth: () => ({ user: { clientAccountId: 'a', userId: 'u' } }) }))
const card = {
  term_id: 10,
  company: 'Результат',
  inn: null,
  source_chat: 'Источник',
  date: new Date().toLocaleDateString('sv'),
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
beforeEach(() => {
  sessionStorage.clear()
  api.get.mockReset()
  api.post.mockReset()
  api.get.mockImplementation((url: string) =>
    Promise.resolve({
      data: url.includes('/sources')
        ? { sources: [] }
        : url.includes('/product-groups')
          ? { groups: [] }
          : url.includes('/vat-options')
            ? { values: ['не указан'] }
            : { results: [], coverage_warning: 'История неполная' },
    }),
  )
})
afterEach(() => {
  vi.restoreAllMocks()
})
test('after reload a created offer keeps attachment intent until explicit review', async () => {
  sessionStorage.setItem(resultKey, JSON.stringify(card))
  sessionStorage.setItem(
    attachmentKey,
    JSON.stringify({ termId: 10, files: [{ name: 'Файл.txt', size: 3 }], operationId: 'fixture-operation' }),
  )
  render(
    <QueryClientProvider client={createPortalQueryClient()}>
      <TradingPage />
    </QueryClientProvider>,
  )
  expect(screen.getByText(/После перезагрузки файлы нужно выбрать заново/i)).toBeInTheDocument()
  expect(screen.getByText('Файл.txt · 3 байт')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Новое предложение' })).toBeDisabled()
  expect(screen.getByRole('button', { name: 'Закрыть результат' })).toBeDisabled()
  expect(screen.getByLabelText('Файлы компании')).toBeInTheDocument()
  expect(api.post).not.toHaveBeenCalled()
  await userEvent.click(screen.getByRole('button', { name: 'Сверил выбранные файлы и продолжить' }))
  expect(sessionStorage.getItem(attachmentKey)).toBeNull()
  // Nothing is left to check: the block turns into the short notice, which can be closed.
  expect(screen.getByRole('button', { name: 'Закрыть результат' })).toBeEnabled()
})

describe('the page follows the file work of the created offer', () => {
  const choose = async () => {
    sessionStorage.setItem(resultKey, JSON.stringify(card))
    sessionStorage.setItem(
      attachmentKey,
      JSON.stringify({ termId: 10, files: [{ name: 'Файл.txt', size: 3 }], operationId: 'fixture-operation' }),
    )
    render(
      <QueryClientProvider client={createPortalQueryClient()}>
        <TradingPage />
      </QueryClientProvider>,
    )
    await userEvent.upload(await screen.findByLabelText('Файлы компании'), new File(['abc'], 'Файл.txt'))
  }
  const review = () => screen.getByRole('button', { name: 'Сверил выбранные файлы и продолжить' })

  test('a file that is being read keeps the review button locked from the first moment', async () => {
    // The reading does not end until the test lets it fail: the only sign of the work is the announcement of its start.
    const reading = vi.spyOn(FileReader.prototype, 'readAsDataURL').mockImplementation(() => undefined)
    await choose()
    await userEvent.click(screen.getByRole('button', { name: 'Загрузить файлы' }))
    expect(review()).toBeDisabled()
    ;(reading.mock.contexts[0] as FileReader).onerror?.(new ProgressEvent('error') as ProgressEvent<FileReader>)
    await screen.findByText(/Запрос не отправлен/)
  })

  test('resetting the selected files releases the review button', async () => {
    vi.spyOn(FileReader.prototype, 'readAsDataURL').mockImplementation(function (this: FileReader) {
      this.onerror?.(new ProgressEvent('error') as ProgressEvent<FileReader>)
    })
    await choose()
    await userEvent.click(screen.getByRole('button', { name: 'Загрузить файлы' }))
    await screen.findByText(/Запрос не отправлен/)
    expect(review()).toBeDisabled()
    await userEvent.click(screen.getByRole('button', { name: 'Сбросить выбранные файлы' }))
    expect(review()).toBeEnabled()
  })
})
