import type { ReactNode } from 'react'
import { Navigate, useLocation } from 'react-router-dom'
import { useAuth } from '@/core/auth/useAuth'
import { useI18n } from '@/core/i18n/useI18n'

/** Renders children only for a backend-confirmed session; status never comes from browser storage. */
export function RequireAuth({ children }: { children: ReactNode }) {
  const { status, retryBootstrap } = useAuth()
  const { t } = useI18n()
  const location = useLocation()
  if (status === 'loading')
    return (
      <main>
        <p role="status">{t('auth_loading_session')}</p>
      </main>
    )
  if (status === 'unavailable')
    return (
      <main>
        <p role="alert">{t('route_unavailable')}</p>
        <button
          type="button"
          onClick={() => {
            void retryBootstrap()
          }}
        >
          {t('route_retry_session')}
        </button>
      </main>
    )
  if (status === 'blocked')
    return (
      <main>
        <p role="alert">{t('route_blocked')}</p>
      </main>
    )
  if (status === 'anonymous')
    return <Navigate to="/login" replace state={{ from: `${location.pathname}${location.search}` }} />
  return children
}
