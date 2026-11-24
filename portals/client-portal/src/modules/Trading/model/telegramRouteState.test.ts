import { clearDraftsOnSignOut } from './signOutCleanup'
import { readRouteDraft, routeKey, writeRouteDraft } from './telegramRouteState'
const owner = 'account:user'
beforeEach(() => sessionStorage.clear())
test('persists a draft and fails closed for damaged data', () => {
  expect(readRouteDraft(owner, 1)).toBeNull()
  writeRouteDraft(owner, 1, { recipientIds: [2], pending: null })
  expect(readRouteDraft(owner, 1)).toEqual({ recipientIds: [2], pending: null })
  sessionStorage.setItem(routeKey(owner, 1), '{bad')
  expect(readRouteDraft(owner, 1)).toBe('damaged')
})
test('signout removes only unsent drafts and retains unresolved operations and other owners', () => {
  writeRouteDraft(owner, 1, { recipientIds: [2], pending: null })
  writeRouteDraft(owner, 2, {
    recipientIds: [],
    pending: { recipientIds: [], expectedRevision: 'r', key: '12345678-1234-4234-8234-123456789abc' },
  })
  writeRouteDraft('account:other', 1, { recipientIds: [], pending: null })
  clearDraftsOnSignOut('account', 'user')
  expect(readRouteDraft(owner, 1)).toBeNull()
  expect(readRouteDraft(owner, 2)).not.toBeNull()
  expect(readRouteDraft('account:other', 1)).not.toBeNull()
})
