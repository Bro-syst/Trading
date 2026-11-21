import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { Documents } from './Documents'
const get = vi.hoisted(() => vi.fn())
vi.mock('@/core/api/apiClient', () => ({ apiClient: { get } }))
const doc = {
  id: 1,
  name: 'Счёт № 1.pdf',
  intact: true,
  status: 'unverified',
  classification: 'company',
  share_url: 'secret-token',
}
const second = { id: 2, name: 'Второй.pdf', intact: true, status: 'verified', classification: 'invoice' }
beforeEach(() => {
  get.mockReset()
  get.mockResolvedValue({ data: new Blob(['данные'], { type: 'application/pdf' }) })
  URL.createObjectURL = vi.fn(() => 'blob:document')
  URL.revokeObjectURL = vi.fn()
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
})
afterEach(() => vi.restoreAllMocks())
test('shows in-scope and other company files without duplicate or public URL', () => {
  render(<Documents documents={[doc]} companyDocuments={[doc, second]} />)
  expect(screen.getAllByText('Счёт № 1.pdf')).toHaveLength(1)
  expect(screen.getByText('Другие документы компании')).toBeInTheDocument()
  expect(screen.getByText(/не подтверждена/)).toBeInTheDocument()
  expect(screen.getByText(/не подтверждён/)).toBeInTheDocument()
  expect(document.body).not.toHaveTextContent('secret-token')
})
test('downloads exact bytes as a private blob with Unicode filename and revokes the URL', async () => {
  const data = new Blob([new Uint8Array([0, 1, 127, 255])])
  get.mockResolvedValue({ data })
  let name = ''
  const spy = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
    name = this.download
  })
  render(<Documents documents={[doc]} companyDocuments={[]} />)
  await userEvent.click(screen.getByRole('button', { name: 'Скачать Счёт № 1.pdf' }))
  await waitFor(() => expect(spy).toHaveBeenCalled())
  expect(get).toHaveBeenCalledWith(
    '/api/client/v1/trading/documents/1',
    expect.objectContaining({ responseType: 'blob', signal: expect.any(AbortSignal) }),
  )
  expect(URL.createObjectURL).toHaveBeenCalledWith(data)
  expect(name).toBe('Счёт № 1.pdf')
  expect(URL.revokeObjectURL).toHaveBeenCalledWith('blob:document')
})
test.each([401, 409, 500])('does not download a failed response %s and permits retry', async (status) => {
  get.mockRejectedValueOnce({ status })
  render(<Documents documents={[doc]} companyDocuments={[]} />)
  await userEvent.click(screen.getByRole('button', { name: 'Скачать Счёт № 1.pdf' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Не удалось скачать файл')
  expect(URL.createObjectURL).not.toHaveBeenCalled()
  await userEvent.click(screen.getByRole('button', { name: 'Скачать Счёт № 1.pdf' }))
  await waitFor(() => expect(URL.createObjectURL).toHaveBeenCalledTimes(1))
})
test('unavailable and malformed documents cannot be downloaded', () => {
  render(
    <Documents
      documents={[
        { ...doc, intact: false },
        { id: -1, name: 'Неверный', intact: true },
      ]}
      companyDocuments={[]}
    />,
  )
  expect(screen.getByText('Файл недоступен или изменён')).toBeInTheDocument()
  expect(screen.getByText(/Сведения о документе неполны/)).toBeInTheDocument()
  expect(screen.queryByRole('button')).not.toBeInTheDocument()
})
test('aborts on unmount and never starts a download after completion', async () => {
  let finish!: (value: unknown) => void
  get.mockImplementation(
    () =>
      new Promise((resolve) => {
        finish = resolve
      }),
  )
  const view = render(<Documents documents={[doc]} companyDocuments={[]} />)
  await userEvent.click(screen.getByRole('button', { name: 'Скачать Счёт № 1.pdf' }))
  const signal = get.mock.calls[0][1].signal as AbortSignal
  view.unmount()
  expect(signal.aborted).toBe(true)
  finish({ data: new Blob(['x']) })
  await waitFor(() => expect(URL.createObjectURL).not.toHaveBeenCalled())
})
test('downloads independent files concurrently', async () => {
  const resolvers: Array<(value: unknown) => void> = []
  get.mockImplementation(
    () =>
      new Promise((resolve) => {
        resolvers.push(resolve)
      }),
  )
  render(<Documents documents={[doc, second]} companyDocuments={[]} />)
  await userEvent.click(screen.getByRole('button', { name: 'Скачать Счёт № 1.pdf' }))
  await userEvent.click(screen.getByRole('button', { name: 'Скачать Второй.pdf' }))
  expect(get).toHaveBeenCalledTimes(2)
  resolvers.forEach((resolve) => resolve({ data: new Blob(['x']) }))
  await waitFor(() => expect(URL.createObjectURL).toHaveBeenCalledTimes(2))
})

test('empty lists and incomplete metadata stay explicit', () => {
  const view = render(<Documents documents={null} companyDocuments={undefined} />)
  expect(screen.getByText('Документы не указаны.')).toBeInTheDocument()
  view.unmount()
  render(
    <Documents
      documents={[
        null,
        { id: '1', name: 'x', intact: true },
        { id: 2, name: null, intact: true },
        { id: 3, name: 'x' },
      ]}
      companyDocuments={[]}
    />,
  )
  expect(screen.getAllByText(/Сведения о документе неполны/)).toHaveLength(4)
})
test('other documents are deduplicated and missing status stays unknown', () => {
  render(
    <Documents documents={[]} companyDocuments={[second, second, { ...doc, status: null, classification: null }]} />,
  )
  expect(screen.getAllByText('Второй.pdf')).toHaveLength(1)
  expect(screen.getByText('Не указаны.')).toBeInTheDocument()
  expect(screen.getByText(/Тип не указан/)).toBeInTheDocument()
})
test('rejects non-blob response and sanitizes path-like filenames', async () => {
  get.mockResolvedValueOnce({ data: { error: 'ошибка' } }).mockResolvedValueOnce({ data: new Blob(['ok']) })
  let name = ''
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
    name = this.download
  })
  render(<Documents documents={[{ ...doc, name: 'папка/файл.pdf' }]} companyDocuments={[]} />)
  await userEvent.click(screen.getByRole('button', { name: 'Скачать папка/файл.pdf' }))
  expect(await screen.findByRole('alert')).toBeInTheDocument()
  expect(URL.createObjectURL).not.toHaveBeenCalled()
  await userEvent.click(screen.getByRole('button', { name: 'Скачать папка/файл.pdf' }))
  await waitFor(() => expect(name).toBe('папка_файл.pdf'))
})
