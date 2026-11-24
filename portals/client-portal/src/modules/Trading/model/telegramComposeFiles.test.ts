import {
  activateCompose,
  clearCompose,
  clearSentDraftFileIntents,
  currentCompose,
  observeComposeOwner,
  persistIntents,
  updateCompose,
} from './telegramComposeState'
import {
  addUploads,
  addRegistered,
  prepare,
  recoverFiles,
  verifyFiles,
  moveAttachment,
  removeAttachment,
} from './telegramComposeFiles'
const api = vi.hoisted(() => ({
  uploadMessageFile: vi.fn(),
  copyMessageFile: vi.fn(),
  getMessageFileByKey: vi.fn(),
  getMessageFile: vi.fn(),
}))
vi.mock('../api/telegramComposeApi', () => api)
const owner = 'account:user'
const fileDto = {
  fileId: '12345678-1234-4234-8234-123456789abc',
  name: 'remote.txt',
  mimeType: 'text/plain',
  sizeBytes: 1,
  sha256: 'a'.repeat(64),
  state: 'available',
}
beforeEach(() => {
  clearCompose(owner)
  sessionStorage.clear()
  vi.resetAllMocks()
  activateCompose(owner)
  api.uploadMessageFile.mockResolvedValue(fileDto)
  api.copyMessageFile.mockResolvedValue(fileDto)
  api.getMessageFileByKey.mockRejectedValue({ kind: 'not_found', status: 404 })
  api.getMessageFile.mockResolvedValue(fileDto)
})
afterEach(() => clearCompose(owner))
test('persists the entire ordered batch before first request without content or names', async () => {
  updateCompose(owner, { text: 'secret message' })
  api.uploadMessageFile.mockImplementation(async () => {
    const saved = sessionStorage.getItem('telegram-compose-v1:account:user')!
    const parsed = JSON.parse(saved)
    expect(parsed.items).toHaveLength(2)
    expect(saved).not.toContain('first.txt')
    expect(saved).not.toContain('secret message')
    return fileDto
  })
  expect(
    await addUploads(owner, [
      new File(['a'], 'first.txt', { type: 'text/plain' }),
      new File(['b'], 'second.txt', { type: 'text/plain' }),
    ]),
  ).toBe(true)
  expect(api.uploadMessageFile).toHaveBeenCalledTimes(2)
  expect(currentCompose()?.attachments.map((a) => a.status)).toEqual(['ready', 'ready'])
})
test('failure stops the batch and recovery checks every stored key', async () => {
  api.uploadMessageFile.mockRejectedValueOnce({ kind: 'network' })
  await addUploads(owner, [new File(['a'], 'a.txt'), new File(['b'], 'b.txt')])
  expect(api.uploadMessageFile).toHaveBeenCalledTimes(1)
  expect(currentCompose()?.attachments.map((a) => a.status)).toEqual(['unknown', 'unstarted'])
  await recoverFiles(owner)
  expect(api.getMessageFileByKey).toHaveBeenCalledTimes(2)
  expect(currentCompose()?.attachments.map((a) => a.status)).toEqual(['unknown', 'unknown'])
})
test('registered snapshots can be explicitly retried with the original key', async () => {
  api.copyMessageFile.mockRejectedValueOnce({ kind: 'network' }).mockResolvedValueOnce(fileDto)
  await addRegistered(owner, [{ document_id: 1, term_id: 2, offer_date: '2026-01-01', document_scope: 'company' }])
  const item = currentCompose()!.attachments[0]
  expect(item.status).toBe('unknown')
  await prepare(owner, item.intent.key)
  expect(api.copyMessageFile.mock.calls[1]).toEqual(api.copyMessageFile.mock.calls[0])
})
test('recovery 201 and integrity checks preserve each individual state', async () => {
  await addRegistered(owner, [{ document_id: 1, term_id: 2, offer_date: '2026-01-01', document_scope: 'offer' }])
  const item = currentCompose()!.attachments[0]
  updateCompose(owner, { attachments: [{ ...item, status: 'unknown', file: null }] })
  api.getMessageFileByKey.mockResolvedValue(fileDto)
  await recoverFiles(owner)
  expect(currentCompose()!.attachments[0].status).toBe('ready')
  api.getMessageFile.mockResolvedValue({ ...fileDto, state: 'corrupt' })
  await verifyFiles(owner)
  expect(currentCompose()!.attachments[0].status).toBe('corrupt')
})
test('order and explicit removal persist before changing the draft', async () => {
  await addRegistered(owner, [
    { document_id: 1, term_id: 2, offer_date: '2026-01-01', document_scope: 'offer' },
    { document_id: 2, term_id: 2, offer_date: '2026-01-01', document_scope: 'company' },
  ])
  const original = currentCompose()!.attachments.map((a) => a.intent.key)
  expect(moveAttachment(owner, 0, 1)).toBe(true)
  expect(
    JSON.parse(sessionStorage.getItem('telegram-compose-v1:account:user')!).items.map((x: { key: string }) => x.key),
  ).toEqual([...original].reverse())
  expect(removeAttachment(owner, original[0])).toBe(true)
  expect(currentCompose()!.attachments).toHaveLength(1)
})
test('unavailable storage blocks preparation and does not store text', async () => {
  const write = vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
    throw new Error('denied')
  })
  expect(await addUploads(owner, [new File(['a'], 'file.txt')])).toBe(false)
  expect(api.uploadMessageFile).not.toHaveBeenCalled()
  expect(currentCompose()?.storageDamaged).toBe(true)
  write.mockRestore()
})
test('switching employee clears memory and previous intent keys', () => {
  const draft = currentCompose()!
  persistIntents(owner, draft.draftId, [{ kind: 'upload', key: crypto.randomUUID() }])
  updateCompose(owner, { text: 'private' })
  observeComposeOwner('account:other')
  expect(currentCompose()).toBeNull()
  expect(sessionStorage.getItem('telegram-compose-v1:account:user')).toBeNull()
})
test('excluding an uncertain intent prevents a late result from altering the new draft', async () => {
  let finish: (value: typeof fileDto) => void = () => {}
  api.copyMessageFile.mockReturnValue(
    new Promise((resolve) => {
      finish = resolve
    }),
  )
  const pending = addRegistered(owner, [
    { document_id: 1, term_id: 2, offer_date: '2026-01-01', document_scope: 'offer' },
  ])
  const key = currentCompose()!.attachments[0].intent.key
  expect(removeAttachment(owner, key)).toBe(true)
  updateCompose(owner, { text: 'new input' })
  finish(fileDto)
  await pending
  expect(currentCompose()!.attachments).toEqual([])
  expect(currentCompose()!.text).toBe('new input')
})
test('persisted intents contain no text or filenames and reload as unresolved', async () => {
  const draft = currentCompose()!
  updateCompose(owner, { text: 'private text' })
  persistIntents(owner, draft.draftId, [{ kind: 'upload', key: crypto.randomUUID() }])
  const raw = sessionStorage.getItem('telegram-compose-v1:account:user')!
  expect(raw).not.toContain('private text')
  vi.resetModules()
  const fresh = await import('./telegramComposeState')
  const restored = fresh.activateCompose(owner)
  expect(restored.draftId).toBe(draft.draftId)
  expect(restored.text).toBe('')
  expect(restored.attachments[0]).toMatchObject({ status: 'unknown', browserFile: null, file: null })
  fresh.clearCompose(owner)
})
test('a successful file recheck clears a previous safe error', async () => {
  await addUploads(owner, [new File(['a'], 'file.txt')])
  api.getMessageFile.mockRejectedValueOnce({ kind: 'server', status: 503, code: 'storage_unavailable' })
  await verifyFiles(owner)
  expect(currentCompose()!.attachments[0]).toMatchObject({ status: 'storage_error', errorStatus: 503 })
  await verifyFiles(owner)
  expect(currentCompose()!.attachments[0]).toMatchObject({
    status: 'ready',
    errorStatus: undefined,
    errorCode: undefined,
  })
})
test('limits reject oversized, unsafe, excessive, or unknown-size files before requests', async () => {
  expect(await addUploads(owner, [])).toBe(false)
  expect(await addUploads(owner, [new File(['a'], '../bad')])).toBe(false)
  expect(await addUploads(owner, [new File([new Uint8Array(10 * 1024 * 1024 + 1)], 'large')])).toBe(false)
  expect(
    await addUploads(
      owner,
      Array.from({ length: 11 }, (_, n) => new File(['x'], `${n}`)),
    ),
  ).toBe(false)
  updateCompose(owner, {
    attachments: [
      { intent: { kind: 'upload', key: crypto.randomUUID() }, status: 'unknown', file: null, browserFile: null },
    ],
  })
  expect(await addUploads(owner, [new File(['x'], 'next')])).toBe(false)
  expect(
    await addRegistered(owner, [{ document_id: 1, term_id: 2, offer_date: '2026-01-01', document_scope: 'offer' }]),
  ).toBe(false)
  expect(api.uploadMessageFile).not.toHaveBeenCalled()
})
test('lost upload cannot retry; unavailable copy and recovery remain blocking', async () => {
  const key = crypto.randomUUID()
  updateCompose(owner, {
    attachments: [{ intent: { kind: 'upload', key }, status: 'unknown', file: null, browserFile: null }],
  })
  expect(await prepare(owner, key)).toBe(false)
  expect(api.uploadMessageFile).not.toHaveBeenCalled()
  api.getMessageFileByKey.mockResolvedValue({ ...fileDto, state: 'unavailable' })
  await recoverFiles(owner)
  expect(currentCompose()!.attachments[0].status).toBe('unavailable')
})
test('recheck classifies network and unexpected errors without losing selected file', async () => {
  await addUploads(owner, [new File(['a'], 'file.txt')])
  api.getMessageFile
    .mockRejectedValueOnce({ kind: 'network' })
    .mockRejectedValueOnce({ kind: 'validation', status: 422, code: 'invalid' })
  await verifyFiles(owner)
  expect(currentCompose()!.attachments[0].status).toBe('network_error')
  await verifyFiles(owner)
  expect(currentCompose()!.attachments[0]).toMatchObject({ status: 'check_error', errorStatus: 422, file: fileDto })
})
test('removing selected caption requires a new explicit choice and boundary moves do nothing', async () => {
  await addUploads(owner, [new File(['a'], 'file.txt')])
  updateCompose(owner, { mode: 'caption', captionFileId: fileDto.fileId })
  expect(moveAttachment(owner, 0, -1)).toBe(false)
  expect(removeAttachment(owner, currentCompose()!.attachments[0].intent.key)).toBe(true)
  expect(currentCompose()).toMatchObject({ captionFileId: null, captionChosen: true })
})
test('rejects operations for another employee and invalid intent persistence', async () => {
  expect(await addUploads('other', [new File(['x'], 'a')])).toBe(false)
  expect(await addRegistered(owner, [])).toBe(false)
  expect(await prepare(owner, 'absent')).toBe(false)
  expect(removeAttachment('other', 'absent')).toBe(false)
  expect(moveAttachment('other', 0, 1)).toBe(false)
  await recoverFiles('other')
  await verifyFiles('other')
  expect(() =>
    persistIntents(owner, crypto.randomUUID(), [
      { kind: 'upload', key: crypto.randomUUID() },
      { kind: 'upload', key: 'bad' },
    ]),
  ).toThrow()
})
test('malformed saved intents and owner mismatches block preparation', () => {
  clearCompose(owner)
  const key = crypto.randomUUID()
  sessionStorage.setItem(
    'telegram-compose-v1:account:user',
    JSON.stringify({
      owner,
      draft_id: crypto.randomUUID(),
      items: [
        { kind: 'upload', key },
        { kind: 'upload', key },
      ],
    }),
  )
  expect(activateCompose(owner).storageDamaged).toBe(true)
  clearCompose(owner)
  sessionStorage.setItem(
    'telegram-compose-v1:account:user',
    JSON.stringify({ owner: 'other', draft_id: crypto.randomUUID(), items: [] }),
  )
  expect(activateCompose(owner).storageDamaged).toBe(true)
})
test('successful send clears only its draft file intents and does not clear text', async () => {
  await addUploads(owner, [new File(['a'], 'file.txt')])
  const draft = currentCompose()!
  updateCompose(owner, { text: 'keep message' })
  clearSentDraftFileIntents(owner, crypto.randomUUID())
  expect(currentCompose()!.attachments).toHaveLength(1)
  expect(sessionStorage.getItem('telegram-compose-v1:account:user')).not.toBeNull()
  clearSentDraftFileIntents(owner, draft.draftId)
  expect(currentCompose()).toMatchObject({ attachments: [], text: 'keep message' })
  expect(sessionStorage.getItem('telegram-compose-v1:account:user')).toBeNull()
})
test('unavailable or corrupted file intent state cannot finalize the send', async () => {
  await addUploads(owner, [new File(['a'], 'file.txt')])
  const id = currentCompose()!.draftId
  sessionStorage.setItem('telegram-compose-v1:account:user', '{')
  expect(() => clearSentDraftFileIntents(owner, id)).toThrow()
  sessionStorage.removeItem('telegram-compose-v1:account:user')
  expect(() => clearSentDraftFileIntents(owner, id)).toThrow()
  expect(currentCompose()!.attachments).toHaveLength(1)
})
