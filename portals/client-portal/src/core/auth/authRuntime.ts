let csrfCookieName = ''
const unauthorizedSubscribers = new Set<() => void>()

export function setCsrfCookieName(name: string) {
  csrfCookieName = name
}

export function getCsrfCookieName() {
  return csrfCookieName
}

export function clearAuthRuntime() {
  csrfCookieName = ''
}

export function subscribeUnauthorized(subscriber: () => void) {
  unauthorizedSubscribers.add(subscriber)
  return () => {
    unauthorizedSubscribers.delete(subscriber)
  }
}

export function emitUnauthorized() {
  unauthorizedSubscribers.forEach((subscriber) => subscriber())
}

// An explicit sign-out (the logout button, "end all sessions") is announced to code that owns browser-side data of
// the user, so that core does not need to import feature modules. An expired session, a failed login, a failed
// bootstrap and a change of user are not sign-outs and never reach these subscribers.
export type SignedOutIdentity = { accountId: string; userId: string }
const signedOutSubscribers = new Set<(who: SignedOutIdentity) => void>()

export function subscribeSignedOut(subscriber: (who: SignedOutIdentity) => void) {
  signedOutSubscribers.add(subscriber)
  return () => {
    signedOutSubscribers.delete(subscriber)
  }
}

export function notifySignedOut(who: SignedOutIdentity) {
  signedOutSubscribers.forEach((subscriber) => {
    try {
      subscriber(who)
    } catch {
      // A failing cleanup must not keep the user signed in or stop the other subscribers.
    }
  })
}
