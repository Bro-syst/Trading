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
