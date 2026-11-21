// Every sessionStorage key of the Trading module is built here. The strings are part of the contract
// (an unfinished operation is restored after a reload by its key), so they must never change.
// `owner` is an opaque string. Most components use `storageOwner(account, user)`; TradingPage passes
// `createStorageKeys(...).draft` to the history, the review and the source preview on purpose, so that a repeated send
// from the history keeps its own snapshot apart from the first record in the queue (ТЗ-ЛОКАЛЬНЫЙ-ВЕБ §14.1).
type Part = string | number

export function storageOwner(accountId: string, userId: string) {
  return `${encodeURIComponent(accountId)}:${encodeURIComponent(userId)}`
}

export function createStorageKeys(accountId: string, userId: string) {
  const suffix = storageOwner(accountId, userId)
  return {
    pending: `trading-create-pending-v2:${suffix}`,
    draft: `trading-create-draft-v2:${suffix}`,
    result: `trading-create-result-v2:${suffix}`,
    attachments: `trading-create-attachments-v1:${suffix}`,
    attachmentResultPrefix: `trading-create-attachment-result-v1:${suffix}:`,
  }
}

export const cardDraftOwnerPrefix = (owner: string) => `trading-card-draft-v1:${owner}:`
export const cardDraftPrefix = (owner: string, date: string) => `${cardDraftOwnerPrefix(owner)}${date}:`
export const cardDraftKey = (owner: string, date: string, termId: Part) => `${cardDraftPrefix(owner, date)}${termId}`

export const publicTextOwnerPrefix = (owner: string) => `trading-public-text-v1:${owner}:`
export const publicTextPrefix = (owner: string, date: string) => `${publicTextOwnerPrefix(owner)}${date}:`
export const publicTextKey = (owner: string, date: string, termId: Part) => `${publicTextPrefix(owner, date)}${termId}`

export const uploadOwnerPrefix = (owner: string) => `trading-upload-v1:${owner}:`
export const uploadPrefix = (owner: string, date: string) => `${uploadOwnerPrefix(owner)}${date}:`
export const uploadKey = (owner: string, date: string, termId: Part) => `${uploadPrefix(owner, date)}${termId}`
export const uploadShareKey = (upload: string) => `${upload}:share`

export const lifecycleStorageKey = (owner: string) => `trading-lifecycle-v1:${owner}`

export const chatManagementKey = (owner: string) => `trading-chat-management-v1:${owner}`

export const prepareKey = (owner: string) => `trading-prepare-v1:${owner}`
export const prepareRefreshKey = (prepare: string) => `${prepare}:needs-refresh`
export const prepareUnresolvedKey = (prepare: string) => `${prepare}:unresolved`
export const prepareTextKey = (prepare: string) => `${prepare}:text`

export const commonTextKey = (owner: string) => `trading-common-text-v1:${owner}`
// Used for both the per-preparation text and the common text.
export const textContextKey = (text: string) => `${text}:context`
export const textOtherKey = (text: string) => `${text}:other`

export const confirmKey = (owner: string, blockId: Part) => `trading-confirm-v1:${owner}:${blockId}`
export const confirmDraftKey = (confirm: string) => `${confirm}:draft`

export const correctionKey = (owner: string) => `trading-correction-v1:${owner}`
export const correctionDraftKey = (correction: string, sendId: Part) => `${correction}:draft:${sendId}`

export const repeatBlockKey = (owner: string) => `trading-repeat-block-v1:${owner}`
