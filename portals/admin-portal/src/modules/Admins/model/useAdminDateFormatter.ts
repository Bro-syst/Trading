import { useCallback } from 'react'
import { useI18n } from '@/core/i18n/useI18n'
import { localeOptions } from '@/core/i18n/locales'
import { useAppSettings } from '@/core/settings/useAppSettings'

const intlLocaleByCode = Object.fromEntries(localeOptions.map((option) => [option.value, option.intlCode])) as Record<
  (typeof localeOptions)[number]['value'],
  string
>

export function useAdminDateFormatter() {
  const { locale, t } = useI18n()
  const { preferences } = useAppSettings()

  return useCallback(
    (value: string | null) => {
      if (!value) return t('admins.last_login_never')

      try {
        return new Intl.DateTimeFormat(intlLocaleByCode[locale] ?? 'en-US', {
          dateStyle: 'medium',
          timeStyle: 'short',
          timeZone: preferences.timezone,
        }).format(new Date(value))
      } catch {
        return value
      }
    },
    [locale, preferences.timezone, t],
  )
}
