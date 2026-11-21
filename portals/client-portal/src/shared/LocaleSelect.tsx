import { useI18n } from '@/core/i18n/useI18n'
import type { ClientLocale } from '@/core/preferences'

export function LocaleSelect() {
  const { locale, setLocale, t } = useI18n()
  return (
    <label className="theme-control">
      <span className="sr-only">{t('language')}</span>
      <select
        value={locale}
        aria-label={t('language')}
        onChange={(event) => setLocale(event.target.value as ClientLocale)}
      >
        <option value="en">{t('locale_en')}</option>
        <option value="ru">{t('locale_ru')}</option>
      </select>
    </label>
  )
}
