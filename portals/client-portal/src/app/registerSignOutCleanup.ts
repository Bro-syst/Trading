import { subscribeSignedOut } from '@/core/auth/authRuntime'
// Deep import on purpose: the public entry of the module (`@/modules/Trading`) loads the whole page, and Trading is
// a lazy route. The cleanup must work in a tab that never opened it (reload on /settings, then sign out).
import { clearDraftsOnSignOut } from '@/modules/Trading/model/signOutCleanup'

/** Wires the feature modules that keep unsent input in the browser to the explicit sign-out of `core/auth`. */
export function registerSignOutCleanup() {
  return subscribeSignedOut(({ accountId, userId }) => clearDraftsOnSignOut(accountId, userId))
}
