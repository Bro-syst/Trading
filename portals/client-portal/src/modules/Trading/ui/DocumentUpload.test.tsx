import { webcrypto } from 'node:crypto'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { act } from '@testing-library/react'
import { announcePersisted, removePersisted } from '../model/persistedState'
import { DocumentUpload } from './DocumentUpload'
const { get, post, identity } = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
  identity: { clientAccountId: 'a', userId: 'u' },
}))
vi.mock('@/core/api/apiClient', () => ({ apiClient: { get, post } }))
vi.mock('@/core/auth/useAuth', () => ({ useAuth: () => ({ user: identity }) }))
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
  documents: [{ id: 3, name: 'старый.pdf', intact: true }],
  company_documents: [{ id: 3, name: 'старый.pdf', intact: true }],
}
const key = 'trading-upload-v1:a:u:2026-11-20:1'
const file = new File(['abc'], 'Документ.txt', { type: 'text/plain' })
const success = { data: { version: 'v2', documents: [{ document_id: 4, path: '/secret/path', status: 'unverified' }] } }
beforeEach(() => {
  sessionStorage.clear()
  identity.userId = 'u'
  identity.clientAccountId = 'a'
  get.mockReset()
  post.mockReset()
  Object.defineProperty(crypto, 'subtle', { value: webcrypto.subtle, configurable: true })
  get.mockResolvedValue({
    data: {
      results: [
        {
          ...card,
          version: 'v2',
          documents: [
            { id: 3, name: 'старый.pdf', intact: true },
            { id: 4, name: 'Документ.txt', intact: true },
          ],
        },
      ],
    },
  })
  post.mockResolvedValue(success)
})
function mount(onUpdated = vi.fn()) {
  return render(<DocumentUpload card={card} onUpdated={onUpdated} />)
}
async function select(f: File | File[] = file) {
  await userEvent.upload(screen.getByLabelText('Файлы компании'), f)
}
test('uploads base64 once, stores only fingerprints, then requires explicit comparison', async () => {
  const updated = vi.fn()
  mount(updated)
  await select()
  await userEvent.dblClick(screen.getByRole('button', { name: 'Загрузить файлы' }))
  await waitFor(() => expect(post).toHaveBeenCalledTimes(1))
  expect(post).toHaveBeenCalledWith(
    '/api/client/v1/trading/terms/1/documents',
    { date: '2026-11-20', version: 'v1', files: [{ name: 'Документ.txt', data: 'YWJj' }] },
    { skipAuthRefresh: true },
  )
  await screen.findByText(/Загрузка подтверждена сервером/)
  const record = JSON.parse(sessionStorage.getItem(key)!)
  expect(record.files).toEqual([
    { name: file.name, size: 3, sha256: 'ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad' },
  ])
  expect(sessionStorage.getItem(key)).not.toContain('YWJj')
  expect(document.body).not.toHaveTextContent('/secret/path')
  await userEvent.click(screen.getByRole('button', { name: 'Обновить карточку для сверки файлов' }))
  expect(await screen.findByText(/Совпадение имён не доказывает/)).toBeInTheDocument()
  expect(screen.getByText('Текущие идентификаторы документов: 3, 4.')).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Сверил документы и завершить попытку' }))
  expect(sessionStorage.getItem(key)).toBeNull()
  expect(updated).toHaveBeenCalled()
})
test.each([{ status: 409 }, { status: 500 }, { kind: 'network' }, { status: 401 }])(
  'blocks repeat and restores evidence on rejection %o',
  async (error) => {
    post.mockRejectedValue(error)
    const view = mount()
    await select()
    await userEvent.click(screen.getByRole('button', { name: 'Загрузить файлы' }))
    expect(await screen.findByText(/Результат загрузки не подтверждён или запрос отклонён/)).toBeInTheDocument()
    expect(screen.getByLabelText('Файлы компании')).toBeDisabled()
    expect(post).toHaveBeenCalledTimes(1)
    view.unmount()
    mount()
    expect(screen.getByText(/Результат загрузки неизвестен или отклонён/)).toBeInTheDocument()
    expect(screen.getByText(/Документ.txt · 3 байт/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Загрузить файлы' })).toBeDisabled()
  },
)
test.each([
  { data: { version: 'v2', documents: [] } },
  { data: { version: 'v2', documents: [{ document_id: 3, status: 'unverified' }] } },
  { data: {} },
])('malformed success does not allow another upload', async (result) => {
  post.mockResolvedValue(result)
  mount()
  await select()
  await userEvent.click(screen.getByRole('button', { name: 'Загрузить файлы' }))
  expect(await screen.findByText(/Результат загрузки не подтверждён или запрос отклонён/)).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Загрузить файлы' })).toBeDisabled()
  expect(JSON.parse(sessionStorage.getItem(key)!).confirmed).toBe(false)
})
test('does not unlock when the current card is unavailable or refresh fails', async () => {
  post.mockRejectedValue({ status: 409 })
  get.mockResolvedValueOnce({ data: { results: [] } }).mockRejectedValueOnce({ status: 500 })
  mount()
  await select()
  await userEvent.click(screen.getByRole('button', { name: 'Загрузить файлы' }))
  await screen.findByText(/Результат загрузки не подтверждён или запрос отклонён/)
  await userEvent.click(screen.getByRole('button', { name: 'Обновить карточку для сверки файлов' }))
  expect(await screen.findByText(/Карточка недоступна/)).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Обновить карточку для сверки файлов' }))
  expect(await screen.findByText(/Не удалось обновить карточку/)).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Сверил документы и завершить попытку' })).not.toBeInTheDocument()
})
test('in-flight upload remains blocked on remount and success is delivered to the owner', async () => {
  let finish!: (result: unknown) => void
  post.mockImplementation(
    () =>
      new Promise((resolve) => {
        finish = resolve
      }),
  )
  const view = mount()
  await select()
  await userEvent.click(screen.getByRole('button', { name: 'Загрузить файлы' }))
  await waitFor(() => expect(post).toHaveBeenCalled())
  view.unmount()
  mount()
  expect(screen.getByRole('button', { name: 'Обновить карточку для сверки файлов' })).toBeDisabled()
  finish(success)
  expect(await screen.findByText(/Загрузка подтверждена сервером/)).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Обновить карточку для сверки файлов' })).toBeEnabled()
})
test('isolates pending attempts per account and user', async () => {
  post.mockRejectedValue({ kind: 'network' })
  const view = mount()
  await select()
  await userEvent.click(screen.getByRole('button', { name: 'Загрузить файлы' }))
  await screen.findByText(/Результат загрузки не подтверждён или запрос отклонён/)
  view.unmount()
  identity.userId = 'other'
  const other = mount()
  expect(screen.queryByText(/Результат загрузки неизвестен/)).not.toBeInTheDocument()
  other.unmount()
  identity.userId = 'u'
  mount()
  expect(screen.getByText(/Результат загрузки неизвестен/)).toBeInTheDocument()
})
test.each([
  new File([], 'empty.txt'),
  new File(['a'], 'папка/файл.txt'),
  new File(['a'], 'file.' + 'x'.repeat(40)),
  new File([new Uint8Array(10 * 1024 * 1024 + 1)], 'large.bin'),
])('rejects invalid files without sending', async (bad) => {
  mount()
  await select(bad)
  await userEvent.click(screen.getByRole('button', { name: 'Загрузить файлы' }))
  expect(screen.getByRole('status')).toBeInTheDocument()
  expect(post).not.toHaveBeenCalled()
})
test('rejects too many files without sending', async () => {
  mount()
  await select(Array.from({ length: 11 }, (_, i) => new File(['x'], `${i}.txt`)))
  await userEvent.click(screen.getByRole('button', { name: 'Загрузить файлы' }))
  expect(screen.getByText(/от 1 до 10 файлов/)).toBeInTheDocument()
  expect(post).not.toHaveBeenCalled()
})

test('does not expose upload for invoice or a card without version', () => {
  const first = render(<DocumentUpload card={{ ...card, offer_type: 'invoice' }} onUpdated={vi.fn()} />)
  expect(screen.queryByRole('button')).not.toBeInTheDocument()
  first.unmount()
  render(<DocumentUpload card={{ ...card, version: '' }} onUpdated={vi.fn()} />)
  expect(screen.queryByRole('button')).not.toBeInTheDocument()
})
test('file read failure sends nothing and does not create a pending record', async () => {
  const spy = vi.spyOn(FileReader.prototype, 'readAsDataURL').mockImplementation(function (this: FileReader) {
    this.onerror?.(new ProgressEvent('error') as ProgressEvent<FileReader>)
  })
  mount()
  await select()
  await userEvent.click(screen.getByRole('button', { name: 'Загрузить файлы' }))
  expect(await screen.findByText(/Не удалось прочитать файлы/)).toBeInTheDocument()
  expect(post).not.toHaveBeenCalled()
  expect(sessionStorage.getItem(key)).toBeNull()
  spy.mockRestore()
})
test('duplicate returned ids cannot confirm a multi-file upload', async () => {
  post.mockResolvedValue({
    data: {
      version: 'v2',
      documents: [
        { document_id: 4, status: 'unverified' },
        { document_id: 4, status: 'unverified' },
      ],
    },
  })
  mount()
  await select([file, new File(['x'], 'ещё.txt')])
  await userEvent.click(screen.getByRole('button', { name: 'Загрузить файлы' }))
  expect(await screen.findByText(/Результат загрузки не подтверждён или запрос отклонён/)).toBeInTheDocument()
  expect(JSON.parse(sessionStorage.getItem(key)!).confirmed).toBe(false)
})
test('enforces total package limit before reading files', async () => {
  const big = new Uint8Array(7 * 1024 * 1024)
  mount()
  await select([new File([big], '1.bin'), new File([big], '2.bin'), new File([big], '3.bin')])
  await userEvent.click(screen.getByRole('button', { name: 'Загрузить файлы' }))
  expect(screen.getByRole('status')).toHaveTextContent('всего до 20 МиБ')
  expect(post).not.toHaveBeenCalled()
})

test('corrupted pending evidence fails closed and requires manual comparison', async () => {
  sessionStorage.setItem(key, '{broken')
  mount()
  expect(screen.getByText(/Сведения о попытке повреждены/)).toBeInTheDocument()
  expect(screen.getByText(/Идентификаторы документов до загрузки: неизвестно/)).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Загрузить файлы' })).toBeDisabled()
  await userEvent.click(screen.getByRole('button', { name: 'Обновить карточку для сверки файлов' }))
  expect(await screen.findByRole('button', { name: 'Сверил документы и завершить попытку' })).toBeInTheDocument()
})
test('can reconcile when there were no previous documents', async () => {
  const empty = { ...card, documents: [], company_documents: [] }
  get.mockResolvedValue({ data: { results: [{ ...empty, version: 'v2' }] } })
  render(<DocumentUpload card={empty} onUpdated={vi.fn()} />)
  await select()
  await userEvent.click(screen.getByRole('button', { name: 'Загрузить файлы' }))
  await screen.findByText(/Загрузка подтверждена сервером/)
  expect(screen.getByText(/Идентификаторы документов до загрузки: нет/)).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Обновить карточку для сверки файлов' }))
  expect(await screen.findByText('Текущие идентификаторы документов: нет.')).toBeInTheDocument()
})

test('a success claiming a verified file remains unconfirmed', async () => {
  post.mockResolvedValue({ data: { version: 'v2', documents: [{ document_id: 4, status: 'verified' }] } })
  mount()
  await select()
  await userEvent.click(screen.getByRole('button', { name: 'Загрузить файлы' }))
  expect(await screen.findByText(/Результат загрузки не подтверждён или запрос отклонён/)).toBeInTheDocument()
  expect(JSON.parse(sessionStorage.getItem(key)!).confirmed).toBe(false)
})
test.each([
  { ...card, documents: undefined },
  { ...card, company_documents: undefined },
  { ...card, documents: [{ name: 'без id' }] },
])('refuses uploading without complete baseline metadata', async (incomplete) => {
  render(<DocumentUpload card={incomplete} onUpdated={vi.fn()} />)
  await select()
  await userEvent.click(screen.getByRole('button', { name: 'Загрузить файлы' }))
  expect(screen.getByText(/Список документов неполон/)).toBeInTheDocument()
  expect(post).not.toHaveBeenCalled()
  expect(sessionStorage.getItem(key)).toBeNull()
})
test('incomplete fresh document metadata does not allow reconciliation', async () => {
  post.mockRejectedValue({ status: 409 })
  get.mockResolvedValue({ data: { results: [{ ...card, documents: undefined }] } })
  mount()
  await select()
  await userEvent.click(screen.getByRole('button', { name: 'Загрузить файлы' }))
  await screen.findByText(/Результат загрузки не подтверждён или запрос отклонён/)
  await userEvent.click(screen.getByRole('button', { name: 'Обновить карточку для сверки файлов' }))
  expect(await screen.findByText(/Карточка недоступна/)).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Сверил документы и завершить попытку' })).not.toBeInTheDocument()
})

describe('unfinished withdrawal or restore of the offer (lifecycle key)', () => {
  const lifecycle = 'trading-lifecycle-v1:a:u'
  const notice = 'Сначала завершите или сверьте незавершённую операцию снятия или восстановления предложения.'
  test('disables the file field and the button and explains why, until the key is removed', async () => {
    sessionStorage.setItem(lifecycle, '{}')
    mount()
    const input = screen.getByLabelText('Файлы компании')
    const button = screen.getByRole('button', { name: 'Загрузить файлы' })
    expect(input).toBeDisabled()
    expect(button).toBeDisabled()
    expect(screen.getByRole('status')).toHaveTextContent(notice)
    expect(button).toHaveAccessibleDescription(notice)
    act(() => removePersisted(lifecycle))
    expect(input).toBeEnabled()
    expect(screen.queryByText(notice)).not.toBeInTheDocument()
    expect(button).toBeDisabled() // no files chosen yet
    await select()
    expect(screen.getByRole('button', { name: 'Загрузить файлы' })).toBeEnabled()
  })
  test('the key written while files are chosen blocks the button at once and nothing is sent', async () => {
    mount()
    await select()
    const button = screen.getByRole('button', { name: 'Загрузить файлы' })
    expect(button).toBeEnabled()
    act(() => {
      sessionStorage.setItem(lifecycle, '{}')
      announcePersisted(lifecycle)
    })
    expect(button).toBeDisabled()
    expect(screen.getByText(notice)).toBeInTheDocument()
    await userEvent.click(button)
    expect(post).not.toHaveBeenCalled()
  })
  test('the file share checkboxes stay disabled while the key is present', () => {
    sessionStorage.setItem(lifecycle, '{}')
    render(
      <DocumentUpload
        card={{
          ...card,
          documents: [{ id: 3, name: 'a.pdf', intact: true, status: 'unverified', share_selected: false }],
        }}
        onUpdated={vi.fn()}
      />,
    )
    expect(screen.getByRole('checkbox', { name: 'Для отправки: a.pdf' })).toBeDisabled()
  })
  test('the automatic upload of the created offer does not start with the key; it is not restarted after the key is removed, the chosen files stay for the button', async () => {
    sessionStorage.setItem(lifecycle, '{}')
    render(<DocumentUpload card={card} onUpdated={vi.fn()} initialFiles={[file]} autoUpload />)
    await new Promise((resolve) => setTimeout(resolve, 20))
    expect(post).not.toHaveBeenCalled()
    expect(screen.getByRole('button', { name: 'Загрузить файлы' })).toBeDisabled()
    act(() => removePersisted(lifecycle))
    await new Promise((resolve) => setTimeout(resolve, 20))
    expect(post).not.toHaveBeenCalled()
    const button = screen.getByRole('button', { name: 'Загрузить файлы' })
    expect(button).toBeEnabled()
    await userEvent.click(button)
    await waitFor(() => expect(post).toHaveBeenCalledTimes(1))
  })
})
