import { routeOwnerPrefix, readRouteDraft } from './telegramRouteState'
import { connectionsKey, readConnectionsState } from './telegramConnectionsState'
import {
  cardDraftOwnerPrefix,
  commonTextKey,
  confirmKey,
  correctionKey,
  createStorageKeys,
  prepareKey,
  prepareTextKey,
  publicTextOwnerPrefix,
  storageOwner,
  textContextKey,
  textOtherKey,
} from './storageKeys'

// Explicit sign-out: removes what the signed-out user typed and has not sent. It does not remove a record of a request
// that was sent or whose outcome is unknown (creation, uploads, withdrawal/restore, chats, block preparation,
// confirmation, correction, repeat), nor the keys of other users. Those records protect against writing the same thing
// a second time after the next sign-in. Keys that hold an unsent draft and a sent request in turn (the card draft and
// the public text, `blocked`) are removed only while they are an unblocked draft.
//
// Registered in `app/` (not in the lazily loaded Trading page): the module may never have been loaded in this tab.

// Does the stored value of a card draft / public text say that nothing was sent from it (and that it is readable)?
function isUnsentDraft(value: string | null) {
  try {
    const parsed: unknown = JSON.parse(value ?? 'null')
    return typeof parsed === 'object' && parsed !== null && (parsed as { blocked?: unknown }).blocked === false
  } catch {
    return false
  }
}

export function clearDraftsOnSignOut(accountId: string, userId: string) {
  try {
    const owner = storageOwner(accountId, userId)
    const connections = readConnectionsState(owner)
    if (connections && connections !== 'damaged' && connections.intent === null)
      sessionStorage.removeItem(connectionsKey(owner))
    // TradingPage gives `trading-create-draft-v2:OWNER` as the owner of the history (its correction and repeat
    // confirmation); the queue and the cards use OWNER. Both forms can hold keys.
    const owners = [owner, createStorageKeys(accountId, userId).draft]
    const exact = new Set([createStorageKeys(accountId, userId).draft])
    const textKeys = (text: string) => [text, textContextKey(text), textOtherKey(text)]
    for (const name of owners) {
      textKeys(prepareTextKey(prepareKey(name))).forEach((key) => exact.add(key))
      textKeys(commonTextKey(name)).forEach((key) => exact.add(key))
    }
    const checked = [
      ...owners.map((name) => cardDraftOwnerPrefix(name)),
      ...owners.map((name) => publicTextOwnerPrefix(name)),
    ]
    const confirmPrefixes = owners.map((name) => confirmKey(name, ''))
    const correctionDraftPrefixes = owners.map((name) => `${correctionKey(name)}:draft:`)
    const names: string[] = []
    for (let index = 0; index < sessionStorage.length; index += 1) {
      const name = sessionStorage.key(index)
      if (name !== null) names.push(name)
    }
    for (const name of names) {
      const routePrefix = routeOwnerPrefix(owner)
      const routeSuffix = name.startsWith(routePrefix) ? name.slice(routePrefix.length) : ''
      const routeId = /^\d+$/.test(routeSuffix) ? Number(routeSuffix) : 0
      const routeDraft = routeId > 0 && Number.isSafeInteger(routeId) ? readRouteDraft(owner, routeId) : null
      const remove =
        (!!routeDraft && routeDraft !== 'damaged' && routeDraft.pending === null) ||
        exact.has(name) ||
        (checked.some((prefix) => name.startsWith(prefix)) && isUnsentDraft(sessionStorage.getItem(name))) ||
        confirmPrefixes.some((prefix) => name.startsWith(prefix) && /^[^:]*:draft$/.test(name.slice(prefix.length))) ||
        correctionDraftPrefixes.some((prefix) => name.startsWith(prefix))
      if (remove) sessionStorage.removeItem(name)
    }
  } catch {
    // sessionStorage unavailable: there is nothing this tab could have kept.
  }
}
