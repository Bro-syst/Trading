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
    <div className="settings-grid">
      <header>
        <h1>{t('settings')}</h1>
        <p>{t('settings_intro')}</p>
      </header>
      <section className="card" aria-labelledby="profile-title">
        <h2 id="profile-title">{t('general')}</h2>
        <dl>
          <div>
            <dt>{t('profile_email')}</dt>
            <dd>{user?.email ?? t('common_unavailable')}</dd>
          </div>
          <div>
            <dt>{t('profile_role')}</dt>
            <dd>{user ? t('profile_employee') : t('common_unavailable')}</dd>
          </div>
        </dl>
        <div className="setting-row">
          <span>{t('appearance')}</span>
          <button
            type="button"
            role="switch"
            aria-checked={theme === 'dark'}
            aria-label={t('dark_theme')}
            onClick={changeTheme}
          >
            {t(theme === 'dark' ? 'theme_dark' : 'theme_light')}
          </button>
        </div>
        <label>
          {t('language')}
          <select value={locale} onChange={(event) => setLocale(event.target.value as ClientLocale)}>
            <option value="en">{t('locale_en')}</option>
            <option value="ru">{t('locale_ru')}</option>
          </select>
        </label>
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
              <li key={session.id}>
                <strong>{session.id}</strong>
                <span>
                  {t('sessions_last_active')} <time dateTime={session.lastSeenAt}>{session.lastSeenAt}</time>
                </span>
                <span>
                  {t('sessions_idle_expiry')} <time dateTime={session.idleExpiresAt}>{session.idleExpiresAt}</time>
                </span>
                <span>
                  {t('sessions_absolute_expiry')} <time dateTime={session.expiresAt}>{session.expiresAt}</time>
                </span>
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
