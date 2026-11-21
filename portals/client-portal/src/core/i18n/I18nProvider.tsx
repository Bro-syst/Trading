import { useEffect, useMemo, useState, type ReactNode } from 'react'
import { preferences, type ClientLocale } from '@/core/preferences'
import { I18nContext, messages, type I18nValue } from './i18nContext'

export function I18nProvider({ children }: { children: ReactNode }) {
  const [locale, setLocaleState] = useState<ClientLocale>(preferences.getLocale())
  useEffect(() => {
    document.documentElement.lang = locale
  }, [locale])
  const value = useMemo<I18nValue>(
    () => ({
      locale,
      setLocale(next) {
        setLocaleState(next)
        preferences.setLocale(next)
      },
      t(key, values = {}) {
        return Object.entries(values).reduce(
          (message, [name, value]) => message.split(`{${name}}`).join(String(value)),
          messages[locale][key],
        )
      },
    }),
    [locale],
  )
  return <I18nContext.Provider value={value}>{children}</I18nContext.Provider>
}
