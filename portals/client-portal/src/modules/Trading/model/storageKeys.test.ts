import {
  cardDraftKey,
  cardDraftPrefix,
  chatManagementKey,
  commonTextKey,
  confirmDraftKey,
  confirmKey,
  correctionDraftKey,
  correctionKey,
  createStorageKeys,
  lifecycleStorageKey,
  prepareKey,
  prepareRefreshKey,
  prepareTextKey,
  prepareUnresolvedKey,
  publicTextKey,
  publicTextPrefix,
  repeatBlockKey,
  storageOwner,
  textContextKey,
  textOtherKey,
  uploadKey,
  uploadOwnerPrefix,
  uploadPrefix,
  uploadShareKey,
} from './storageKeys'

// The expected strings are written out literally: the key strings are a contract, do not compute them.
const owner = 'acc%2F1%20%C3%A4:u%3A2'

test('owner is URL-encoded per part and the owner string is otherwise opaque', () => {
  expect(storageOwner('acc/1 ä', 'u:2')).toBe(owner)
  expect(cardDraftKey('free:form', '2026-11-20', 1)).toBe('trading-card-draft-v1:free:form:2026-11-20:1')
})

test('create keys', () => {
  expect(createStorageKeys('acc/1 ä', 'u:2')).toEqual({
    pending: `trading-create-pending-v2:${owner}`,
    draft: `trading-create-draft-v2:${owner}`,
    result: `trading-create-result-v2:${owner}`,
    attachments: `trading-create-attachments-v1:${owner}`,
    attachmentResultPrefix: `trading-create-attachment-result-v1:${owner}:`,
  })
})

test('card keys', () => {
  expect(cardDraftPrefix(owner, '2026-11-20')).toBe(`trading-card-draft-v1:${owner}:2026-11-20:`)
  expect(cardDraftKey(owner, '2026-11-20', 7)).toBe(`trading-card-draft-v1:${owner}:2026-11-20:7`)
  expect(publicTextPrefix(owner, '2026-11-20')).toBe(`trading-public-text-v1:${owner}:2026-11-20:`)
  expect(publicTextKey(owner, '2026-11-20', 7)).toBe(`trading-public-text-v1:${owner}:2026-11-20:7`)
  expect(uploadOwnerPrefix(owner)).toBe(`trading-upload-v1:${owner}:`)
  expect(uploadPrefix(owner, '2026-11-20')).toBe(`trading-upload-v1:${owner}:2026-11-20:`)
  expect(uploadKey(owner, '2026-11-20', 7)).toBe(`trading-upload-v1:${owner}:2026-11-20:7`)
  expect(uploadShareKey(uploadKey(owner, '2026-11-20', 7))).toBe(`trading-upload-v1:${owner}:2026-11-20:7:share`)
})

test('operation keys', () => {
  expect(lifecycleStorageKey(owner)).toBe(`trading-lifecycle-v1:${owner}`)
  expect(chatManagementKey(owner)).toBe(`trading-chat-management-v1:${owner}`)
  expect(repeatBlockKey(owner)).toBe(`trading-repeat-block-v1:${owner}`)
})

test('preparation keys', () => {
  const prepare = prepareKey(owner)
  expect(prepare).toBe(`trading-prepare-v1:${owner}`)
  expect(prepareRefreshKey(prepare)).toBe(`trading-prepare-v1:${owner}:needs-refresh`)
  expect(prepareUnresolvedKey(prepare)).toBe(`trading-prepare-v1:${owner}:unresolved`)
  const text = prepareTextKey(prepare)
  expect(text).toBe(`trading-prepare-v1:${owner}:text`)
  expect(textContextKey(text)).toBe(`trading-prepare-v1:${owner}:text:context`)
  expect(textOtherKey(text)).toBe(`trading-prepare-v1:${owner}:text:other`)
  const common = commonTextKey(owner)
  expect(common).toBe(`trading-common-text-v1:${owner}`)
  expect(textContextKey(common)).toBe(`trading-common-text-v1:${owner}:context`)
  expect(textOtherKey(common)).toBe(`trading-common-text-v1:${owner}:other`)
})

test('confirmation and correction keys', () => {
  expect(confirmKey(owner, 9)).toBe(`trading-confirm-v1:${owner}:9`)
  expect(confirmKey(owner, '9')).toBe(`trading-confirm-v1:${owner}:9`)
  expect(confirmDraftKey(confirmKey(owner, 9))).toBe(`trading-confirm-v1:${owner}:9:draft`)
  const correction = correctionKey(owner)
  expect(correction).toBe(`trading-correction-v1:${owner}`)
  expect(correctionDraftKey(correction, 5)).toBe(`trading-correction-v1:${owner}:draft:5`)
})
