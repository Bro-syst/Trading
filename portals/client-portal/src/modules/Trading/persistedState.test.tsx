import { act, renderHook } from '@testing-library/react'
import {
  announcePersisted,
  removePersisted,
  setPersisted,
  subscribePersisted,
  usePersistedChanges,
  usePersistedSnapshot,
  usePersistedValue,
} from './persistedState'

beforeEach(() => sessionStorage.clear())

test('setPersisted and removePersisted write the storage and tell the subscribers which key changed', () => {
  const seen: Array<[string, string | null]> = []
  const stop = subscribePersisted((key) => seen.push([key, sessionStorage.getItem(key)]))
  setPersisted('k', 'v')
  removePersisted('k')
  stop()
  setPersisted('k', 'after-stop')
  expect(seen).toEqual([
    ['k', 'v'],
    ['k', null],
  ])
  expect(sessionStorage.getItem('k')).toBe('after-stop')
})

test('a subscriber that unsubscribes while being called does not stop the others', () => {
  const calls: string[] = []
  const stopFirst = subscribePersisted(() => {
    calls.push('first')
    stopFirst()
  })
  const stopSecond = subscribePersisted(() => calls.push('second'))
  announcePersisted('k')
  announcePersisted('k')
  stopSecond()
  expect(calls).toEqual(['first', 'second', 'second'])
})

test('usePersistedValue follows the key, reads a value stored before the render and ignores other keys', () => {
  sessionStorage.setItem('a', 'stored')
  const { result, rerender } = renderHook(({ name }) => usePersistedValue(name), { initialProps: { name: 'a' } })
  expect(result.current).toBe('stored')
  act(() => setPersisted('a', 'next'))
  expect(result.current).toBe('next')
  act(() => removePersisted('a'))
  expect(result.current).toBeNull()
  const renders = vi.fn()
  const counted = renderHook(() => {
    renders()
    return usePersistedValue('a')
  })
  renders.mockClear()
  act(() => setPersisted('other', 'x'))
  expect(renders).not.toHaveBeenCalled()
  counted.unmount()
  rerender({ name: 'other' })
  expect(result.current).toBe('x')
})

test('usePersistedValue without a key is null and does not read the storage', () => {
  sessionStorage.setItem('', 'never read')
  const { result } = renderHook(() => usePersistedValue(null))
  expect(result.current).toBeNull()
  const empty = renderHook(() => usePersistedValue(''))
  expect(empty.result.current).toBeNull()
})

test('usePersistedChanges counts every announcement of its key, also without a change of the value', () => {
  const { result } = renderHook(() => usePersistedChanges('flight'))
  const first = result.current
  act(() => announcePersisted('flight'))
  expect(result.current).toBe(first + 1)
  act(() => announcePersisted('flight'))
  expect(result.current).toBe(first + 2)
  act(() => announcePersisted('unrelated'))
  expect(result.current).toBe(first + 2)
})

test('usePersistedSnapshot renders again only when the derived value differs', () => {
  let inFlight = false
  const renders = vi.fn()
  const { result } = renderHook(() => {
    renders()
    return usePersistedSnapshot(() => inFlight)
  })
  expect(result.current).toBe(false)
  renders.mockClear()
  act(() => announcePersisted('any'))
  expect(renders).not.toHaveBeenCalled()
  inFlight = true
  act(() => announcePersisted('any'))
  expect(result.current).toBe(true)
})

test('unmounted hooks no longer listen', () => {
  const view = renderHook(() => usePersistedValue('a'))
  view.unmount()
  expect(() => setPersisted('a', 'x')).not.toThrow()
})

test('a failing listener neither stops the announcer nor the other listeners', () => {
  vi.useFakeTimers()
  const seen: string[] = []
  const stopFailing = subscribePersisted(() => {
    throw new Error('listener failed')
  })
  const stopSeen = subscribePersisted((key) => seen.push(key))
  expect(() => announcePersisted('k-fail')).not.toThrow()
  expect(seen).toEqual(['k-fail'])
  expect(() => vi.runAllTimers()).toThrow('listener failed')
  stopFailing()
  stopSeen()
  vi.useRealTimers()
})
