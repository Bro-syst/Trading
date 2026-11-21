import { webcrypto } from 'node:crypto'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { DocumentUpload } from './DocumentUpload'
import { Documents } from './Documents'
const api = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn(), identity: { userId: 'u', clientAccountId: 'a' } }))
vi.mock('@/core/api/apiClient', () => ({ apiClient: { get: api.get, post: api.post } }))
vi.mock('@/core/auth/useAuth', () => ({ useAuth: () => ({ user: api.identity }) }))
const file = {
  id: 3,
  name: 'Счёт.pdf',
  intact: true,
  status: 'unverified',
  classification: 'invoice',
  invoice_id: 9,
  share_selected: false,
  share_url: null,
  confirmation: { kind: 'document_or_external', source: 'Оператор', at: '2026-11-20', reason: 'Сверено' },
  uploaded_by_user: true,
  uploaded_at: '2026-11-20',
}
const card = {
  term_id: 1,
  company: 'Компания',
  inn: null,
  source_chat: 'Чат',
  date: '2026-11-20',
  offer_type: 'invoice',
  invoice: { id: 9 },
  terms: {},
  client_fields: {},
  unknown: [],
  match: 'possible',
  version: 'v1',
  documents: [file],
  company_documents: [file],
}
const key = 'trading-upload-v1:a:u:2026-11-20:1:share'
function mount() {
  return render(<DocumentUpload card={card} onUpdated={vi.fn()} />)
}
beforeEach(() => {
  sessionStorage.clear()
  api.identity.userId = 'u'
  api.post.mockReset()
  api.get.mockReset()
  Object.defineProperty(crypto, 'subtle', { value: webcrypto.subtle, configurable: true })
  api.get.mockResolvedValue({
    data: { results: [{ ...card, version: 'v2', documents: [{ ...file, share_selected: true }] }] },
  })
})
test('shows safe file metadata without paths or public tokens', async () => {
  render(<Documents documents={[{ ...file, share_url: 'secret-token', path: '/secret/path' }]} companyDocuments={[]} />)
  await userEvent.click(screen.getByText('Информация о файле Счёт.pdf'))
  expect(screen.getByText(/источник: Оператор/)).toHaveTextContent('документ или внешний источник')
  expect(screen.getByText(/источник: Оператор/)).toHaveTextContent('причина: Сверено')
  expect(screen.getByText(/Добавлен пользователем/)).toBeInTheDocument()
  expect(screen.getByText('Счёт: 9')).toBeInTheDocument()
  expect(document.body).not.toHaveTextContent(/secret-token|secret\/path/)
})
test('uploads invoice file with server-derived classification and snapshots identity', async () => {
  api.post.mockResolvedValue({
    data: { version: 'v2', documents: [{ document_id: 4, status: 'unverified', path: '/secret' }] },
  })
  mount()
  await userEvent.upload(screen.getByLabelText('Файлы счёта'), new File(['abc'], 'счёт.txt'))
  await userEvent.click(screen.getByRole('button', { name: 'Загрузить файлы' }))
  await waitFor(() => expect(api.post).toHaveBeenCalledTimes(1))
  expect(api.post.mock.calls[0][1]).toEqual({
    date: card.date,
    version: 'v1',
    files: [{ name: 'счёт.txt', data: 'YWJj' }],
  })
  expect(JSON.parse(sessionStorage.getItem('trading-upload-v1:a:u:2026-11-20:1')!)).toMatchObject({
    offerType: 'invoice',
    invoiceId: 9,
  })
  expect(document.body).not.toHaveTextContent('/secret')
})
test('enables selection without exposing URL and requires fresh comparison before another action', async () => {
  api.post.mockResolvedValue({
    data: { term_id: 1, document_id: 3, selected: true, url: 'https://example.test/secret' },
  })
  mount()
  await userEvent.click(screen.getByRole('checkbox', { name: 'Для отправки: Счёт.pdf' }))
  await waitFor(() => expect(api.post).toHaveBeenCalledTimes(1))
  expect(api.post).toHaveBeenCalledWith(
    '/api/client/v1/trading/terms/1/documents/3/share',
    { selected: true },
    { skipAuthRefresh: true },
  )
  expect(document.body).not.toHaveTextContent('secret')
  expect(screen.getByLabelText('Файлы счёта')).toBeDisabled()
  await userEvent.click(screen.getByRole('button', { name: 'Обновить отметку для сверки' }))
  expect(await screen.findByText('Текущее состояние: выбран для отправки.')).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Сверил отметку и продолжить' }))
  expect(screen.getByRole('checkbox', { name: 'Для отправки: Счёт.pdf' })).toBeChecked()
  expect(sessionStorage.getItem(key)).toBeNull()
})
test.each([{ status: 409 }, { status: 500 }, { kind: 'network' }, { status: 401 }])(
  'preserves share attempt and blocks retry after %o',
  async (error) => {
    api.post.mockRejectedValue(error)
    const view = mount()
    await userEvent.click(screen.getByRole('checkbox', { name: 'Для отправки: Счёт.pdf' }))
    await screen.findByText(/Результат изменения отметки не подтверждён/)
    view.unmount()
    mount()
    expect(screen.getByRole('checkbox', { name: 'Для отправки: Счёт.pdf' })).toBeDisabled()
    expect(JSON.parse(sessionStorage.getItem(key)!)).toMatchObject({
      documentId: 3,
      selected: true,
      invoiceId: 9,
      confirmed: false,
    })
    expect(api.post).toHaveBeenCalledTimes(1)
  },
)
test('invalid share result and changed invoice prevent unlocking', async () => {
  api.post.mockResolvedValue({ data: { term_id: 1, document_id: 99, selected: true, url: null } })
  api.get.mockResolvedValue({ data: { results: [{ ...card, invoice: { id: 10 } }] } })
  mount()
  await userEvent.click(screen.getByRole('checkbox', { name: 'Для отправки: Счёт.pdf' }))
  await screen.findByText(/Результат изменения отметки не подтверждён/)
  await userEvent.click(screen.getByRole('button', { name: 'Обновить отметку для сверки' }))
  expect(await screen.findByText(/Карточка или состояние файла недоступны/)).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Сверил отметку и продолжить' })).not.toBeInTheDocument()
})
test('revokes selected inaccessible document; unavailable unselected file cannot be chosen', async () => {
  const unavailable = { ...file, intact: false, status: 'conflict', share_selected: true }
  api.post.mockResolvedValue({ data: { term_id: 1, document_id: 3, selected: false, url: null } })
  render(
    <DocumentUpload
      card={{ ...card, documents: [unavailable, { ...unavailable, id: 4, name: 'Другой', share_selected: false }] }}
      onUpdated={vi.fn()}
    />,
  )
  expect(screen.getByRole('checkbox', { name: 'Для отправки: Другой' })).toBeDisabled()
  await userEvent.click(screen.getByRole('checkbox', { name: 'Для отправки: Счёт.pdf' }))
  await waitFor(() =>
    expect(api.post).toHaveBeenCalledWith(expect.any(String), { selected: false }, { skipAuthRefresh: true }),
  )
})

test('selected file without public base keeps warning after remount', () => {
  const selected = { ...file, share_selected: true, share_url: null }
  const props = { card: { ...card, documents: [selected] }, onUpdated: vi.fn() }
  const view = render(<DocumentUpload {...props} />)
  expect(screen.getByText(/Ссылка пока недоступна/)).toBeInTheDocument()
  view.unmount()
  render(<DocumentUpload {...props} />)
  expect(screen.getByText(/Ссылка пока недоступна/)).toBeInTheDocument()
})

test('legacy company upload snapshot cannot be reconciled against a changed invoice', async () => {
  sessionStorage.setItem(
    'trading-upload-v1:a:u:2026-11-20:1',
    JSON.stringify({
      date: card.date,
      termId: 1,
      version: 'v1',
      files: [{ name: 'док.txt', size: 3, sha256: 'a'.repeat(64) }],
      before: [3],
      confirmed: false,
      added: [],
    }),
  )
  api.get.mockResolvedValue({ data: { results: [card] } })
  mount()
  await userEvent.click(screen.getByRole('button', { name: 'Обновить карточку для сверки файлов' }))
  expect(await screen.findByText(/Карточка недоступна/)).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Сверил документы и завершить попытку' })).not.toBeInTheDocument()
})

test('finishing the share reconciliation lets the upload of the same card start again', async () => {
  api.post.mockResolvedValue({ data: { term_id: 1, document_id: 3, selected: true, url: null } })
  mount()
  await userEvent.click(screen.getByRole('checkbox', { name: 'Для отправки: Счёт.pdf' }))
  await waitFor(() => expect(screen.getByLabelText('Файлы счёта')).toBeDisabled())
  await userEvent.click(screen.getByRole('button', { name: 'Обновить отметку для сверки' }))
  await userEvent.click(await screen.findByRole('button', { name: 'Сверил отметку и продолжить' }))
  expect(sessionStorage.getItem(key)).toBeNull()
  expect(screen.getByLabelText('Файлы счёта')).toBeEnabled()
})
