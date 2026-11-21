// Characterization (step 0 of the Trading refactor): the document upload of an existing card. Double click,
// lost response, reload with an unfinished upload and with an upload still in flight, and the explicit comparison
// that ends the attempt. The in-flight reload case also pins what a freshly mounted card sees when the answer of
// the earlier mounted card arrives (shared state of the attempt in one tab). Observed through UI and sessionStorage.
import { webcrypto } from 'node:crypto'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { DocumentUpload } from './ui/DocumentUpload'

const api = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn(), identity: { userId: 'u', clientAccountId: 'a' } }))
vi.mock('@/core/api/apiClient', () => ({ apiClient: { get: api.get, post: api.post } }))
vi.mock('@/core/auth/useAuth', () => ({ useAuth: () => ({ user: api.identity }) }))

const date = '2026-11-20'
const key = `trading-upload-v1:a:u:${date}:1`
const sha = 'ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad'
const card = {
  term_id: 1,
  company: 'Компания',
  inn: null,
  source_chat: 'Чат',
  date,
  offer_type: 'company',
  terms: {},
  client_fields: {},
  unknown: [],
  match: 'full',
  version: 'v1',
  documents: [{ id: 3, name: 'старый.pdf', intact: true }],
  company_documents: [],
}
const file = new File(['abc'], 'Документ.txt', { type: 'text/plain' })
const answer = { data: { version: 'v2', documents: [{ document_id: 4, status: 'unverified' }] } }
const lost = { kind: 'timeout' }
const deferred = () => {
  let resolve!: (value: unknown) => void
  let reject!: (error: unknown) => void
  const promise = new Promise((ok, fail) => {
    resolve = ok
    reject = fail
  })
  return { promise, resolve, reject }
}
beforeEach(() => {
  sessionStorage.clear()
  api.identity.userId = 'u'
  api.identity.clientAccountId = 'a'
  api.get.mockReset()
  api.post.mockReset()
  Object.defineProperty(crypto, 'subtle', { value: webcrypto.subtle, configurable: true })
  api.get.mockResolvedValue({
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
})
const mount = (onUpdated = vi.fn()) => render(<DocumentUpload card={card} onUpdated={onUpdated} />)
const choose = () => userEvent.upload(screen.getByLabelText('Файлы компании'), file)
const upload = () => userEvent.click(screen.getByRole('button', { name: 'Загрузить файлы' }))

describe('document upload', () => {
  test('a double click sends one request; the evidence is stored before the answer and the file input is locked', async () => {
    const pending = deferred()
    api.post.mockReturnValueOnce(pending.promise)
    mount()
    await choose()
    await userEvent.dblClick(screen.getByRole('button', { name: 'Загрузить файлы' }))
    await waitFor(() => expect(api.post).toHaveBeenCalledTimes(1))
    expect(JSON.parse(sessionStorage.getItem(key)!)).toMatchObject({
      version: 'v1',
      files: [{ name: 'Документ.txt', size: 3, sha256: sha }],
      before: [3],
      confirmed: false,
    })
    expect(screen.getByLabelText('Файлы компании')).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Загрузить файлы' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Обновить карточку для сверки файлов' })).toBeDisabled()
    await act(async () => {
      pending.resolve(answer)
    })
    expect(await screen.findByText(/Загрузка подтверждена сервером/)).toBeInTheDocument()
    expect(api.post).toHaveBeenCalledTimes(1)
  })

  test('two submits in the same tick (before any re-render) still send exactly one request', async () => {
    const pending = deferred()
    api.post.mockReturnValueOnce(pending.promise)
    mount()
    await choose()
    const form = screen.getByRole('button', { name: 'Загрузить файлы' }).closest('form')!
    act(() => {
      fireEvent.submit(form)
      fireEvent.submit(form)
    })
    await waitFor(() => expect(api.post).toHaveBeenCalledTimes(1))
    await act(async () => {})
    expect(api.post).toHaveBeenCalledTimes(1)
    await act(async () => {
      pending.resolve(answer)
    })
    expect(await screen.findByText(/Загрузка подтверждена сервером/)).toBeInTheDocument()
    expect(api.post).toHaveBeenCalledTimes(1)
  })

  test('a lost response is not retried; after reload the same evidence is shown and no new upload is offered', async () => {
    api.post.mockRejectedValue(lost)
    const view = mount()
    await choose()
    await upload()
    expect(await screen.findByText(/Результат загрузки не подтверждён или запрос отклонён/)).toBeInTheDocument()
    await act(async () => {})
    expect(api.post).toHaveBeenCalledTimes(1)
    expect(JSON.parse(sessionStorage.getItem(key)!)).toMatchObject({ confirmed: false, added: [] })
    expect(screen.getByLabelText('Файлы компании')).toBeDisabled()
    view.unmount()
    mount()
    expect(screen.getByText(/Результат загрузки неизвестен или отклонён/)).toBeInTheDocument()
    expect(screen.getByText(new RegExp(`Документ.txt · 3 байт · SHA-256 ${sha}`))).toBeInTheDocument()
    expect(screen.getByText(/Версия до загрузки: v1\. Идентификаторы документов до загрузки: 3\./)).toBeInTheDocument()
    expect(screen.getByLabelText('Файлы компании')).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Загрузить файлы' })).toBeDisabled()
    expect(api.post).toHaveBeenCalledTimes(1)
  })

  test('after reload the explicit comparison ends the attempt and allows a new selection; nothing is posted by it', async () => {
    api.post.mockRejectedValue(lost)
    const view = mount()
    await choose()
    await upload()
    await screen.findByText(/Результат загрузки не подтверждён или запрос отклонён/)
    view.unmount()
    const updated = vi.fn()
    mount(updated)
    await userEvent.click(screen.getByRole('button', { name: 'Обновить карточку для сверки файлов' }))
    expect(await screen.findByText('Текущие идентификаторы документов: 3, 4.')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Сверил документы и завершить попытку' }))
    expect(sessionStorage.getItem(key)).toBeNull()
    expect(screen.getByLabelText('Файлы компании')).toBeEnabled()
    expect(updated).toHaveBeenCalled()
    expect(api.post).toHaveBeenCalledTimes(1)
  })

  test('reload while the request is in flight: the new card is locked and shows the confirmed result when the answer arrives', async () => {
    const pending = deferred()
    api.post.mockReturnValueOnce(pending.promise)
    const view = mount()
    await choose()
    await upload()
    await waitFor(() => expect(api.post).toHaveBeenCalledTimes(1))
    view.unmount()
    mount()
    expect(screen.getByText(/Результат загрузки неизвестен или отклонён/)).toBeInTheDocument()
    expect(screen.getByLabelText('Файлы компании')).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Обновить карточку для сверки файлов' })).toBeDisabled()
    await act(async () => {
      pending.resolve(answer)
    })
    expect(await screen.findByText(/Загрузка подтверждена сервером/)).toBeInTheDocument()
    expect(screen.getByText('Получены идентификаторы: 4.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Обновить карточку для сверки файлов' })).toBeEnabled()
    expect(JSON.parse(sessionStorage.getItem(key)!)).toMatchObject({ confirmed: true, added: [4] })
    expect(api.post).toHaveBeenCalledTimes(1)
  })

  test('a lost response that arrives after reload leaves the new card with the unknown outcome and enabled comparison', async () => {
    const pending = deferred()
    api.post.mockReturnValueOnce(pending.promise)
    const view = mount()
    await choose()
    await upload()
    await waitFor(() => expect(api.post).toHaveBeenCalledTimes(1))
    view.unmount()
    mount()
    await act(async () => {
      pending.reject(lost)
    })
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Обновить карточку для сверки файлов' })).toBeEnabled(),
    )
    expect(screen.getByText(/Результат загрузки неизвестен или отклонён/)).toBeInTheDocument()
    expect(screen.getByLabelText('Файлы компании')).toBeDisabled()
    expect(api.post).toHaveBeenCalledTimes(1)
  })
})
