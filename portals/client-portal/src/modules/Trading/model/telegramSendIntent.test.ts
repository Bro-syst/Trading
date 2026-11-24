import {
  clearSendIntent,
  clearSendOwner,
  observeSendOwner,
  readSendIntents,
  saveSendIntent,
} from './telegramSendIntent'
const id = '12345678-1234-4234-8234-123456789abc'
const other = '22345678-1234-4234-8234-123456789abc'
const item = {
  owner: 'a:u',
  draft_id: id,
  key: id,
  preview_id: id,
  expected_revision: 'r',
  created_at: '2026-01-01T00:00:00Z',
}
beforeEach(() => sessionStorage.clear())
afterEach(() => vi.restoreAllMocks())
test('clears only the found draft and preserves unrelated intentions', () => {
  saveSendIntent(item)
  saveSendIntent({ ...item, draft_id: other, key: other })
  expect(() => saveSendIntent(item)).toThrow()
  clearSendIntent(item.owner, id, id)
  expect(readSendIntents(item.owner).map((x) => x.key)).toEqual([other])
  clearSendIntent(item.owner, other, other)
  expect(readSendIntents(item.owner)).toEqual([])
})
test('owner change and explicit logout remove old keys', () => {
  saveSendIntent(item)
  observeSendOwner('b:u')
  expect(readSendIntents(item.owner)).toEqual([])
  saveSendIntent(item)
  clearSendOwner(item.owner)
  expect(readSendIntents(item.owner)).toEqual([])
})
test('blocks malformed, mismatched, or duplicate persisted data', () => {
  sessionStorage.setItem('telegram-send-v1:a:u', JSON.stringify([{ ...item, owner: 'other' }]))
  expect(() => readSendIntents(item.owner)).toThrow()
  sessionStorage.setItem('telegram-send-v1:a:u', JSON.stringify([item, item]))
  expect(() => readSendIntents(item.owner)).toThrow()
  sessionStorage.setItem('telegram-send-v1:a:u', '{')
  expect(() => readSendIntents(item.owner)).toThrow()
})
test('cleanup tolerates unavailable storage', () => {
  vi.spyOn(Storage.prototype, 'removeItem').mockImplementation(() => {
    throw Error('denied')
  })
  expect(() => clearSendOwner(item.owner)).not.toThrow()
  saveSendIntent(item)
  expect(() => observeSendOwner('another')).not.toThrow()
})
