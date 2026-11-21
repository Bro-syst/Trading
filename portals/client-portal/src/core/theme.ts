import { preferences, type ClientTheme, type ThemeChoice } from '@/core/preferences'

const DARK_QUERY = '(prefers-color-scheme: dark)'

function systemTheme(): ClientTheme {
  return typeof window.matchMedia === 'function' && window.matchMedia(DARK_QUERY).matches ? 'dark' : 'light'
}

export function resolveTheme(choice: ThemeChoice = preferences.getThemeChoice()): ClientTheme {
  return choice === 'system' ? systemTheme() : choice
}

export function applyTheme(choice: ThemeChoice = preferences.getThemeChoice()) {
  document.documentElement.dataset.theme = resolveTheme(choice)
}

/** Keeps "as in the system" in sync with the operating system theme. Returns a cleanup function. */
export function watchSystemTheme() {
  if (typeof window.matchMedia !== 'function') return () => undefined
  const query = window.matchMedia(DARK_QUERY)
  const listener = () => {
    if (preferences.getThemeChoice() === 'system') applyTheme('system')
  }
  query.addEventListener?.('change', listener)
  return () => query.removeEventListener?.('change', listener)
}
