import { applyTheme, resolveTheme, watchSystemTheme } from '@/core/theme'
import { preferences } from '@/core/preferences'

function mockMatchMedia(dark: boolean) {
  const listeners = new Set<() => void>()
  const query = {
    matches: dark,
    addEventListener: (_: string, listener: () => void) => listeners.add(listener),
    removeEventListener: (_: string, listener: () => void) => listeners.delete(listener),
  }
  vi.stubGlobal('matchMedia', () => query)
  return { query, listeners }
}

afterEach(() => {
  vi.unstubAllGlobals()
  delete document.documentElement.dataset.theme
})

describe('theme resolution', () => {
  it('defaults to the system theme and falls back to light without matchMedia', () => {
    expect(preferences.getThemeChoice()).toBe('system')
    expect(resolveTheme()).toBe('light')
    mockMatchMedia(true)
    expect(resolveTheme()).toBe('dark')
  })

  it('explicit choices win over the system theme', () => {
    mockMatchMedia(true)
    preferences.setThemeChoice('light')
    expect(preferences.getThemeChoice()).toBe('light')
    applyTheme()
    expect(document.documentElement.dataset.theme).toBe('light')
    applyTheme('dark')
    expect(document.documentElement.dataset.theme).toBe('dark')
  })

  it('follows system changes only while the choice is system', () => {
    const { query, listeners } = mockMatchMedia(false)
    const stop = watchSystemTheme()
    query.matches = true
    listeners.forEach((listener) => listener())
    expect(document.documentElement.dataset.theme).toBe('dark')
    preferences.setThemeChoice('light')
    document.documentElement.dataset.theme = 'light'
    query.matches = false
    listeners.forEach((listener) => listener())
    expect(document.documentElement.dataset.theme).toBe('light')
    stop()
    expect(listeners.size).toBe(0)
  })

  it('does nothing without matchMedia support', () => {
    expect(watchSystemTheme()()).toBeUndefined()
  })
})
