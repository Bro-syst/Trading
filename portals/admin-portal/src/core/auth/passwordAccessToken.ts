export type PasswordAccessTokenKind = 'setup' | 'reset'

type PasswordAccessLocation = Pick<Location, 'hash' | 'pathname' | 'search'>
type PasswordAccessHistory = Pick<History, 'replaceState' | 'state'>

export type PasswordAccessTokenConsumption = {
  token: string
  safeUrl: string | null
}

const FRAGMENT_KEYS: Record<PasswordAccessTokenKind, string> = {
  setup: 'setup_token',
  reset: 'reset_token',
}

/** Prepares a memory-only capability and the URL that must replace its source. */
export function preparePasswordAccessToken(
  kind: PasswordAccessTokenKind,
  location: PasswordAccessLocation,
): PasswordAccessTokenConsumption {
  const fragment = location.hash.startsWith('#') ? location.hash.slice(1) : location.hash
  const token = new URLSearchParams(fragment).get(FRAGMENT_KEYS[kind])?.trim() ?? ''
  const query = new URLSearchParams(location.search)
  let rejectedQuerySecret = false
  for (const key of ['token', 'setup_token', 'reset_token']) {
    rejectedQuerySecret = query.has(key) || rejectedQuerySecret
    query.delete(key)
  }

  const safeSearch = rejectedQuerySecret ? query.toString() : location.search.replace(/^\?/, '')

  return {
    token,
    safeUrl: location.hash || rejectedQuerySecret
      ? `${location.pathname}${safeSearch ? `?${safeSearch}` : ''}`
      : null,
  }
}

export function scrubPasswordAccessLocation(
  consumption: PasswordAccessTokenConsumption,
  history: PasswordAccessHistory = window.history,
): void {
  if (consumption.safeUrl !== null) {
    history.replaceState(history.state, '', consumption.safeUrl)
  }
}
