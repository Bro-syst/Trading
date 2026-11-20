import { Navigate, useLocation } from 'react-router-dom'
import { useAuth } from '@/core/auth/useAuth'
import type { ReactElement } from 'react'
import { useI18n } from '@/core/i18n/useI18n'

function AuthStateScreen({
  kind,
  onRetry,
}: {
  kind: 'loading' | 'blocked' | 'unavailable'
  onRetry?: () => Promise<void>
}) {
  const { t } = useI18n()

  if (kind === 'loading') {
    return (
      <main className="grid min-h-screen place-items-center bg-[var(--app-bg)] p-6">
        <p role="status" aria-live="polite" className="text-sm text-[var(--text-muted)]">
          {t('auth.bootstrap.loading')}
        </p>
      </main>
    )
  }

  const unavailable = kind === 'unavailable'
  return (
    <main className="grid min-h-screen place-items-center bg-[var(--app-bg)] p-6">
      <section className="w-full max-w-md rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-6 text-center">
        <h1 className="text-lg font-bold text-[var(--text)]">
          {t(unavailable ? 'auth.bootstrap.unavailable_title' : 'auth.bootstrap.blocked_title')}
        </h1>
        <p role="alert" className="mt-3 text-sm text-[var(--text-muted)]">
          {t(unavailable ? 'auth.bootstrap.unavailable_description' : 'auth.bootstrap.blocked_description')}
        </p>
        {unavailable ? (
          <button
            type="button"
            className="mt-5 rounded-xl bg-[var(--primary)] px-4 py-2 text-sm font-semibold text-white hover:bg-[var(--primary-hover)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)]"
            onClick={() => { void onRetry?.() }}
          >
            {t('auth.bootstrap.retry')}
          </button>
        ) : null}
      </section>
    </main>
  )
}

export function RequireAuth({ children }: { children: ReactElement }) {
  const { retryBootstrap, status } = useAuth()
  const location = useLocation()
  if (status === 'loading') {
    return <AuthStateScreen kind="loading" />
  }
  if (status === 'blocked') return <AuthStateScreen kind="blocked" />
  if (status === 'unavailable') return <AuthStateScreen kind="unavailable" onRetry={retryBootstrap} />
  if (status === 'anonymous') return <Navigate to="/login" state={{ from: location }} replace />
  return children
}
