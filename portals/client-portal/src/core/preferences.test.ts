import { CLIENT_STORAGE_PREFIX, preferences } from './preferences'

describe('isolated safe client preferences', () => {
  test('persists only client-prefixed locale, theme and last login email', () => {
    preferences.setLocale('ru')
    preferences.setTheme('dark')
    preferences.setLastLoginEmail(' client@example.test ')
    expect(preferences.getLocale()).toBe('ru')
    expect(preferences.getTheme()).toBe('dark')
    expect(preferences.getLastLoginEmail()).toBe('client@example.test')
    expect(Object.keys(localStorage)).toEqual(
      expect.arrayContaining([
        `${CLIENT_STORAGE_PREFIX}locale`,
        `${CLIENT_STORAGE_PREFIX}theme`,
        `${CLIENT_STORAGE_PREFIX}last_login_email`,
      ]),
    )
    expect(Object.keys(localStorage).every((key) => key.startsWith(CLIENT_STORAGE_PREFIX))).toBe(true)
  })

  test('fails safely when storage is unavailable or values are invalid', () => {
    localStorage.setItem(`${CLIENT_STORAGE_PREFIX}locale`, 'invalid')
    localStorage.setItem(`${CLIENT_STORAGE_PREFIX}theme`, 'invalid')
    expect(preferences.getLocale()).toBe('en')
    expect(preferences.getTheme()).toBe('light')
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('unavailable')
    })
    expect(preferences.getLastLoginEmail()).toBe('')
  })
})
