import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { TelegramSendConfirmation } from './TelegramSendConfirmation'
import { readSendIntents, saveSendIntent } from '../model/telegramSendIntent'
import type { Preview } from '../api/telegramComposeApi'
const api = vi.hoisted(() => ({ sendMessage: vi.fn(), getOperationByKey: vi.fn() }))
vi.mock('../api/telegramDeliveryApi', () => api)
const id = '12345678-1234-4234-8234-123456789abc'
const draftId = '22345678-1234-4234-8234-123456789abc'
const owner = 'a:u'
const preview: Preview = {
  previewId: id,
  revision: 'rev',
  botRevision: 'bot',
  deliveryMode: 'separate',
  captionFileId: null,
  coverage: 'partial',
  recipients: [
    {
      bindingId: id,
      internalChatId: 1,
      internalName: 'A',
      telegramTitle: 'Chat',
      telegramChatId: '-1',
      botId: '42',
      bindingRevision: 'br',
      parts: [{ partId: id, order: 1, kind: 'text', text: 'secret text', file: null }],
    },
  ],
  excluded: [],
}
const guard = {
  state: 'restricted',
  restrictions: [
    { reason: 'history_incomplete', scope: 'instance' },
    { reason: 'owner_unconfirmed', scope: 'affected' },
  ],
  checkedAt: '2026-01-01T00:00:00Z',
}
const props = { owner, draftId, preview, guard, guardCurrent: true, onOpen: vi.fn(), onAccepted: vi.fn() }
beforeEach(() => {
  sessionStorage.clear()
  vi.resetAllMocks()
  vi.spyOn(window, 'confirm').mockReturnValue(true)
  api.sendMessage.mockResolvedValue({ operationId: id, status: 'pending' })
  api.getOperationByKey.mockRejectedValue({ kind: 'not_found', status: 404, code: 'operation_not_found' })
})
afterEach(() => vi.restoreAllMocks())
test('confirmation persists only the exact identifiers before send and displays quarantine', async () => {
  api.sendMessage.mockImplementation(async () => {
    const data = sessionStorage.getItem('telegram-send-v1:a:u')!
    expect(data).not.toContain('secret text')
    expect(JSON.parse(data)[0]).toMatchObject({ owner, draft_id: draftId, preview_id: id, expected_revision: 'rev' })
    return { operationId: id, status: 'pending' }
  })
  render(<TelegramSendConfirmation {...props} />)
  expect(screen.getByText(/История неполна/)).toHaveTextContent('Весь экземпляр')
  expect(screen.getByText(/Владелец не подтверждён/)).toHaveTextContent('Затронутая область')
  await userEvent.click(screen.getByRole('button', { name: 'Подтвердить отправку' }))
  expect(await screen.findByText(/Операция принята сервером/)).toBeInTheDocument()
  expect(readSendIntents(owner)).toEqual([])
  expect(props.onAccepted).toHaveBeenCalledWith(id, draftId)
})
test('network failure, reload and 404 preserve key and require explicit identical retry', async () => {
  api.sendMessage
    .mockRejectedValueOnce({ kind: 'network' })
    .mockResolvedValueOnce({ operationId: id, status: 'pending' })
  const view = render(<TelegramSendConfirmation {...props} />)
  await userEvent.click(screen.getByRole('button', { name: 'Подтвердить отправку' }))
  await screen.findByText(/Результат запроса неизвестен/)
  const key = readSendIntents(owner)[0].key
  view.unmount()
  render(<TelegramSendConfirmation {...props} />)
  await waitFor(() => expect(api.getOperationByKey).toHaveBeenCalledWith(key))
  const retry = await screen.findByRole('button', { name: 'Явно повторить исходный запрос' })
  await waitFor(() => expect(retry).toBeEnabled())
  expect(api.sendMessage).toHaveBeenCalledTimes(1)
  await userEvent.click(retry)
  await waitFor(() => expect(api.sendMessage).toHaveBeenCalledTimes(2))
  expect(api.sendMessage.mock.calls[1]).toEqual(api.sendMessage.mock.calls[0])
})
test('retry 401 does not erase the original unknown intent', async () => {
  saveSendIntent({
    owner,
    draft_id: draftId,
    key: id,
    preview_id: id,
    expected_revision: 'rev',
    created_at: '2026-01-01T00:00:00Z',
  })
  api.sendMessage.mockRejectedValue({ kind: 'unauthorized', status: 401 })
  render(<TelegramSendConfirmation {...props} />)
  const retry = await screen.findByRole('button', { name: 'Явно повторить исходный запрос' })
  await waitFor(() => expect(retry).toBeEnabled())
  await userEvent.click(retry)
  await waitFor(() => expect(api.sendMessage).toHaveBeenCalledTimes(1))
  expect(readSendIntents(owner)[0].key).toBe(id)
})
test.each([401, 403, 409, 422])('first definite refusal %s releases intent but preserves preview', async (status) => {
  api.sendMessage.mockRejectedValue({ kind: 'validation', status })
  render(<TelegramSendConfirmation {...props} />)
  await userEvent.click(screen.getByRole('button', { name: 'Подтвердить отправку' }))
  await screen.findByRole('alert')
  expect(readSendIntents(owner)).toHaveLength(0)
  expect(props.onAccepted).not.toHaveBeenCalled()
})
test('blocks storage failure, stale diagnostics, exclusions and empty preview', async () => {
  const set = vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
    throw Error('unavailable')
  })
  const view = render(<TelegramSendConfirmation {...props} />)
  await userEvent.click(screen.getByRole('button', { name: 'Подтвердить отправку' }))
  expect(screen.getByRole('alert')).toHaveTextContent('Хранилище намерений')
  expect(api.sendMessage).not.toHaveBeenCalled()
  set.mockRestore()
  view.unmount()
  const second = render(<TelegramSendConfirmation {...props} guardCurrent={false} />)
  expect(screen.getByRole('button', { name: 'Подтвердить отправку' })).toBeDisabled()
  second.rerender(
    <TelegramSendConfirmation
      {...props}
      preview={{ ...preview, excluded: [{ bindingId: id, reasonCode: 'not_recipient' }] }}
    />,
  )
  expect(screen.getByRole('button', { name: 'Подтвердить отправку' })).toBeDisabled()
  second.rerender(<TelegramSendConfirmation {...props} preview={{ ...preview, recipients: [] }} />)
  expect(screen.getByRole('button', { name: 'Подтвердить отправку' })).toBeDisabled()
})
test('a found operation clears only its own intent and opens history', async () => {
  saveSendIntent({
    owner,
    draft_id: draftId,
    key: id,
    preview_id: id,
    expected_revision: 'rev',
    created_at: '2026-01-01T00:00:00Z',
  })
  api.getOperationByKey.mockResolvedValue({ operationId: id })
  render(<TelegramSendConfirmation {...props} />)
  await screen.findByText(/Операция принята сервером/)
  expect(readSendIntents(owner)).toEqual([])
  await userEvent.click(screen.getByRole('button', { name: 'Открыть операцию' }))
  expect(props.onOpen).toHaveBeenCalledWith(id)
  expect(api.sendMessage).not.toHaveBeenCalled()
})
test('unavailable lookup blocks retry until a successful 404 check', async () => {
  saveSendIntent({
    owner,
    draft_id: draftId,
    key: id,
    preview_id: id,
    expected_revision: 'rev',
    created_at: '2026-01-01T00:00:00Z',
  })
  api.getOperationByKey
    .mockRejectedValueOnce({ kind: 'server', status: 503, code: 'storage_unavailable' })
    .mockRejectedValueOnce({ kind: 'not_found', status: 404 })
  render(<TelegramSendConfirmation {...props} />)
  await screen.findByRole('alert')
  expect(screen.getByRole('button', { name: 'Явно повторить исходный запрос' })).toBeDisabled()
  await userEvent.click(screen.getByRole('button', { name: 'Сверить по ключу' }))
  await waitFor(() => expect(screen.getByRole('button', { name: 'Явно повторить исходный запрос' })).toBeEnabled())
  expect(api.sendMessage).not.toHaveBeenCalled()
})
test('cancelled confirmation never posts or saves', async () => {
  vi.mocked(window.confirm).mockReturnValue(false)
  render(<TelegramSendConfirmation {...props} />)
  await userEvent.click(screen.getByRole('button', { name: 'Подтвердить отправку' }))
  expect(api.sendMessage).not.toHaveBeenCalled()
  expect(readSendIntents(owner)).toEqual([])
})
test('malformed stored state is blocked and stale quarantine is unknown', async () => {
  sessionStorage.setItem('telegram-send-v1:a:u', '{')
  render(<TelegramSendConfirmation {...props} guardCurrent={false} />)
  expect(await screen.findByRole('alert')).toHaveTextContent('Хранилище намерений')
  expect(screen.getByText(/Карантин доставки:/)).toHaveTextContent('Неизвестно')
  expect(screen.getByRole('button', { name: 'Подтвердить отправку' })).toBeDisabled()
})
test('stale snapshot invalidates preview while keeping the composition', async () => {
  api.sendMessage.mockRejectedValue({ kind: 'conflict', status: 409, code: 'snapshot_stale' })
  render(<TelegramSendConfirmation {...props} />)
  await userEvent.click(screen.getByRole('button', { name: 'Подтвердить отправку' }))
  await screen.findByRole('alert')
  expect(props.onAccepted).toHaveBeenCalledWith(id, draftId)
  expect(readSendIntents(owner)).toEqual([])
})
test('clear and unknown quarantine are shown safely', () => {
  const view = render(
    <TelegramSendConfirmation
      {...props}
      guard={{ state: 'clear', checkedAt: '2026-01-01T00:00:00Z', restrictions: [] }}
    />,
  )
  expect(screen.getByText(/Карантин доставки:/)).toHaveTextContent('Ограничений не обнаружено')
  view.rerender(
    <TelegramSendConfirmation
      {...props}
      guard={{ state: 'unknown', checkedAt: null, restrictions: [{ reason: 'new_code', scope: 'new_scope' }] }}
    />,
  )
  expect(screen.getByText(/Карантин доставки:/)).toHaveTextContent('Неизвестно')
  expect(screen.getByText(/Неизвестно — Неизвестно/)).toBeInTheDocument()
})
test('english labels include the restriction scope', async () => {
  const { I18nContext } = await import('@/core/i18n/i18nContext')
  render(
    <I18nContext.Provider value={{ locale: 'en', setLocale: vi.fn(), t: (key) => key }}>
      <TelegramSendConfirmation {...props} />
    </I18nContext.Provider>,
  )
  expect(screen.getByText(/History incomplete/)).toHaveTextContent('Entire instance')
  expect(screen.getByRole('button', { name: 'Confirm sending' })).toBeEnabled()
})
test('failure to remove an intent after a definitive refusal blocks another send', async () => {
  api.sendMessage.mockRejectedValue({ kind: 'forbidden', status: 403 })
  vi.spyOn(Storage.prototype, 'removeItem').mockImplementation(() => {
    throw Error('denied')
  })
  render(<TelegramSendConfirmation {...props} />)
  await userEvent.click(screen.getByRole('button', { name: 'Подтвердить отправку' }))
  await waitFor(() => expect(screen.getByText(/Хранилище намерений/)).toBeInTheDocument())
  expect(screen.getByRole('button', { name: 'Подтвердить отправку' })).toBeDisabled()
  expect(readSendIntents(owner)).toHaveLength(1)
})
test('keyboard focus and Enter activate the explicit confirmation', async () => {
  render(<TelegramSendConfirmation {...props} />)
  const send = screen.getByRole('button', { name: 'Подтвердить отправку' })
  send.focus()
  expect(send).toHaveFocus()
  await userEvent.keyboard('{Enter}')
  expect(window.confirm).toHaveBeenCalledTimes(1)
  expect(api.sendMessage).toHaveBeenCalledTimes(1)
})
test('202 clears only file intentions of the confirmed draft before the send key', async () => {
  const { persistIntents } = await import('../model/telegramComposeState')
  persistIntents(owner, draftId, [{ kind: 'upload', key: id }])
  const remove = vi.spyOn(Storage.prototype, 'removeItem')
  render(<TelegramSendConfirmation {...props} />)
  await userEvent.click(screen.getByRole('button', { name: 'Подтвердить отправку' }))
  await screen.findByText(/Операция принята сервером/)
  expect(sessionStorage.getItem('telegram-compose-v1:a:u')).toBeNull()
  expect(readSendIntents(owner)).toEqual([])
  expect(remove.mock.calls.map(([key]) => key)).toEqual(['telegram-compose-v1:a:u', 'telegram-send-v1:a:u'])
})
test('recovery after reload clears the original file intentions before its send key', async () => {
  const { persistIntents } = await import('../model/telegramComposeState')
  persistIntents(owner, draftId, [{ kind: 'upload', key: id }])
  saveSendIntent({
    owner,
    draft_id: draftId,
    key: id,
    preview_id: id,
    expected_revision: 'rev',
    created_at: '2026-01-01T00:00:00Z',
  })
  api.getOperationByKey.mockResolvedValue({ operationId: id })
  render(<TelegramSendConfirmation {...props} />)
  await screen.findByText(/Операция принята сервером/)
  expect(sessionStorage.getItem('telegram-compose-v1:a:u')).toBeNull()
  expect(readSendIntents(owner)).toEqual([])
})
test('found old send does not clear a different current draft', async () => {
  const { persistIntents, activateCompose, currentCompose, clearCompose } = await import(
    '../model/telegramComposeState'
  )
  clearCompose(owner)
  const current = activateCompose(owner)
  persistIntents(owner, current.draftId, [{ kind: 'upload', key: id }])
  const saved = sessionStorage.getItem('telegram-compose-v1:a:u')
  saveSendIntent({
    owner,
    draft_id: draftId,
    key: id,
    preview_id: id,
    expected_revision: 'rev',
    created_at: '2026-01-01T00:00:00Z',
  })
  api.getOperationByKey.mockResolvedValue({ operationId: id })
  render(<TelegramSendConfirmation {...props} draftId={current.draftId} />)
  await screen.findByText(/Операция принята сервером/)
  expect(sessionStorage.getItem('telegram-compose-v1:a:u')).toBe(saved)
  expect(currentCompose()?.draftId).toBe(current.draftId)
  clearCompose(owner)
})
test('storage failure retains the send key until a later successful lookup can finish cleanup', async () => {
  const { persistIntents } = await import('../model/telegramComposeState')
  persistIntents(owner, draftId, [{ kind: 'upload', key: id }])
  api.getOperationByKey.mockResolvedValue({ operationId: id })
  const original = Storage.prototype.removeItem
  const remove = vi.spyOn(Storage.prototype, 'removeItem').mockImplementation(function (this: Storage, key) {
    if (key.startsWith('telegram-compose-v1:')) throw Error('denied')
    return original.call(this, key)
  })
  render(<TelegramSendConfirmation {...props} />)
  await userEvent.click(screen.getByRole('button', { name: 'Подтвердить отправку' }))
  expect(await screen.findByText(/Хранилище намерений/)).toBeInTheDocument()
  expect(readSendIntents(owner)).toHaveLength(1)
  expect(sessionStorage.getItem('telegram-compose-v1:a:u')).not.toBeNull()
  remove.mockRestore()
  await userEvent.click(screen.getByRole('button', { name: 'Сверить по ключу' }))
  await screen.findByText(/Операция принята сервером/)
  expect(readSendIntents(owner)).toEqual([])
  expect(sessionStorage.getItem('telegram-compose-v1:a:u')).toBeNull()
})
test('404 lookup and stale snapshot do not clear file intentions', async () => {
  const { persistIntents } = await import('../model/telegramComposeState')
  persistIntents(owner, draftId, [{ kind: 'upload', key: id }])
  const saved = sessionStorage.getItem('telegram-compose-v1:a:u')
  api.sendMessage.mockRejectedValue({ kind: 'conflict', status: 409, code: 'snapshot_stale' })
  const view = render(<TelegramSendConfirmation {...props} />)
  await userEvent.click(screen.getByRole('button', { name: 'Подтвердить отправку' }))
  await screen.findByRole('alert')
  expect(sessionStorage.getItem('telegram-compose-v1:a:u')).toBe(saved)
  view.unmount()
  saveSendIntent({
    owner,
    draft_id: draftId,
    key: id,
    preview_id: id,
    expected_revision: 'rev',
    created_at: '2026-01-01T00:00:00Z',
  })
  render(<TelegramSendConfirmation {...props} />)
  await waitFor(() => expect(screen.getByRole('button', { name: 'Явно повторить исходный запрос' })).toBeEnabled())
  expect(sessionStorage.getItem('telegram-compose-v1:a:u')).toBe(saved)
})
test('failure to remove the send key after file cleanup remains recoverable by lookup', async () => {
  const { persistIntents } = await import('../model/telegramComposeState')
  persistIntents(owner, draftId, [{ kind: 'upload', key: id }])
  api.getOperationByKey.mockResolvedValue({ operationId: id })
  const original = Storage.prototype.removeItem
  const remove = vi.spyOn(Storage.prototype, 'removeItem').mockImplementation(function (this: Storage, key) {
    if (key.startsWith('telegram-send-v1:')) throw Error('denied')
    return original.call(this, key)
  })
  render(<TelegramSendConfirmation {...props} />)
  await userEvent.click(screen.getByRole('button', { name: 'Подтвердить отправку' }))
  expect(await screen.findByText(/Хранилище намерений/)).toBeInTheDocument()
  expect(sessionStorage.getItem('telegram-compose-v1:a:u')).toBeNull()
  expect(readSendIntents(owner)).toHaveLength(1)
  remove.mockRestore()
  await userEvent.click(screen.getByRole('button', { name: 'Сверить по ключу' }))
  await screen.findByText(/Операция принята сервером/)
  expect(readSendIntents(owner)).toEqual([])
})
test('explains the shared address barrier and old unknown attempts before sending', () => {
  render(<TelegramSendConfirmation {...props} />)
  expect(screen.getByText(/Общий адресный барьер/)).toHaveTextContent('старых unknown и поздних конфликтов')
  expect(api.sendMessage).not.toHaveBeenCalled()
})
