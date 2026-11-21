import { useState } from 'react'
import { useI18n } from '@/core/i18n/useI18n'
import { preferences, type ThemeChoice } from '@/core/preferences'
import { applyTheme } from '@/core/theme'

export function ThemeSelect() {
  const { t } = useI18n()
  const [choice, setChoice] = useState<ThemeChoice>(() => preferences.getThemeChoice())
  const change = (next: ThemeChoice) => {
    setChoice(next)
    preferences.setThemeChoice(next)
    applyTheme(next)
  }
  return (
    <label className="theme-control">
      <span className="sr-only">{t('theme_select')}</span>
      <select
        value={choice}
        aria-label={t('theme_select')}
        onChange={(event) => change(event.target.value as ThemeChoice)}
      >
        <option value="system">{t('theme_system')}</option>
        <option value="light">{t('theme_light')}</option>
        <option value="dark">{t('theme_dark')}</option>
      </select>
    </label>
  )
}
