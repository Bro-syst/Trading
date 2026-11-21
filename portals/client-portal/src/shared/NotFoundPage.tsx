import { Link } from 'react-router-dom'
import { useI18n } from '@/core/i18n/useI18n'
import { PublicShell } from './PublicShell'

export function NotFoundPage() {
  const { t } = useI18n()
  return (
    <PublicShell title={t('not_found_title')}>
      <p>{t('not_found_description')}</p>
      <Link to="/login">{t('return_to_login')}</Link>
    </PublicShell>
  )
}
