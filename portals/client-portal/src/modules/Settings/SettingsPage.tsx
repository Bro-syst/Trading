import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { clientApi } from '@/core/api/clientApi'
import { projectApiError, safeErrorMessage } from '@/core/api/errors'
import { useAuth } from '@/core/auth/useAuth'
import { preferences, type ClientLocale, type ClientTheme } from '@/core/preferences'
import { applyTheme, resolveTheme } from '@/core/theme'
import { useI18n } from '@/core/i18n/useI18n'
import { ClientTotpPanel } from '@/modules/ClientSecurity'
import { ConfirmDialog } from '@/shared/ConfirmDialog'
import { FlagGb, FlagRu } from './Flags'
import '@/shared/workspace.css'
import './settings.css'

// «2029-01-01T01:00:00Z» -> a short local date and time; an unreadable value is shown as it came.
function formatMoment(value: string, locale: string) {
  const date = new Date(value)
  return Number.isNaN(date.getTime())
    ? value
    : date.toLocaleString(locale, {
        day: '2-digit',
        month: '2-digit',
        year: 'numeric',
        hour: '2-digit',
        minute: '2-digit',
      })
}

export function SettingsPage() {
  const { user, logoutAll } = useAuth()
  const { locale, setLocale, t } = useI18n()
  const [theme, setTheme] = useState<ClientTheme>(resolveTheme())
  const [sessionsError, setSessionsError] = useState('')
  const [pending, setPending] = useState(false)
  const [notice, setNotice] = useState('')
  const [revokeId, setRevokeId] = useState<string | null>(null)
  const [logoutAllConfirm, setLogoutAllConfirm] = useState(false)
  const sessionsQuery = useQuery({
    queryKey: ['client-auth', 'sessions'],
    queryFn: async ({ signal }) => {
      try {
        return await clientApi.sessions(signal)
      } catch (cause) {
        throw projectApiError(cause)
      }
    },
  })
  const sessions = sessionsQuery.data ?? null
  const queryError = sessionsQuery.error ? safeErrorMessage(sessionsQuery.error, 'general', t) : ''
  const visibleError = sessionsError || queryError

  const loadSessions = async () => {
    setSessionsError('')
    await sessionsQuery.refetch()
  }

  const changeTheme = () => {
    const next = theme === 'dark' ? 'light' : 'dark'
    setTheme(next)
    preferences.setThemeChoice(next)
    applyTheme(next)
  }
  const revoke = async () => {
    if (!revokeId) return
    setPending(true)
    setSessionsError('')
    try {
      await clientApi.revokeSession(revokeId)
      setNotice(t('sessions_revoked'))
      setRevokeId(null)
      await loadSessions()
    } catch (cause) {
      setSessionsError(safeErrorMessage(cause, 'general', t))
    } finally {
      setPending(false)
    }
  }

  const endAll = async () => {
    setPending(true)
    setSessionsError('')
    try {
      await logoutAll()
    } catch (cause) {
      setSessionsError(safeErrorMessage(cause, 'general', t))
    } finally {
      setPending(false)
      setLogoutAllConfirm(false)
    }
  }

  return (
    <div className="workspace-page settings-page">
      <header className="page-heading">
        <div>
          <h1>{t('settings')}</h1>
          <p className="subheading">{t('settings_intro')}</p>
        </div>
      </header>
      <section className="card" aria-labelledby="profile-title">
        <h2 id="profile-title" className="sr-only">
          {t('general')}
        </h2>
        <div className="settings-profile">
          <span className="settings-avatar" aria-hidden="true">
            {(user?.email ?? '?').slice(0, 1)}
          </span>
          <div className="settings-profile-text">
            <span className="muted">{t('profile_email')}</span>
            <strong>{user?.email ?? t('common_unavailable')}</strong>
            <span className="settings-role">
              <span className="sr-only">{t('profile_role')}: </span>
              {user ? t('profile_employee') : t('common_unavailable')}
            </span>
          </div>
        </div>
        <div className="settings-row">
          <span className="settings-row-label">{t('appearance')}</span>
          <button
            type="button"
            role="switch"
            className="daynight"
            aria-checked={theme === 'dark'}
            aria-label={t('dark_theme')}
            title={t(theme === 'dark' ? 'theme_dark' : 'theme_light')}
            onClick={changeTheme}
          >
            <svg className="daynight-icon daynight-sun" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
              <circle cx="12" cy="12" r="4.5" />
              <path
                d="M12 1.5v3M12 19.5v3M1.5 12h3M19.5 12h3M4.6 4.6l2.1 2.1M17.3 17.3l2.1 2.1M4.6 19.4l2.1-2.1M17.3 6.7l2.1-2.1"
                stroke="currentColor"
                strokeWidth="2"
                strokeLinecap="round"
              />
            </svg>
            <svg className="daynight-icon daynight-moon" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
              <path d="M20.5 14.5A8.5 8.5 0 0 1 9.5 3.5a8.5 8.5 0 1 0 11 11z" />
            </svg>
            <span className="daynight-thumb" aria-hidden="true">
              {theme === 'dark' ? (
                <svg viewBox="0 0 24 24" fill="#5b63c7">
                  <path d="M20.5 14.5A8.5 8.5 0 0 1 9.5 3.5a8.5 8.5 0 1 0 11 11z" />
                </svg>
              ) : (
                <svg viewBox="0 0 24 24" fill="#e39a00">
                  <circle cx="12" cy="12" r="5" />
                </svg>
              )}
            </span>
          </button>
        </div>
        <div className="settings-row">
          <span className="settings-row-label" id="language-label">
            {t('language')}
          </span>
          <fieldset className="segmented" aria-labelledby="language-label">
            <legend>{t('language')}</legend>
            {(
              [
                ['ru', FlagRu, 'locale_ru'],
                ['en', FlagGb, 'locale_en'],
              ] as const
            ).map(([code, Flag, label]) => (
              <label key={code}>
                <input
                  type="radio"
                  name="locale"
                  value={code}
                  checked={locale === code}
                  onChange={() => setLocale(code as ClientLocale)}
                />
                <Flag />
                {t(label)}
              </label>
            ))}
          </fieldset>
        </div>
      </section>
      <section className="card" aria-labelledby="sessions-title">
        <h2 id="sessions-title">{t('sessions_title')}</h2>
        {sessionsQuery.isPending && <p>{t('sessions_loading')}</p>}
        {visibleError && <p role="alert">{visibleError}</p>}
        {visibleError && (
          <button
            type="button"
            onClick={() => {
              void loadSessions()
            }}
          >
            {t('sessions_retry')}
          </button>
        )}
        {sessions?.length === 0 && <p>{t('sessions_empty')}</p>}
        {sessions && sessions.length > 0 && (
          <ul className="session-list">
            {sessions.map((session) => (
              <li key={session.id} className={session.current ? 'session-item session-item-current' : 'session-item'}>
                <div className="session-main">
                  <strong className="session-id">{session.id}</strong>
                  <div className="session-meta">
                    <span>
                      {t('sessions_last_active')}{' '}
                      <time dateTime={session.lastSeenAt}>{formatMoment(session.lastSeenAt, locale)}</time>
                    </span>
                    <span>
                      {t('sessions_idle_expiry')}{' '}
                      <time dateTime={session.idleExpiresAt}>{formatMoment(session.idleExpiresAt, locale)}</time>
                    </span>
                    <span>
                      {t('sessions_absolute_expiry')}{' '}
                      <time dateTime={session.expiresAt}>{formatMoment(session.expiresAt, locale)}</time>
                    </span>
                  </div>
                </div>
                {session.current ? (
                  <button type="button" disabled aria-label={t('sessions_current')}>
                    {t('sessions_current')}
                  </button>
                ) : (
                  <button
                    type="button"
                    aria-label={t('sessions_revoke_named', { id: session.id })}
                    onClick={() => setRevokeId(session.id)}
                  >
                    {t('sessions_revoke')}
                  </button>
                )}
              </li>
            ))}
          </ul>
        )}
        {notice && <p role="status">{notice}</p>}
        <button type="button" className="danger" onClick={() => setLogoutAllConfirm(true)}>
          {t('sessions_logout_all')}
        </button>
      </section>
      <ClientTotpPanel />
      <ConfirmDialog
        isOpen={revokeId !== null}
        title={t('sessions_revoke')}
        description={t('sessions_revoke_confirm')}
        confirmLabel={t('sessions_confirm_revoke')}
        isSubmitting={pending}
        onConfirm={revoke}
        onCancel={() => setRevokeId(null)}
      />
      <ConfirmDialog
        isOpen={logoutAllConfirm}
        title={t('sessions_logout_all')}
        description={t('sessions_logout_all_confirm')}
        confirmLabel={t('sessions_confirm_logout_all')}
        isSubmitting={pending}
        onConfirm={endAll}
        onCancel={() => setLogoutAllConfirm(false)}
      />
    </div>
  )
}
