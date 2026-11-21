import { useState, type FormEvent } from 'react'
import { Navigate, useLocation, useNavigate } from 'react-router-dom'
import { useAuth } from '@/core/auth/useAuth'
import type { TotpChallenge } from '@/core/api/clientApi'
import { projectApiError, safeErrorMessage } from '@/core/api/errors'
import { preferences } from '@/core/preferences'
import { useI18n } from '@/core/i18n/useI18n'
import { HOME_PATH } from '@/core/router/paths'
import { PublicShell } from '@/shared/PublicShell'

const terminalChallengeCodes = new Set([
  'client_login_challenge_invalid',
  'client_login_challenge_expired',
  'client_login_challenge_consumed',
  'client_login_challenge_attempts_exceeded',
])

export function LoginPage() {
  const { status, login, verifyTotp } = useAuth()
  const { t } = useI18n()
  const navigate = useNavigate()
  const location = useLocation()
  const [email, setEmail] = useState(preferences.getLastLoginEmail())
  const [password, setPassword] = useState('')
  const [showPassword, setShowPassword] = useState(false)
  const [code, setCode] = useState('')
  const [challenge, setChallenge] = useState<TotpChallenge | null>(null)
  const [error, setError] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const destination = (location.state as { from?: string } | null)?.from || HOME_PATH

  if (status === 'authenticated') return <Navigate to={destination} replace />
  if (status === 'loading' && !submitting) {
    return (
      <PublicShell title={t('auth_sign_in')}>
        <p role="status">{t('auth_loading_session')}</p>
      </PublicShell>
    )
  }

  const submitCredentials = async (event: FormEvent) => {
    event.preventDefault()
    if (!email.includes('@') || !password) {
      setError(t('auth_invalid_credentials_input'))
      return
    }
    setError('')
    setSubmitting(true)
    try {
      const result = await login(email, password)
      setPassword('')
      setShowPassword(false)
      if (result.kind === 'totp_required') {
        setChallenge(result)
        setCode('')
      } else navigate(destination, { replace: true })
    } catch (cause) {
      setPassword('')
      setShowPassword(false)
      setError(safeErrorMessage(cause, 'login', t))
    } finally {
      setSubmitting(false)
    }
  }

  const submitTotp = async (event: FormEvent) => {
    event.preventDefault()
    if (!challenge || !/^\d{6,8}$/.test(code)) {
      setError(t('auth_invalid_code_input'))
      return
    }
    setError('')
    setSubmitting(true)
    try {
      await verifyTotp(challenge.challengeToken, code)
      setChallenge(null)
      setCode('')
      navigate(destination, { replace: true })
    } catch (cause) {
      setCode('')
      const safe = projectApiError(cause)
      setError(safeErrorMessage(safe, 'login', t))
      if (safe.code && terminalChallengeCodes.has(safe.code)) setChallenge(null)
    } finally {
      setSubmitting(false)
    }
  }

  if (challenge) {
    return (
      <PublicShell title={t('auth_verify_title')}>
        <p>{t('auth_verify_description')}</p>
        <form
          onSubmit={(event) => {
            void submitTotp(event)
          }}
        >
          <label>
            {t('auth_code')}
            <input
              autoFocus
              inputMode="numeric"
              autoComplete="one-time-code"
              value={code}
              onChange={(event) => setCode(event.target.value.trim())}
            />
          </label>
          {error && <p role="alert">{error}</p>}
          <div className="actions">
            <button type="submit" disabled={submitting}>
              {submitting ? t('auth_verifying') : t('auth_verify')}
            </button>
            <button
              type="button"
              className="secondary"
              disabled={submitting}
              onClick={() => {
                setChallenge(null)
                setCode('')
                setError('')
              }}
            >
              {t('auth_back')}
            </button>
          </div>
        </form>
      </PublicShell>
    )
  }

  return (
    <PublicShell title={t('auth_sign_in')}>
      <form
        onSubmit={(event) => {
          void submitCredentials(event)
        }}
      >
        <label>
          {t('auth_email')}
          <input
            type="email"
            autoComplete="username"
            value={email}
            onChange={(event) => setEmail(event.target.value)}
          />
        </label>
        <label htmlFor="login-password" className="field-label">
          {t('auth_password')}
        </label>
        <div className="login-password-field">
          <input
            id="login-password"
            type={showPassword ? 'text' : 'password'}
            autoComplete="current-password"
            value={password}
            onChange={(event) => setPassword(event.target.value)}
          />
          <button
            type="button"
            className="login-password-toggle"
            aria-label={t(showPassword ? 'auth_hide_password' : 'auth_show_password')}
            title={t(showPassword ? 'auth_hide_password' : 'auth_show_password')}
            aria-pressed={showPassword}
            disabled={submitting}
            onClick={() => setShowPassword((shown) => !shown)}
          >
            <svg
              viewBox="0 0 24 24"
              width="20"
              height="20"
              fill="none"
              stroke="currentColor"
              strokeWidth="1.8"
              strokeLinecap="round"
              strokeLinejoin="round"
              aria-hidden="true"
            >
              <path d="M2 12s3.5-6 10-6 10 6 10 6-3.5 6-10 6S2 12 2 12Z" />
              <circle cx="12" cy="12" r="3" />
              {!showPassword && <path d="M4 4l16 16" />}
            </svg>
          </button>
        </div>
        {error && <p role="alert">{error}</p>}
        <button type="submit" disabled={submitting}>
          {submitting ? t('auth_signing_in') : t('auth_sign_in')}
        </button>
      </form>
    </PublicShell>
  )
}
