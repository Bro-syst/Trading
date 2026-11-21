import { webcrypto } from 'node:crypto'
import { StrictMode } from 'react'
import { act, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClientProvider } from '@tanstack/react-query'
import { createPortalQueryClient } from '@/core/query/createPortalQueryClient'
import { CreateOffer } from './CreateOffer'
const api = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }))
vi.mock('@/core/api/apiClient', () => ({ apiClient: api }))
vi.mock('@/core/auth/useAuth', () => ({
  useAuth: () => ({ user: { clientAccountId: 'file-account', userId: 'file-user' } }),
}))
const item = {
  term_id: 10,
  company: 'Синтетика',
  inn: null,
  source_chat: 'Источник',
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
const file = new File(['abc'], 'Файл.txt', { type: 'text/plain' })
const create = { data: { item, term_id: 10, invoice_id: null, duplicate: false } }
const saved = { data: { version: 'v2', documents: [{ document_id: 5, status: 'unverified' }] } }
const intent = 'trading-create-attachment-result-v1:file-account:file-user:10'
const uploadKey = 'trading-upload-v1:file-account:file-user:2026-11-20:10'
function mount(strict = false) {
  const child = (
    <QueryClientProvider client={createPortalQueryClient()}>
      <CreateOffer date="2026-11-20" onCreated={vi.fn()} />
    </QueryClientProvider>
  )
  return render(strict ? <StrictMode>{child}</StrictMode> : child)
}
beforeEach(() => {
  sessionStorage.clear()
  api.get.mockReset()
  api.post.mockReset()
  Object.defineProperty(crypto, 'subtle', { value: webcrypto.subtle, configurable: true })
  api.get.mockImplementation((url: string) =>
    Promise.resolve({
      data: url.includes('chat-directory')
        ? { chats: [{ id: 1, name: 'Источник', hidden: false }] }
        : url.includes('product-groups')
          ? { groups: [] }
          : { values: ['не указан'] },
    }),
  )
})
async function fill() {
  await screen.findByRole('option', { name: 'Источник' })
  await userEvent.selectOptions(screen.getByLabelText('Тип предложения'), 'company')
  await userEvent.selectOptions(screen.getByLabelText('Чат-источник'), '1')
  await userEvent.type(screen.getByLabelText('Название компании'), 'Синтетика')
}
test('create succeeds before one separate upload in StrictMode and stores no file contents', async () => {
  api.post.mockImplementation((url: string) => Promise.resolve(url.endsWith('/offers/create') ? create : saved))
  mount(true)
  await fill()
  await userEvent.upload(screen.getByLabelText('Файлы при создании'), file)
  await userEvent.click(screen.getByRole('button', { name: 'Создать предложение' }))
  await screen.findByText(/Загрузка подтверждена сервером/)
  expect(api.post).toHaveBeenCalledTimes(2)
  expect(api.post.mock.calls[0][0]).toContain('/offers/create')
  expect(api.post.mock.calls[1][0]).toContain('/terms/10/documents')
  expect(api.post.mock.calls[1][1]).toEqual({
    date: item.date,
    version: 'v1',
    files: [{ name: 'Файл.txt', data: 'YWJj' }],
  })
  expect(sessionStorage.getItem(intent)).not.toContain('YWJj')
  expect(sessionStorage.getItem(uploadKey)).not.toContain('YWJj')
  expect(JSON.parse(sessionStorage.getItem(uploadKey)!).confirmed).toBe(true)
})
test('rejects an empty file before creating anything', async () => {
  mount()
  await fill()
  await userEvent.upload(screen.getByLabelText('Файлы при создании'), new File([], 'empty.txt'))
  await userEvent.click(screen.getByRole('button', { name: 'Создать предложение' }))
  expect(screen.getByText(/пустые файлы не принимаются/)).toBeInTheDocument()
  expect(api.post).not.toHaveBeenCalled()
})
test('upload uncertainty preserves created offer and never retries creation', async () => {
  api.post.mockImplementation((url: string) =>
    url.endsWith('/offers/create') ? Promise.resolve(create) : Promise.reject({ kind: 'network' }),
  )
  mount()
  await fill()
  await userEvent.upload(screen.getByLabelText('Файлы при создании'), file)
  await userEvent.click(screen.getByRole('button', { name: 'Создать предложение' }))
  expect(await screen.findByText(/Результат загрузки не подтверждён/)).toBeInTheDocument()
  expect(screen.getByRole('heading', { name: /Предложение создано/ })).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Повторить создание' })).not.toBeInTheDocument()
  expect(api.post).toHaveBeenCalledTimes(2)
  expect(JSON.parse(sessionStorage.getItem(uploadKey)!).confirmed).toBe(false)
})
test('unknown create after reload keeps same operation and warns file must be reselected', async () => {
  api.post.mockRejectedValueOnce({ kind: 'network' }).mockResolvedValueOnce(create)
  const view = mount()
  await fill()
  await userEvent.upload(screen.getByLabelText('Файлы при создании'), file)
  await userEvent.click(screen.getByRole('button', { name: 'Создать предложение' }))
  await screen.findByRole('button', { name: 'Повторить создание' })
  const body = api.post.mock.calls[0][1]
  view.unmount()
  mount()
  expect(screen.getByText(/Ранее выбранные файлы не восстановлены/)).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Повторить создание' }))
  await waitFor(() => expect(api.post).toHaveBeenCalledTimes(2))
  expect(api.post.mock.calls[1][1]).toEqual(body)
  expect(JSON.parse(sessionStorage.getItem(intent)!).termId).toBe(10)
  expect(sessionStorage.getItem(uploadKey)).toBeNull()
})
test('a later offer without files never inherits prior attachment evidence, even across unknown create', async () => {
  api.post.mockImplementationOnce(() => Promise.resolve(create)).mockImplementationOnce(() => Promise.resolve(saved))
  const first = mount()
  await fill()
  await userEvent.upload(screen.getByLabelText('Файлы при создании'), file)
  await userEvent.click(screen.getByRole('button', { name: 'Создать предложение' }))
  await screen.findByText(/Загрузка подтверждена сервером/)
  const evidence = sessionStorage.getItem(intent)
  expect(evidence).not.toBeNull()
  first.unmount()
  const itemB = { ...item, term_id: 11, company: 'Следующая' }
  const createdB = { data: { item: itemB, term_id: 11, invoice_id: null, duplicate: false } }
  api.post.mockRejectedValueOnce({ kind: 'network' }).mockResolvedValueOnce(createdB)
  const second = mount()
  await screen.findByRole('option', { name: 'Источник' })
  await userEvent.selectOptions(screen.getByLabelText('Тип предложения'), 'company')
  await userEvent.selectOptions(screen.getByLabelText('Чат-источник'), '1')
  await userEvent.type(screen.getByLabelText('Название компании'), 'Следующая')
  expect(screen.queryByText(/Ранее выбранные файлы не восстановлены/)).not.toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Создать предложение' }))
  await screen.findByRole('button', { name: 'Повторить создание' })
  const body = api.post.mock.calls[2][1]
  second.unmount()
  mount()
  await userEvent.click(screen.getByRole('button', { name: 'Повторить создание' }))
  await waitFor(() => expect(api.post).toHaveBeenCalledTimes(4))
  expect(api.post.mock.calls[3][1]).toEqual(body)
  expect(sessionStorage.getItem(intent)).toEqual(evidence)
  expect(sessionStorage.getItem('trading-create-attachment-result-v1:file-account:file-user:11')).toBeNull()
  expect(
    api.post.mock.calls.filter(([url]: unknown[]) => typeof url === 'string' && url.endsWith('/documents')),
  ).toHaveLength(1)
})
test('losing an unsubmitted native selection requires explicit choice before creation', async () => {
  const view = mount()
  await fill()
  await userEvent.upload(screen.getByLabelText('Файлы при создании'), file)
  view.unmount()
  mount()
  await screen.findByRole('option', { name: 'Источник' })
  expect(screen.getByText(/Ранее выбранные файлы не восстановлены/)).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Создать предложение' }))
  expect(screen.getByText(/Выберите их заново или явно продолжите без файлов/)).toBeInTheDocument()
  expect(api.post).not.toHaveBeenCalled()
  await userEvent.click(screen.getByRole('button', { name: 'Продолжить без ранее выбранных файлов' }))
  expect(screen.queryByText(/Ранее выбранные файлы не восстановлены/)).not.toBeInTheDocument()
})
test('incomplete create response with selected files keeps the same creation key for safe replay', async () => {
  const bad = { ...create, data: { ...create.data, item: { ...item, documents: undefined } } }
  api.post.mockResolvedValueOnce(bad).mockResolvedValueOnce(create).mockResolvedValueOnce(saved)
  mount()
  await fill()
  await userEvent.upload(screen.getByLabelText('Файлы при создании'), file)
  await userEvent.click(screen.getByRole('button', { name: 'Создать предложение' }))
  await screen.findByRole('button', { name: 'Повторить создание' })
  const first = api.post.mock.calls[0][1]
  expect(api.post).toHaveBeenCalledTimes(1)
  await userEvent.click(screen.getByRole('button', { name: 'Повторить создание' }))
  await screen.findByText(/Загрузка подтверждена сервером/)
  expect(api.post.mock.calls[1][1]).toEqual(first)
  expect(api.post).toHaveBeenCalledTimes(3)
})
test('invoice upload stays linked to the created invoice', async () => {
  const invoiceItem = { ...item, offer_type: 'invoice', invoice: { id: 77 } }
  api.post.mockImplementation((url: string) =>
    Promise.resolve(
      url.endsWith('/offers/create')
        ? { data: { item: invoiceItem, term_id: 10, invoice_id: 77, duplicate: false } }
        : saved,
    ),
  )
  mount()
  await fill()
  await userEvent.selectOptions(screen.getByLabelText('Тип предложения'), 'invoice')
  await userEvent.upload(screen.getByLabelText('Файлы при создании'), file)
  await userEvent.click(screen.getByRole('button', { name: 'Создать предложение' }))
  await screen.findByText(/Загрузка подтверждена сервером/)
  expect(JSON.parse(sessionStorage.getItem(uploadKey)!).invoiceId).toBe(77)
  expect(api.post.mock.calls[1][0]).toContain('/terms/10/documents')
})
test('a late create response after leaving never starts uploading lost native files', async () => {
  let complete!: (value: unknown) => void
  api.post.mockImplementationOnce(
    () =>
      new Promise((resolve) => {
        complete = resolve
      }),
  )
  const view = mount()
  await fill()
  await userEvent.upload(screen.getByLabelText('Файлы при создании'), file)
  await userEvent.click(screen.getByRole('button', { name: 'Создать предложение' }))
  view.unmount()
  await act(async () => {
    complete(create)
  })
  await waitFor(() => expect(sessionStorage.getItem(intent)).not.toBeNull())
  expect(api.post).toHaveBeenCalledTimes(1)
  expect(sessionStorage.getItem(uploadKey)).toBeNull()
  expect(sessionStorage.getItem(intent)).not.toContain('YWJj')
})
test('more than ten files are rejected before creating the offer', async () => {
  mount()
  await fill()
  await userEvent.upload(
    screen.getByLabelText('Файлы при создании'),
    Array.from({ length: 11 }, (_, i) => new File(['x'], `файл${i}.txt`)),
  )
  await userEvent.click(screen.getByRole('button', { name: 'Создать предложение' }))
  expect(screen.getByText(/от 1 до 10 файлов/)).toBeInTheDocument()
  expect(api.post).not.toHaveBeenCalled()
})
