import { useSyncExternalStore } from 'react'

// Change notifications for the sessionStorage state of the Trading module. They replace the former window events:
// a component that writes a key announces it here, and the components that show the key (also other instances of
// the same component, or the page that holds them) render again. Everything stays inside one tab; a second tab is
// still decided by the server (409), as before.
//
// An announcement must come after the change it reports (storage written, in-flight set updated): the hooks compare
// what they read at that moment with what they showed before.
type Listener = (key: string) => void
const listeners = new Set<Listener>()
// How often a key was announced; the value is what `usePersistedChanges` hands to React.
const announced = new Map<string, number>()

export function subscribePersisted(listener: Listener) {
  listeners.add(listener)
  return () => {
    listeners.delete(listener)
  }
}

export function announcePersisted(key: string) {
  announced.set(key, (announced.get(key) ?? 0) + 1)
  // Like window.dispatchEvent: a failing listener is reported but never stops the caller or the other listeners,
  // so a `finally` that announces before releasing its lock cannot leave the lock held.
  for (const listener of [...listeners]) {
    try {
      listener(key)
    } catch (error) {
      setTimeout(() => {
        throw error
      })
    }
  }
}

export function setPersisted(key: string, value: string) {
  sessionStorage.setItem(key, value)
  announcePersisted(key)
}

export function removePersisted(key: string) {
  sessionStorage.removeItem(key)
  announcePersisted(key)
}

const subscribeAny = (onChange: () => void) => subscribePersisted(() => onChange())

// Renders again when what `read` returns (a string, number, boolean or null) differs after any announcement.
export function usePersistedSnapshot<T extends string | number | boolean | null>(read: () => T): T {
  return useSyncExternalStore(subscribeAny, read)
}

// The raw string stored under the key (parsing stays with the component); null for no key or no value.
export function usePersistedValue(key: string | null): string | null {
  return usePersistedSnapshot(() => (key ? sessionStorage.getItem(key) : null))
}

// Renders again on every announcement of the key, also when the stored value is the same: for components whose view
// depends on a module-level "in flight" set that changes together with the announcement.
export function usePersistedChanges(key: string): number {
  return usePersistedSnapshot(() => announced.get(key) ?? 0)
}
