import { clearDraftsOnSignOut } from './signOutCleanup'

// Characterised keys of the signed-out user (account 'acc/1 ä', user 'u:2'); written out literally on purpose.
const OWNER = 'acc%2F1%20%C3%A4:u%3A2'
const PAGE_OWNER = `trading-create-draft-v2:${OWNER}`
const OTHER_OWNER = 'acc%2F1%20%C3%A4:u%3A3'
const day = '2026-11-20'

// Unsent input: removed.
const drafts = [
  `trading-create-draft-v2:${OWNER}`,
  `trading-card-draft-v1:${OWNER}:${day}:1`,
  `trading-card-draft-v1:${OWNER}:${day}:2`,
  `trading-public-text-v1:${OWNER}:${day}:1`,
  `trading-prepare-v1:${OWNER}:text`,
  `trading-prepare-v1:${OWNER}:text:context`,
  `trading-prepare-v1:${OWNER}:text:other`,
  `trading-common-text-v1:${OWNER}`,
  `trading-common-text-v1:${OWNER}:context`,
  `trading-common-text-v1:${OWNER}:other`,
  `trading-confirm-v1:${OWNER}:9:draft`,
  `trading-confirm-v1:${PAGE_OWNER}:9:draft`,
  `trading-correction-v1:${PAGE_OWNER}:draft:5`,
  `trading-correction-v1:${OWNER}:draft:5`,
  // The sources panel (SourcePreview) and the history window write with the page owner.
  `trading-common-text-v1:${PAGE_OWNER}`,
  `trading-common-text-v1:${PAGE_OWNER}:context`,
  `trading-common-text-v1:${PAGE_OWNER}:other`,
  `trading-prepare-v1:${PAGE_OWNER}:text`,
]
// A request that was sent or whose outcome is unknown: kept, it protects against a second write after a new sign-in.
const snapshots = [
  `trading-create-pending-v2:${OWNER}`,
  `trading-create-result-v2:${OWNER}`,
  `trading-create-attachments-v1:${OWNER}`,
  `trading-create-attachment-result-v1:${OWNER}:10`,
  `trading-upload-v1:${OWNER}:${day}:1`,
  `trading-upload-v1:${OWNER}:${day}:1:share`,
  `trading-lifecycle-v1:${OWNER}`,
  `trading-chat-management-v1:${OWNER}`,
  `trading-prepare-v1:${OWNER}`,
  `trading-prepare-v1:${OWNER}:needs-refresh`,
  `trading-prepare-v1:${OWNER}:unresolved`,
  `trading-confirm-v1:${OWNER}:9`,
  `trading-confirm-v1:${PAGE_OWNER}:9`,
  `trading-correction-v1:${PAGE_OWNER}`,
  `trading-correction-v1:${OWNER}`,
  `trading-repeat-block-v1:${PAGE_OWNER}`,
  `trading-repeat-block-v1:${OWNER}`,
]
const draftBody = { fields: { subject: 'x' }, base: { version: 'v' }, blocked: false }

beforeEach(() => sessionStorage.clear())

function fill() {
  for (const key of [...drafts, ...snapshots]) sessionStorage.setItem(key, '{}')
  // These two families keep a draft and a sent request in the same key; only the unblocked draft goes.
  sessionStorage.setItem(`trading-card-draft-v1:${OWNER}:${day}:1`, JSON.stringify(draftBody))
  sessionStorage.setItem(`trading-card-draft-v1:${OWNER}:${day}:2`, JSON.stringify(draftBody))
  sessionStorage.setItem(
    `trading-public-text-v1:${OWNER}:${day}:1`,
    JSON.stringify({ text: 'x', version: 'v', revision: 1, blocked: false }),
  )
}

test('removes every unsent-input key of the signed-out user and nothing else of theirs', () => {
  fill()
  clearDraftsOnSignOut('acc/1 ä', 'u:2')
  expect(drafts.filter((key) => sessionStorage.getItem(key) !== null)).toEqual([])
  expect(snapshots.filter((key) => sessionStorage.getItem(key) === null)).toEqual([])
})

test('keeps a card draft or a public text that was already sent (blocked) or cannot be read', () => {
  const sent = `trading-card-draft-v1:${OWNER}:${day}:3`
  const sentText = `trading-public-text-v1:${OWNER}:${day}:3`
  const broken = `trading-card-draft-v1:${OWNER}:${day}:4`
  const notAnObject = `trading-public-text-v1:${OWNER}:${day}:4`
  sessionStorage.setItem(sent, JSON.stringify({ ...draftBody, blocked: true }))
  sessionStorage.setItem(sentText, JSON.stringify({ text: 'x', version: 'v', revision: 1, blocked: true }))
  sessionStorage.setItem(broken, '{not json')
  sessionStorage.setItem(notAnObject, 'null')
  clearDraftsOnSignOut('acc/1 ä', 'u:2')
  expect([sent, sentText, broken, notAnObject].filter((key) => sessionStorage.getItem(key) === null)).toEqual([])
})

test('keeps the keys of other users and accounts and the keys outside the Trading module', () => {
  const others = [
    `trading-create-draft-v2:${OTHER_OWNER}`,
    `trading-card-draft-v1:${OTHER_OWNER}:${day}:1`,
    `trading-public-text-v1:${OTHER_OWNER}:${day}:1`,
    `trading-prepare-v1:${OTHER_OWNER}:text`,
    `trading-common-text-v1:${OTHER_OWNER}`,
    `trading-confirm-v1:${OTHER_OWNER}:9:draft`,
    `trading-correction-v1:trading-create-draft-v2:${OTHER_OWNER}:draft:5`,
    // the same user id under another account, and a user whose id only starts like ours
    'trading-create-draft-v2:acc%2F2:u%3A2',
    `trading-card-draft-v1:${OWNER}x:${day}:1`,
    'otc_client_portal:theme',
    'something-else',
  ]
  for (const key of others) sessionStorage.setItem(key, JSON.stringify(draftBody))
  sessionStorage.setItem(`trading-card-draft-v1:${OWNER}:${day}:1`, JSON.stringify(draftBody))
  clearDraftsOnSignOut('acc/1 ä', 'u:2')
  expect(sessionStorage.getItem(`trading-card-draft-v1:${OWNER}:${day}:1`)).toBeNull()
  expect(others.filter((key) => sessionStorage.getItem(key) === null)).toEqual([])
})

test('does not touch localStorage', () => {
  localStorage.setItem('otc_client_portal:last_login_email', 'a@example.test')
  fill()
  clearDraftsOnSignOut('acc/1 ä', 'u:2')
  expect(localStorage.getItem('otc_client_portal:last_login_email')).toBe('a@example.test')
})

test('an unavailable sessionStorage does not break signing out', () => {
  const broken = vi.spyOn(Storage.prototype, 'key').mockImplementation(() => {
    throw new Error('blocked')
  })
  sessionStorage.setItem(drafts[0], '{}')
  expect(() => clearDraftsOnSignOut('acc/1 ä', 'u:2')).not.toThrow()
  broken.mockRestore()
})
