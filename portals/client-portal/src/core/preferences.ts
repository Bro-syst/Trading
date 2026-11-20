export const CLIENT_STORAGE_PREFIX = 'otc_client_portal:'

export type ClientLocale = 'en' | 'ru'
export type ClientTheme = 'light' | 'dark'
export type ThemeChoice = 'system' | 'light' | 'dark'

function read(key: string) {
  try {
    return window.localStorage.getItem(`${CLIENT_STORAGE_PREFIX}${key}`)?.trim() ?? ''
  } catch {
    return ''
  }
}

function write(key: string, value: string) {
  try {
    window.localStorage.setItem(`${CLIENT_STORAGE_PREFIX}${key}`, value)
  } catch {
    return
  }
}

export const preferences = {
  getLocale(): ClientLocale {
    return read('locale') === 'ru' ? 'ru' : 'en'
  },
  setLocale(locale: ClientLocale) {
    write('locale', locale)
  },
  getTheme(): ClientTheme {
    return read('theme') === 'dark' ? 'dark' : 'light'
  },
  setTheme(theme: ClientTheme) {
    write('theme', theme)
  },
  getThemeChoice(): ThemeChoice {
    const stored = read('theme')
    return stored === 'dark' || stored === 'light' ? stored : 'system'
  },
  setThemeChoice(choice: ThemeChoice) {
    write('theme', choice)
  },
  getLastLoginEmail() {
    return read('last_login_email')
  },
  setLastLoginEmail(email: string) {
    write('last_login_email', email.trim())
  },
}
