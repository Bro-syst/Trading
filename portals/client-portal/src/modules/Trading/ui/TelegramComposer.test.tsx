import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { TelegramComposer } from './TelegramComposer'
import { activateCompose, clearCompose, updateCompose } from '../model/telegramComposeState'
const api = vi.hoisted(() => ({
  getTelegramStatus: vi.fn(),
  getTelegramCandidates: vi.fn(),
  createPreview: vi.fn(),
  uploadMessageFile: vi.fn(),
  copyMessageFile: vi.fn(),
  getMessageFileByKey: vi.fn(),
  getMessageFile: vi.fn(),
  searchOffers: vi.fn(),
  sendMessage: vi.fn(),
  getOperationByKey: vi.fn(),
}))
vi.mock('../api/telegramApi', () => api)
vi.mock('../api/telegramCandidatesApi', () => api)
vi.mock('../api/telegramComposeApi', () => api)
vi.mock('../api/tradingApi', () => api)
vi.mock('../api/telegramDeliveryApi', () => api)
const uuid = '12345678-1234-4234-8234-123456789abc'
const other = '22345678-1234-4234-8234-123456789abc'
const owner = 'account:user'
const candidate = {
  bindingId: uuid,
  internalChatId: 1,
  internalName: 'Same',
  telegramTitle: 'Group',
  telegramChatId: '-100',
  lifecycle: 'active',
  recipient: true,
  provenance: { identity: 'confirmed' },
  state: 'unavailable',
}
const file = {
  fileId: other,
  name: 'file.txt',
  mimeType: 'text/plain',
  sizeBytes: 1,
  sha256: 'a'.repeat(64),
  state: 'available' as const,
}
const preview = {
  previewId: uuid,
  revision: 'r',
  botRevision: 'b',
  deliveryMode: 'separate',
  captionFileId: null,
  coverage: 'partial',
  recipients: [
    {
      bindingId: uuid,
      internalChatId: 1,
      internalName: 'Same',
      telegramTitle: 'Group',
      botId: '42',
      telegramChatId: '-100',
      bindingRevision: 'br',
      parts: [{ partId: uuid, order: 1, kind: 'text', text: 'hello', file: null }],
    },
  ],
  excluded: [],
}
const mount = (seed: { owner: string; nonce: string; sourceId: number; recipientIds: number[] } | null = null) =>
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <TelegramComposer owner={owner} seed={seed} />
    </QueryClientProvider>,
  )
async function open() {
  const view = mount()
  await userEvent.click(screen.getByRole('button', { name: 'Подготовить сообщение Telegram' }))
  await screen.findByLabelText(/Same \(ID 1\)/)
  return view
}
beforeEach(() => {
  clearCompose(owner)
  sessionStorage.clear()
  vi.resetAllMocks()
  api.getTelegramStatus.mockResolvedValue({
    uploadLimits: { maxFiles: 10, maxFileBytes: 10485760, maxTotalBytes: 20971520 },
    collector: { archiveAccess: 'unavailable' },
    quarantine: { delivery: { state: 'clear', restrictions: [], checkedAt: '2026-01-01T00:00:00Z' } },
  })
  api.getTelegramCandidates.mockResolvedValue({ items: [candidate], nextCursor: null })
  api.createPreview.mockResolvedValue(preview)
  api.uploadMessageFile.mockResolvedValue(file)
  api.copyMessageFile.mockResolvedValue(file)
  api.getMessageFileByKey.mockRejectedValue({ kind: 'not_found', status: 404 })
  api.getMessageFile.mockResolvedValue(file)
})
afterEach(() => act(() => clearCompose(owner)))
test('prepares text preview directly and does not send', async () => {
  await open()
  expect(screen.getByText(/Входящий архив недоступен/)).toBeInTheDocument()
  await userEvent.click(screen.getByLabelText(/Same \(ID 1\)/))
  await userEvent.type(screen.getByLabelText('Текст сообщения'), 'hello')
  await userEvent.click(screen.getByRole('button', { name: 'Показать предпросмотр' }))
  expect(api.createPreview).toHaveBeenCalledWith({
    binding_ids: [uuid],
    text: 'hello',
    file_ids: [],
    delivery_mode: 'separate',
    caption_file_id: null,
  })
  expect(await screen.findByRole('region', { name: 'Предпросмотр сервера' })).toHaveTextContent('hello')
  expect(screen.getByRole('button', { name: 'Подтвердить отправку' })).toBeInTheDocument()
})
test('route preselect maps a confirmed unavailable binding and explicitly preserves unmatched IDs', async () => {
  mount({ owner, nonce: 'n', sourceId: 5, recipientIds: [1, 99] })
  expect(await screen.findByLabelText(/Same \(ID 1\)/)).toBeChecked()
  expect(screen.getByText(/ID 99:/)).toHaveTextContent('нет однозначной подтверждённой привязки')
  await userEvent.type(screen.getByLabelText('Текст сообщения'), 'hello')
  expect(screen.getByRole('button', { name: 'Показать предпросмотр' })).toBeDisabled()
  await userEvent.click(screen.getByRole('button', { name: 'Исключить внутренний чат 99' }))
  expect(screen.getByRole('button', { name: 'Показать предпросмотр' })).toBeEnabled()
})
test('multiple files are persisted before upload, first file is caption and mode can be changed explicitly', async () => {
  await open()
  await userEvent.click(screen.getByLabelText(/Same \(ID 1\)/))
  await userEvent.type(screen.getByLabelText('Текст сообщения'), 'hello')
  const upload = screen.getByLabelText('Выбрать файлы с устройства')
  await userEvent.upload(upload, new File(['a'], 'file.txt', { type: 'text/plain' }))
  await waitFor(() => expect(screen.getByText(/file.txt — Готов/)).toBeInTheDocument())
  expect(screen.getByLabelText('Текст как подпись к файлу')).toBeChecked()
  expect(screen.getByLabelText('Файл с подписью', { selector: 'select' })).toHaveValue(other)
  await userEvent.click(screen.getByRole('button', { name: 'Показать предпросмотр' }))
  expect(api.createPreview).toHaveBeenCalledWith(
    expect.objectContaining({ delivery_mode: 'caption', caption_file_id: other, file_ids: [other] }),
  )
  await userEvent.click(screen.getByLabelText('Отдельные текст и файлы'))
  expect(screen.queryByRole('region', { name: 'Предпросмотр сервера' })).not.toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Показать предпросмотр' }))
  expect(api.createPreview).toHaveBeenLastCalledWith(
    expect.objectContaining({ delivery_mode: 'separate', caption_file_id: null }),
  )
})
test('long caption is not truncated or switched; separate permits it', async () => {
  await open()
  await userEvent.click(screen.getByLabelText(/Same \(ID 1\)/))
  await userEvent.type(screen.getByLabelText('Текст сообщения'), 'a')
  await userEvent.upload(screen.getByLabelText('Выбрать файлы с устройства'), new File(['a'], 'file.txt'))
  await waitFor(() => expect(screen.getByLabelText('Текст как подпись к файлу')).toBeChecked())
  const text = '😀'.repeat(513)
  act(() => updateCompose(owner, { text, preview: null }))
  expect(await screen.findByRole('alert')).toHaveTextContent('превышает 1024')
  expect(screen.getByRole('button', { name: 'Показать предпросмотр' })).toBeDisabled()
  expect(screen.getByLabelText('Текст сообщения')).toHaveValue(text)
  await userEvent.click(screen.getByLabelText('Отдельные текст и файлы'))
  expect(screen.getByRole('button', { name: 'Показать предпросмотр' })).toBeEnabled()
})
test('document search retains form and passes offer/company scope from selected card', async () => {
  api.copyMessageFile
    .mockResolvedValueOnce(file)
    .mockResolvedValueOnce({ ...file, fileId: '32345678-1234-4234-8234-123456789abc' })
  api.searchOffers.mockResolvedValue({
    results: [
      {
        term_id: 7,
        company: 'Company',
        inn: null,
        date: '2026-01-01',
        source_chat: 'Source',
        offer_type: 'invoice',
        terms: {},
        client_fields: {},
        unknown: [],
        match: 'full',
        documents: [{ id: 11, name: 'Offer doc', intact: true, invoice_id: 2 }],
        company_documents: [{ id: 12, name: 'Company doc', intact: true, invoice_id: 3 }],
      },
    ],
    coverage_warning: 'partial',
  })
  await open()
  await userEvent.click(screen.getByLabelText(/Same \(ID 1\)/))
  await userEvent.type(screen.getByLabelText('Текст сообщения'), 'keep')
  await userEvent.click(screen.getByRole('button', { name: 'Найти документ предложения' }))
  fireEvent.change(screen.getByLabelText('Дата предложения'), { target: { value: '2026-01-01' } })
  await userEvent.click(screen.getByRole('button', { name: 'Найти' }))
  await userEvent.click(await screen.findByLabelText(/Offer doc/))
  await userEvent.click(screen.getByLabelText(/Company doc/))
  await userEvent.click(screen.getByRole('button', { name: 'Подготовить выбранные документы' }))
  await waitFor(() => expect(api.copyMessageFile).toHaveBeenCalledTimes(2))
  expect(api.copyMessageFile.mock.calls[0][0]).toEqual({
    document_id: 11,
    term_id: 7,
    offer_date: '2026-01-01',
    document_scope: 'offer',
  })
  expect(api.copyMessageFile.mock.calls[1][0]).toEqual({
    document_id: 12,
    term_id: 7,
    offer_date: '2026-01-01',
    document_scope: 'company',
  })
  expect(screen.getByLabelText('Текст сообщения')).toHaveValue('keep')
})
test('preview error checks each selected file without dropping the composition', async () => {
  api.createPreview.mockRejectedValue({ kind: 'conflict', status: 409, code: 'file_not_available' })
  api.getMessageFile.mockResolvedValue({ ...file, state: 'corrupt' })
  await open()
  await userEvent.click(screen.getByLabelText(/Same \(ID 1\)/))
  await userEvent.type(screen.getByLabelText('Текст сообщения'), 'hello')
  await userEvent.upload(screen.getByLabelText('Выбрать файлы с устройства'), new File(['a'], 'file.txt'))
  await waitFor(() => expect(screen.getByText(/file.txt — Готов/)).toBeInTheDocument())
  await userEvent.click(screen.getByRole('button', { name: 'Показать предпросмотр' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Не удалось подготовить')
  expect(api.getMessageFile).toHaveBeenCalledWith(other)
  expect(screen.getByText(/file.txt — Повреждён/)).toBeInTheDocument()
  expect(screen.getByLabelText('Текст сообщения')).toHaveValue('hello')
})
test('unavailable session storage blocks file preparation but leaves text intact', async () => {
  await open()
  await userEvent.type(screen.getByLabelText('Текст сообщения'), 'keep')
  const storage = vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
    throw new Error('denied')
  })
  await userEvent.upload(screen.getByLabelText('Выбрать файлы с устройства'), new File(['a'], 'file.txt'))
  expect(await screen.findByText(/Хранилище намерений недоступно/)).toBeInTheDocument()
  expect(api.uploadMessageFile).not.toHaveBeenCalled()
  expect(screen.getByLabelText('Текст сообщения')).toHaveValue('keep')
  storage.mockRestore()
})
test('401/unmount preserves memory for the same employee without automatic mutation', async () => {
  api.createPreview.mockRejectedValue({ kind: 'unauthorized', status: 401 })
  const view = await open()
  await userEvent.click(screen.getByLabelText(/Same \(ID 1\)/))
  await userEvent.type(screen.getByLabelText('Текст сообщения'), 'retain')
  await userEvent.click(screen.getByRole('button', { name: 'Показать предпросмотр' }))
  await screen.findByRole('alert')
  view.unmount()
  await open()
  expect(screen.getByLabelText('Текст сообщения')).toHaveValue('retain')
  expect(api.createPreview).toHaveBeenCalledTimes(1)
})
test('404 recovery remains unresolved until explicit exclusion', async () => {
  const draft = activateCompose(owner)
  const intent = { kind: 'upload' as const, key: uuid }
  updateCompose(owner, {
    attachments: [{ intent, status: 'unknown', file: null, browserFile: null }],
    bindingIds: [uuid],
    text: 'retain',
  })
  sessionStorage.setItem(
    'telegram-compose-v1:account:user',
    JSON.stringify({ owner, draft_id: draft.draftId, items: [intent] }),
  )
  const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true)
  await open()
  expect(await screen.findByText(/Результат подготовки неизвестен/)).toBeInTheDocument()
  expect(screen.getByText(/Для новой загрузки исключите это намерение/)).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Показать предпросмотр' })).toBeDisabled()
  await userEvent.click(screen.getByRole('button', { name: /Исключить файл/ }))
  expect(confirm).toHaveBeenCalled()
  expect(screen.getByRole('button', { name: 'Показать предпросмотр' })).toBeEnabled()
  confirm.mockRestore()
})
test.each([
  [{ kind: 'not_found', status: 404, code: 'not_found' }, 'Подготовленный файл не найден или недоступен'],
  [{ kind: 'forbidden', status: 403, code: 'forbidden' }, 'Нет доступа к проверке подготовленного файла'],
  [{ kind: 'server', status: 503, code: 'storage_unavailable' }, 'Хранилище подготовленных файлов недоступно'],
  [{ kind: 'network' }, 'Не удалось проверить подготовленный файл из-за сети'],
] as const)('file verification error is specific and blocks preview', async (failure, label) => {
  api.createPreview.mockRejectedValue({ kind: 'conflict', status: 409, code: 'file_not_available' })
  api.getMessageFile.mockRejectedValue(failure)
  await open()
  await userEvent.click(screen.getByLabelText(/Same \(ID 1\)/))
  await userEvent.type(screen.getByLabelText('Текст сообщения'), 'hello')
  await userEvent.upload(screen.getByLabelText('Выбрать файлы с устройства'), new File(['a'], 'file.txt'))
  await screen.findByText(/file.txt — Готов/)
  await userEvent.click(screen.getByRole('button', { name: 'Показать предпросмотр' }))
  expect(await screen.findByText(new RegExp(label))).toBeInTheDocument()
  expect(screen.queryByText(/Результат подготовки неизвестен/)).not.toBeInTheDocument()
  expect(screen.queryByText(/Для новой загрузки исключите это намерение/)).not.toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Показать предпросмотр' })).toBeDisabled()
})
test.each([
  ['file_too_large', 'Файл превышает 10 МиБ'],
  ['request_too_large', 'Тело запроса превышает 14 МиБ'],
] as const)('413 %s presents its own limit without losing input', async (code, label) => {
  api.uploadMessageFile.mockRejectedValue({ kind: 'validation', status: 413, code })
  await open()
  await userEvent.type(screen.getByLabelText('Текст сообщения'), 'retain')
  await userEvent.upload(screen.getByLabelText('Выбрать файлы с устройства'), new File(['a'], 'file.txt'))
  expect(await screen.findByRole('alert')).toHaveTextContent(label)
  expect(screen.getByLabelText('Текст сообщения')).toHaveValue('retain')
})
test('does not show a preview for a composition changed during the request', async () => {
  let finish: (value: typeof preview) => void = () => {}
  api.createPreview.mockReturnValue(
    new Promise((resolve) => {
      finish = resolve
    }),
  )
  await open()
  await userEvent.click(screen.getByLabelText(/Same \(ID 1\)/))
  await userEvent.type(screen.getByLabelText('Текст сообщения'), 'hello')
  await userEvent.click(screen.getByRole('button', { name: 'Показать предпросмотр' }))
  fireEvent.change(screen.getByLabelText('Текст сообщения'), { target: { value: 'changed' } })
  await act(async () => finish(preview))
  expect(await screen.findByRole('alert')).toHaveTextContent('Состав изменился')
  expect(screen.queryByRole('region', { name: 'Предпросмотр сервера' })).not.toBeInTheDocument()
})
test('rejects an unpaired surrogate with a visible reason', async () => {
  await open()
  await userEvent.click(screen.getByLabelText(/Same \(ID 1\)/))
  fireEvent.change(screen.getByLabelText('Текст сообщения'), { target: { value: '\ud800' } })
  expect(screen.getByRole('alert')).toHaveTextContent('непарный суррогат')
  expect(screen.getByRole('button', { name: 'Показать предпросмотр' })).toBeDisabled()
})
test('caption accepts exactly 1024 UTF-16 units and blocks 1025', async () => {
  await open()
  await userEvent.click(screen.getByLabelText(/Same \(ID 1\)/))
  await userEvent.type(screen.getByLabelText('Текст сообщения'), 'a')
  await userEvent.upload(screen.getByLabelText('Выбрать файлы с устройства'), new File(['a'], 'file.txt'))
  await waitFor(() => expect(screen.getByLabelText('Текст как подпись к файлу')).toBeChecked())
  fireEvent.change(screen.getByLabelText('Текст сообщения'), { target: { value: '😀'.repeat(512) } })
  expect(screen.getByRole('button', { name: 'Показать предпросмотр' })).toBeEnabled()
  fireEvent.change(screen.getByLabelText('Текст сообщения'), { target: { value: '😀'.repeat(512) + 'x' } })
  expect(screen.getByRole('button', { name: 'Показать предпросмотр' })).toBeDisabled()
  expect(screen.getByRole('alert')).toHaveTextContent('превышает 1024')
})
test('does not apply a route seed belonging to another employee', async () => {
  mount({ owner: 'another:employee', nonce: 'old', sourceId: 5, recipientIds: [1] })
  expect(screen.queryByLabelText('Текст сообщения')).not.toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Подготовить сообщение Telegram' }))
  expect(await screen.findByLabelText(/Same \(ID 1\)/)).not.toBeChecked()
})
test('rechecks files, changes their order, chooses caption and excludes a ready snapshot', async () => {
  api.uploadMessageFile.mockResolvedValueOnce(file).mockResolvedValueOnce({ ...file, fileId: uuid, name: 'second.txt' })
  api.getMessageFile.mockImplementation(async (id: string) =>
    id === uuid ? { ...file, fileId: uuid, name: 'second.txt' } : file,
  )
  await open()
  await userEvent.click(screen.getByLabelText(/Same \(ID 1\)/))
  await userEvent.type(screen.getByLabelText('Текст сообщения'), 'hello')
  await userEvent.upload(screen.getByLabelText('Выбрать файлы с устройства'), [
    new File(['a'], 'file.txt'),
    new File(['b'], 'second.txt'),
  ])
  await screen.findByText(/second.txt — Готов/)
  await userEvent.click(screen.getByRole('button', { name: 'Вверх: second.txt 2' }))
  await userEvent.click(screen.getByRole('button', { name: 'Вниз: second.txt 1' }))
  await userEvent.selectOptions(screen.getByLabelText('Файл с подписью', { selector: 'select' }), uuid)
  expect(screen.getByLabelText('Файл с подписью', { selector: 'select' })).toHaveValue(uuid)
  await userEvent.click(screen.getByLabelText('Отдельные текст и файлы'))
  await userEvent.click(screen.getByLabelText('Текст как подпись к файлу'))
  await userEvent.click(screen.getByRole('button', { name: 'Сверить файлы' }))
  await waitFor(() => expect(api.getMessageFile).toHaveBeenCalledTimes(2))
  await userEvent.click(screen.getByRole('button', { name: 'Исключить файл: second.txt 2' }))
  expect(screen.queryByText(/second.txt — Готов/)).not.toBeInTheDocument()
})
test('failed preparation is explicitly retried with the original key', async () => {
  api.uploadMessageFile.mockRejectedValueOnce({ kind: 'network' }).mockResolvedValueOnce(file)
  await open()
  await userEvent.upload(screen.getByLabelText('Выбрать файлы с устройства'), new File(['a'], 'file.txt'))
  await screen.findByText(/Результат подготовки неизвестен/)
  await userEvent.click(screen.getByRole('button', { name: 'Подготовить выбранный файл' }))
  await screen.findByText(/file.txt — Готов/)
  expect(api.uploadMessageFile.mock.calls[0][1]).toBe(api.uploadMessageFile.mock.calls[1][1])
})
test('retries status and recipient reads after failure without losing entered text', async () => {
  api.getTelegramStatus.mockRejectedValueOnce({ kind: 'network' }).mockResolvedValueOnce({
    uploadLimits: { maxFiles: 10, maxFileBytes: 10485760, maxTotalBytes: 20971520 },
    collector: { archiveAccess: 'available' },
  })
  api.getTelegramCandidates
    .mockRejectedValueOnce({ kind: 'network' })
    .mockResolvedValueOnce({ items: [candidate], nextCursor: null })
  mount()
  await userEvent.click(screen.getByRole('button', { name: 'Подготовить сообщение Telegram' }))
  await userEvent.type(screen.getByLabelText('Текст сообщения'), 'retain')
  await userEvent.click(await screen.findByRole('button', { name: 'Обновить состояние' }))
  await userEvent.click(await screen.findByRole('button', { name: 'Обновить получателей' }))
  expect(await screen.findByLabelText(/Same \(ID 1\)/)).toBeInTheDocument()
  expect(screen.getByLabelText('Текст сообщения')).toHaveValue('retain')
})
test('warns before leaving a nonempty draft and lets user cancel navigation', async () => {
  await open()
  await userEvent.type(screen.getByLabelText('Текст сообщения'), 'keep')
  const event = new Event('beforeunload', { cancelable: true })
  window.dispatchEvent(event)
  expect(event.defaultPrevented).toBe(true)
  const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false)
  const anchor = document.createElement('a')
  anchor.href = '/other-page'
  document.body.appendChild(anchor)
  const click = new MouseEvent('click', { bubbles: true, cancelable: true })
  anchor.dispatchEvent(click)
  expect(confirm).toHaveBeenCalled()
  expect(click.defaultPrevented).toBe(true)
  anchor.remove()
  confirm.mockRestore()
})
test('unmatched route and unavailable binding can be explicitly excluded', async () => {
  mount({ owner, nonce: 'n', sourceId: 5, recipientIds: [99] })
  await screen.findByLabelText(/Same \(ID 1\)/)
  await userEvent.click(screen.getByRole('button', { name: 'Исключить все неподобранные чаты' }))
  act(() => updateCompose(owner, { bindingIds: [other] }))
  await userEvent.click(screen.getByRole('button', { name: 'Исключить привязку' }))
  expect(screen.queryByText(/Выбранная привязка сейчас не найдена/)).not.toBeInTheDocument()
})
test('long text and duplicate snapshots block preview until corrected', async () => {
  await open()
  await userEvent.click(screen.getByLabelText(/Same \(ID 1\)/))
  fireEvent.change(screen.getByLabelText('Текст сообщения'), { target: { value: 'x'.repeat(20001) } })
  expect(screen.getByText(/Текст превышает 20 000/)).toBeInTheDocument()
  await userEvent.upload(screen.getByLabelText('Выбрать файлы с устройства'), [
    new File(['a'], 'a'),
    new File(['b'], 'b'),
  ])
  expect(await screen.findByText(/Два выбранных снимка имеют одинаковый ID/)).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Показать предпросмотр' })).toBeDisabled()
})
test('search filters malformed documents, keeps unavailable documents disabled and resets selected documents when query changes', async () => {
  api.searchOffers.mockResolvedValue({
    results: [
      {
        term_id: 7,
        company: 'Company',
        inn: null,
        date: '2026-01-01',
        documents: [
          { id: 11, name: 'Valid', intact: true },
          { id: 12, name: 'Unavailable', intact: false },
          { id: 'bad', name: 'Invalid', intact: true },
        ],
        company_documents: [],
      },
    ],
  })
  await open()
  await userEvent.click(screen.getByRole('button', { name: 'Найти документ предложения' }))
  fireEvent.change(screen.getByLabelText('Дата предложения'), { target: { value: '2026-01-01' } })
  fireEvent.change(screen.getByLabelText('Поиск предложения'), { target: { value: 'company' } })
  await userEvent.click(screen.getByRole('button', { name: 'Найти' }))
  await userEvent.click(await screen.findByLabelText(/Valid/))
  expect(screen.getByLabelText(/Unavailable/)).toBeDisabled()
  expect(screen.queryByLabelText(/Invalid/)).not.toBeInTheDocument()
  await userEvent.click(screen.getByLabelText(/Valid/))
  expect(screen.getByRole('button', { name: 'Подготовить выбранные документы' })).toBeDisabled()
  await userEvent.click(screen.getByLabelText(/Valid/))
  fireEvent.change(screen.getByLabelText('Поиск предложения'), { target: { value: 'different' } })
  expect(screen.queryByLabelText(/Valid/)).not.toBeInTheDocument()
})
test('pagination rejects repeated cursors, filters unconfirmed recipients, and exposes empty list', async () => {
  api.getTelegramCandidates
    .mockResolvedValueOnce({ items: [], nextCursor: 'same' })
    .mockResolvedValueOnce({ items: [], nextCursor: 'same' })
    .mockResolvedValueOnce({
      items: [
        { ...candidate, lifecycle: 'historical' },
        { ...candidate, recipient: false },
        { ...candidate, provenance: { identity: 'unknown' } },
        { ...candidate, internalChatId: null },
      ],
      nextCursor: null,
    })
  mount()
  await userEvent.click(screen.getByRole('button', { name: 'Подготовить сообщение Telegram' }))
  await userEvent.click(await screen.findByRole('button', { name: 'Обновить получателей' }))
  expect(await screen.findByText(/Нет доступных получателей/)).toBeInTheDocument()
})
test('preview shows excluded recipient and separate file parts with the server reasons', async () => {
  api.createPreview.mockResolvedValue({
    ...preview,
    coverage: 'unknown',
    recipients: [],
    excluded: [{ bindingId: uuid, reasonCode: 'not_recipient' }],
  })
  await open()
  await userEvent.click(screen.getByLabelText(/Same \(ID 1\)/))
  await userEvent.type(screen.getByLabelText('Текст сообщения'), 'hello')
  await userEvent.click(screen.getByRole('button', { name: 'Показать предпросмотр' }))
  const panel = await screen.findByRole('region', { name: 'Предпросмотр сервера' })
  expect(panel).toHaveTextContent('Нет допустимых получателей')
  expect(panel).toHaveTextContent('Не назначен получателем')
  expect(panel).toHaveTextContent('Неизвестен')
  api.createPreview.mockResolvedValue({
    ...preview,
    deliveryMode: 'caption',
    captionFileId: other,
    recipients: [
      {
        ...preview.recipients[0],
        telegramTitle: null,
        parts: [
          { partId: uuid, order: 1, kind: 'file_caption', text: 'hello', file },
          { partId: other, order: 2, kind: 'file', text: null, file },
        ],
      },
    ],
    excluded: [],
  })
  await userEvent.upload(screen.getByLabelText('Выбрать файлы с устройства'), new File(['a'], 'file.txt'))
  await screen.findByText(/file.txt — Готов/)
  await userEvent.click(screen.getByRole('button', { name: 'Показать предпросмотр' }))
  expect(await screen.findByRole('region', { name: 'Предпросмотр сервера' })).toHaveTextContent('Файл с подписью')
  expect(screen.getByRole('region', { name: 'Предпросмотр сервера' })).toHaveTextContent(file.sha256)
})
test('enforces server size limits before preparing and blocks restored oversized files', async () => {
  api.getTelegramStatus.mockResolvedValue({
    uploadLimits: { maxFiles: 2, maxFileBytes: 1, maxTotalBytes: 1 },
    collector: { archiveAccess: 'available' },
  })
  await open()
  await userEvent.upload(screen.getByLabelText('Выбрать файлы с устройства'), new File(['ab'], 'too-big'))
  expect(await screen.findByText(/Файлы не добавлены/)).toBeInTheDocument()
  expect(api.uploadMessageFile).not.toHaveBeenCalled()
  act(() =>
    updateCompose(owner, {
      attachments: [
        { intent: { kind: 'upload', key: uuid }, status: 'ready', file: { ...file, sizeBytes: 2 }, browserFile: null },
      ],
    }),
  )
  expect(screen.getByText(/Общий размер выбранных файлов превышает/)).toBeInTheDocument()
})
test('explicit recovery offers same-key registered retry and presents verification failure', async () => {
  const intent = {
    kind: 'registered' as const,
    key: uuid,
    document_id: 1,
    term_id: 2,
    offer_date: '2026-01-01',
    document_scope: 'offer' as const,
  }
  activateCompose(owner)
  updateCompose(owner, { attachments: [{ intent, status: 'unknown', file: null, browserFile: null }] })
  await open()
  await screen.findByText(/Результат подготовки неизвестен/)
  await userEvent.click(screen.getByRole('button', { name: 'Повторить исходное копирование' }))
  await screen.findByText(/file.txt — Готов/)
  expect(api.copyMessageFile.mock.calls[0][1]).toBe(uuid)
  api.getMessageFile.mockRejectedValue({ kind: 'validation', status: 422, code: 'invalid' })
  await userEvent.click(screen.getByRole('button', { name: 'Сверить файлы' }))
  expect(await screen.findByText(/Не удалось безопасно проверить/)).toBeInTheDocument()
})
test('explicitly removes excluded recipients and requires a new preview', async () => {
  api.createPreview.mockResolvedValue({
    ...preview,
    recipients: [],
    excluded: [{ bindingId: uuid, reasonCode: 'not_recipient' }],
  })
  await open()
  await userEvent.click(screen.getByLabelText(/Same \(ID 1\)/))
  await userEvent.type(screen.getByLabelText('Текст сообщения'), 'hello')
  await userEvent.click(screen.getByRole('button', { name: 'Показать предпросмотр' }))
  await screen.findByRole('region', { name: 'Предпросмотр сервера' })
  expect(screen.getByRole('button', { name: 'Подтвердить отправку' })).toBeDisabled()
  await userEvent.click(
    screen.getByRole('button', { name: 'Исключить непригодных получателей и создать новый предпросмотр' }),
  )
  expect(screen.getByLabelText(/Same \(ID 1\)/)).not.toBeChecked()
  expect(screen.queryByRole('region', { name: 'Предпросмотр сервера' })).not.toBeInTheDocument()
})
test('accepted send invalidates only its displayed preview and preserves draft text', async () => {
  const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true)
  api.sendMessage.mockResolvedValue({ operationId: uuid, status: 'pending' })
  await open()
  await userEvent.click(screen.getByLabelText(/Same \(ID 1\)/))
  await userEvent.type(screen.getByLabelText('Текст сообщения'), 'hello')
  await userEvent.click(screen.getByRole('button', { name: 'Показать предпросмотр' }))
  await screen.findByRole('region', { name: 'Предпросмотр сервера' })
  await userEvent.click(screen.getByRole('button', { name: 'Подтвердить отправку' }))
  await screen.findByText(/Операция принята сервером/)
  expect(screen.queryByRole('region', { name: 'Предпросмотр сервера' })).not.toBeInTheDocument()
  expect(screen.getByLabelText('Текст сообщения')).toHaveValue('hello')
  confirm.mockRestore()
})
test('a pending send locks composition until its accepted result is settled', async () => {
  const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true)
  let finish: (value: { operationId: string; status: 'pending' }) => void = () => {}
  api.sendMessage.mockReturnValue(
    new Promise((resolve) => {
      finish = resolve
    }),
  )
  await open()
  await userEvent.click(screen.getByLabelText(/Same \(ID 1\)/))
  await userEvent.type(screen.getByLabelText('Текст сообщения'), 'hello')
  await userEvent.click(screen.getByRole('button', { name: 'Показать предпросмотр' }))
  await screen.findByRole('region', { name: 'Предпросмотр сервера' })
  await userEvent.click(screen.getByRole('button', { name: 'Подтвердить отправку' }))
  expect(screen.getByLabelText('Текст сообщения')).toBeDisabled()
  expect(screen.getByLabelText('Выбрать файлы с устройства')).toBeDisabled()
  fireEvent.change(screen.getByLabelText('Текст сообщения'), { target: { value: 'next draft' } })
  expect(screen.getByLabelText('Текст сообщения')).toHaveValue('hello')
  await act(async () => finish({ operationId: uuid, status: 'pending' }))
  expect(screen.getByLabelText('Текст сообщения')).toBeEnabled()
  expect(screen.getByLabelText('Текст сообщения')).toHaveValue('hello')
  expect(await screen.findByText(/Операция принята сервером/)).toBeInTheDocument()
  confirm.mockRestore()
})
test('excluded recipient with missing directory entry is displayed as unknown without guessing an address', async () => {
  api.createPreview.mockResolvedValue({
    ...preview,
    recipients: [],
    excluded: [{ bindingId: other, reasonCode: 'not_bound' }],
  })
  await open()
  act(() => updateCompose(owner, { bindingIds: [other] }))
  await userEvent.type(screen.getByLabelText('Текст сообщения'), 'hello')
  await userEvent.click(screen.getByRole('button', { name: 'Показать предпросмотр' }))
  expect(await screen.findByRole('region', { name: 'Предпросмотр сервера' })).toHaveTextContent(
    `Неизвестно (${other}) — Неизвестно (Неизвестно)`,
  )
})
test('404 recovery keeps the originating draft locked and does not allow adding files', async () => {
  const { saveSendIntent } = await import('../model/telegramSendIntent')
  const draft = activateCompose(owner)
  updateCompose(owner, { text: 'retain', bindingIds: [uuid] })
  saveSendIntent({
    owner,
    draft_id: draft.draftId,
    key: other,
    preview_id: uuid,
    expected_revision: 'rev',
    created_at: '2026-01-01T00:00:00Z',
  })
  let fail: (reason: unknown) => void = () => {}
  api.getOperationByKey.mockReturnValue(
    new Promise((_, reject) => {
      fail = reject
    }),
  )
  await open()
  expect(screen.getByLabelText('Текст сообщения')).toBeDisabled()
  expect(screen.getByLabelText('Выбрать файлы с устройства')).toBeDisabled()
  expect(screen.getByLabelText(/Same \(ID 1\)/)).toBeDisabled()
  await act(async () => fail({ kind: 'not_found', status: 404, code: 'operation_not_found' }))
  expect(await screen.findByRole('button', { name: 'Явно повторить исходный запрос' })).toBeEnabled()
  expect(screen.getByLabelText('Текст сообщения')).toBeDisabled()
  expect(screen.getByLabelText('Текст сообщения')).toHaveValue('retain')
  expect(api.uploadMessageFile).not.toHaveBeenCalled()
})
test('a pending send for another draft does not lock or clear the current draft', async () => {
  const { saveSendIntent } = await import('../model/telegramSendIntent')
  const draft = activateCompose(owner)
  updateCompose(owner, { text: 'current' })
  saveSendIntent({
    owner,
    draft_id: uuid,
    key: other,
    preview_id: uuid,
    expected_revision: 'rev',
    created_at: '2026-01-01T00:00:00Z',
  })
  api.getOperationByKey.mockRejectedValue({ kind: 'server', status: 503, code: 'storage_unavailable' })
  await open()
  expect(draft.draftId).not.toBe(uuid)
  await screen.findByRole('alert')
  expect(screen.getByLabelText('Текст сообщения')).toBeEnabled()
  await userEvent.type(screen.getByLabelText('Текст сообщения'), ' edit')
  expect(screen.getByLabelText('Текст сообщения')).toHaveValue('current edit')
})
test('storage failure during accepted-send cleanup keeps the draft locked', async () => {
  api.sendMessage.mockResolvedValue({ operationId: uuid, status: 'pending' })
  const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true)
  await open()
  await userEvent.click(screen.getByLabelText(/Same \(ID 1\)/))
  await userEvent.type(screen.getByLabelText('Текст сообщения'), 'hello')
  await userEvent.upload(screen.getByLabelText('Выбрать файлы с устройства'), new File(['a'], 'file.txt'))
  await screen.findByText(/file.txt — Готов/)
  await userEvent.click(screen.getByRole('button', { name: 'Показать предпросмотр' }))
  await screen.findByRole('region', { name: 'Предпросмотр сервера' })
  const original = Storage.prototype.removeItem
  const remove = vi.spyOn(Storage.prototype, 'removeItem').mockImplementation(function (this: Storage, key) {
    if (key.startsWith('telegram-compose-v1:')) throw Error('denied')
    return original.call(this, key)
  })
  await userEvent.click(screen.getByRole('button', { name: 'Подтвердить отправку' }))
  await screen.findByText(/Хранилище намерений недоступно/)
  expect(screen.getByLabelText('Текст сообщения')).toBeDisabled()
  expect(screen.getByLabelText('Выбрать файлы с устройства')).toBeDisabled()
  expect(screen.getByText(/file.txt — Готов/)).toBeInTheDocument()
  remove.mockRestore()
  confirm.mockRestore()
})
test('a delayed by-key lookup holds the draft lock until the operation is found and cleaned up', async () => {
  const { saveSendIntent } = await import('../model/telegramSendIntent')
  const draft = activateCompose(owner)
  updateCompose(owner, { text: 'keep', bindingIds: [uuid] })
  saveSendIntent({
    owner,
    draft_id: draft.draftId,
    key: other,
    preview_id: uuid,
    expected_revision: 'rev',
    created_at: '2026-01-01T00:00:00Z',
  })
  let finish: (result: { operationId: string }) => void = () => {}
  api.getOperationByKey.mockReturnValue(
    new Promise((resolve) => {
      finish = resolve
    }),
  )
  mount({ owner, nonce: 'new-route', sourceId: 5, recipientIds: [99] })
  await screen.findByLabelText(/Same \(ID 1\)/)
  expect(screen.getByLabelText('Текст сообщения')).toBeDisabled()
  expect(screen.queryByText(/ID 99:/)).not.toBeInTheDocument()
  await act(async () => finish({ operationId: uuid }))
  await screen.findByText(/Операция принята сервером/)
  expect(screen.getByLabelText('Текст сообщения')).toBeEnabled()
  expect(screen.getByLabelText('Текст сообщения')).toHaveValue('keep')
})
test('a definite first refusal releases the draft for editing', async () => {
  api.sendMessage.mockRejectedValue({ kind: 'forbidden', status: 403, code: 'forbidden' })
  const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true)
  await open()
  await userEvent.click(screen.getByLabelText(/Same \(ID 1\)/))
  await userEvent.type(screen.getByLabelText('Текст сообщения'), 'hello')
  await userEvent.click(screen.getByRole('button', { name: 'Показать предпросмотр' }))
  await screen.findByRole('region', { name: 'Предпросмотр сервера' })
  await userEvent.click(screen.getByRole('button', { name: 'Подтвердить отправку' }))
  await screen.findByRole('alert')
  expect(screen.getByLabelText('Текст сообщения')).toBeEnabled()
  await userEvent.type(screen.getByLabelText('Текст сообщения'), ' updated')
  expect(screen.getByLabelText('Текст сообщения')).toHaveValue('hello updated')
  confirm.mockRestore()
})
test('a delayed document search cannot change a draft after its send intention is saved', async () => {
  const { saveSendIntent } = await import('../model/telegramSendIntent')
  let finish: (result: { results: unknown[] }) => void = () => {}
  api.searchOffers.mockReturnValue(
    new Promise((resolve) => {
      finish = resolve
    }),
  )
  await open()
  await userEvent.click(screen.getByRole('button', { name: 'Найти документ предложения' }))
  await userEvent.click(screen.getByRole('button', { name: 'Найти' }))
  const draft = activateCompose(owner)
  act(() =>
    saveSendIntent({
      owner,
      draft_id: draft.draftId,
      key: other,
      preview_id: uuid,
      expected_revision: 'rev',
      created_at: '2026-01-01T00:00:00Z',
    }),
  )
  await act(async () =>
    finish({ results: [{ term_id: 1, company: 'Late result', date: draft.searchDate, documents: [] }] }),
  )
  expect(screen.queryByText(/Late result/)).not.toBeInTheDocument()
  expect(screen.getByLabelText('Текст сообщения')).toBeDisabled()
})
test('explains the pending draft lock in English', async () => {
  const { I18nContext } = await import('@/core/i18n/i18nContext')
  const { saveSendIntent } = await import('../model/telegramSendIntent')
  const draft = activateCompose(owner)
  saveSendIntent({
    owner,
    draft_id: draft.draftId,
    key: other,
    preview_id: uuid,
    expected_revision: 'rev',
    created_at: '2026-01-01T00:00:00Z',
  })
  api.getOperationByKey.mockRejectedValue({ kind: 'not_found', status: 404 })
  render(
    <I18nContext.Provider value={{ locale: 'en', setLocale: vi.fn(), t: (key) => key }}>
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <TelegramComposer owner={owner} seed={null} />
      </QueryClientProvider>
    </I18nContext.Provider>,
  )
  await userEvent.click(screen.getByRole('button', { name: 'Prepare Telegram message' }))
  expect(await screen.findByText(/This draft is locked/)).toBeInTheDocument()
})
