import { connectionsKey, readConnectionsState, writeConnectionsState } from './telegramConnectionsState'
import { clearDraftsOnSignOut } from './signOutCleanup'
const owner = 'account:user'
const draft = {
  chatId: 1,
  candidateId: '',
  source: false,
  recipient: true,
  sourceTouched: false,
  reason: 'reason',
  name: '',
  intent: null,
}
beforeEach(() => sessionStorage.clear())
test('persists and restores a nonsecret draft and detects damaged data', () => {
  expect(readConnectionsState(owner)).toBeNull()
  writeConnectionsState(owner, draft)
  expect(readConnectionsState(owner)).toEqual(draft)
  sessionStorage.setItem(connectionsKey(owner), '{broken')
  expect(readConnectionsState(owner)).toBe('damaged')
  sessionStorage.setItem(connectionsKey(owner), JSON.stringify({ ...draft, extra: true }))
  expect(readConnectionsState(owner)).toBe('damaged')
})
test('signout clears unsent draft but keeps an unresolved command and other owners', () => {
  writeConnectionsState(owner, draft)
  writeConnectionsState('account:other', draft)
  clearDraftsOnSignOut('account', 'user')
  expect(readConnectionsState(owner)).toBeNull()
  expect(readConnectionsState('account:other')).toEqual(draft)
  writeConnectionsState(owner, { ...draft, intent: { kind: 'create', name: 'Example' } })
  clearDraftsOnSignOut('account', 'user')
  expect(readConnectionsState(owner)).toMatchObject({ intent: { kind: 'create' } })
  sessionStorage.setItem(connectionsKey(owner), '{broken')
  clearDraftsOnSignOut('account', 'user')
  expect(readConnectionsState(owner)).toBe('damaged')
})
