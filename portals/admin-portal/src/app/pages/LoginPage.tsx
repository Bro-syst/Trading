import { FormEvent, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { Link, Navigate, useLocation, useNavigate, useSearchParams } from 'react-router-dom'
import { z } from 'zod'
import { projectApiError, type ApiError } from '@/core/api/errors/ApiError'
import {
  authService,
  readAuthErrorMessage,
  type AdminTOTPChallenge,
} from '@/core/auth/authService'
import { useAuth } from '@/core/auth/useAuth'
import { useI18n } from '@/core/i18n/useI18n'
import { PublicShell } from '@/shared/ui/PublicShell'

function PasswordVisibilityIcon({ visible }: { visible: boolean }) {
  if (visible) {
    return (
      <svg viewBox="0 0 24 24" className="h-5 w-5" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
        <path
          d="M3 3l18 18M10.6 10.7a2 2 0 0 0 2.8 2.8M9.9 5.2A10.7 10.7 0 0 1 12 5c5.5 0 9.4 4 10 7-.2 1.1-.9 2.3-1.9 3.5M6.2 6.3C4.3 7.7 3.2 9.5 3 12c.6 3 4.5 7 9 7 1.7 0 3.2-.4 4.6-1.1"
          stroke="currentColor"
          strokeWidth="1.8"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
      </svg>
    )
  }

  return (
    <svg viewBox="0 0 24 24" className="h-5 w-5" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
      <path
        d="M2.5 12S6 5 12 5s9.5 7 9.5 7-3.5 7-9.5 7-9.5-7-9.5-7Z"
        stroke="currentColor"
        strokeWidth="1.8"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      <circle cx="12" cy="12" r="3" stroke="currentColor" strokeWidth="1.8" />
    </svg>
  )
}

function isLoginUnauthorizedError(error: unknown) {
  if (!error || typeof error !== 'object') return false
  const payload = error as ApiError
  return payload.kind === 'unauthorized' || payload.status === 401
}

const terminalChallengeCodes = new Set([
  'admin_login_challenge_invalid',
  'admin_login_challenge_expired',
  'admin_login_challenge_attempts_exceeded',
  'admin_login_challenge_consumed',
])

export function LoginPage() {
  const { status, login, verifyTotp } = useAuth()
  const { t } = useI18n()
  const location = useLocation()
  const navigate = useNavigate()
  const [searchParams] = useSearchParams()
  const [email, setEmail] = useState(() => authService.getLastLoginEmail())
  const [password, setPassword] = useState('')
  const [code, setCode] = useState('')
  const [challenge, setChallenge] = useState<AdminTOTPChallenge | null>(null)
  const [isPasswordVisible, setIsPasswordVisible] = useState(false)
  const [touched, setTouched] = useState({ email: false, password: false })
  const [isSubmitting, setIsSubmitting] = useState(false)
  const [submitError, setSubmitError] = useState<string | null>(null)
  const [focusTarget, setFocusTarget] = useState<'password' | 'totp' | null>(null)
  const passwordInputRef = useRef<HTMLInputElement>(null)
  const totpInputRef = useRef<HTMLInputElement>(null)

  const emailValid = useMemo(() => z.string().email().safeParse(email.trim()).success, [email])
  const passwordValid = password.trim().length > 0
  const passwordInvalid = touched.password && !passwordValid
  const canSubmit = emailValid && passwordValid && !isSubmitting
  const passwordSetupCompleted = searchParams.get('password_setup') === 'success'
  const fromState = location.state as {
    from?: { pathname?: string; search?: string }
  } | null
  const nextPath = fromState?.from?.pathname
    ? `${fromState.from.pathname}${fromState.from.search ?? ''}`
    : '/'

  useLayoutEffect(() => {
    if (!focusTarget || isSubmitting) return
    const input = focusTarget === 'totp' ? totpInputRef.current : passwordInputRef.current
    if (input && !input.disabled) input.focus()
  }, [focusTarget, isSubmitting])

  if (status === 'authenticated') return <Navigate to={nextPath} replace />

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setTouched({ email: true, password: true })
    setSubmitError(null)
    if (!canSubmit) return

    setIsSubmitting(true)
    try {
      const result = await login(email, password)
      setPassword('')
      setIsPasswordVisible(false)
      if (result.kind === 'totp_required') {
        setChallenge(result)
        setCode('')
        setFocusTarget('totp')
      } else {
        navigate(nextPath, { replace: true })
      }
    } catch (error: unknown) {
      setPassword('')
      setIsPasswordVisible(false)
      setSubmitError(
        isLoginUnauthorizedError(error)
          ? t('errors.backend.authentication_failed')
          : readAuthErrorMessage(error, t('login.submit_error'), t),
      )
    } finally {
      setIsSubmitting(false)
    }
  }

  async function handleTotpSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setSubmitError(null)
    if (!challenge || !/^\d{6,8}$/.test(code)) {
      setSubmitError(t('login.totp_validation'))
      return
    }

    setIsSubmitting(true)
    try {
      await verifyTotp(challenge.challengeToken, code)
      setChallenge(null)
      setCode('')
      navigate(nextPath, { replace: true })
    } catch (error: unknown) {
      setCode('')
      const safeError = projectApiError(error)
      setSubmitError(readAuthErrorMessage(safeError, t('login.totp_error'), t))
      if (safeError.code && terminalChallengeCodes.has(safeError.code)) {
        setPassword('')
        setTouched((current) => ({ ...current, password: false }))
        setChallenge(null)
        setFocusTarget('password')
      }
    } finally {
      setIsSubmitting(false)
    }
  }

  function clearChallenge() {
    setPassword('')
    setTouched((current) => ({ ...current, password: false }))
    setChallenge(null)
    setCode('')
    setSubmitError(null)
    setFocusTarget('password')
  }

  if (challenge) {
    return (
      <PublicShell title={t('login.totp_title')}>
        <div className="space-y-4">
          <p className="text-sm text-[var(--text-muted)]">{t('login.totp_subtitle')}</p>
          {submitError ? (
            <div role="alert" className="rounded-xl border border-danger-200 bg-danger-500/10 px-3 py-2 text-sm font-medium text-danger-700 dark:border-danger-500/30 dark:text-danger-300">
              {submitError}
            </div>
          ) : null}
          <form key="totp-step" className="space-y-4" aria-busy={isSubmitting} onSubmit={(event) => { void handleTotpSubmit(event) }}>
            <label className="block">
              <div className="text-sm font-semibold text-[var(--text)]">{t('login.totp_code')}</div>
              <input
                ref={totpInputRef}
                className="mt-2 w-full rounded-xl border border-[var(--border)] bg-[var(--surface)] px-4 py-3 text-base text-[var(--text)] outline-none focus:border-[var(--primary)] focus-visible:ring-2 focus-visible:ring-[var(--ring)]"
                inputMode="numeric"
                autoComplete="one-time-code"
                value={code}
                onChange={(event) => setCode(event.target.value.trim())}
                disabled={isSubmitting}
              />
            </label>
            <button
              type="submit"
              disabled={isSubmitting || !/^\d{6,8}$/.test(code)}
              className="w-full rounded-xl bg-[var(--primary)] px-4 py-3 text-base font-semibold text-white hover:bg-[var(--primary-hover)] disabled:cursor-not-allowed disabled:opacity-50"
            >
              {isSubmitting ? t('login.totp_verifying') : t('login.totp_verify')}
            </button>
            <button
              type="button"
              disabled={isSubmitting}
              onClick={clearChallenge}
              className="w-full rounded-xl border border-[var(--border)] px-4 py-3 text-base font-semibold text-[var(--text)] hover:bg-[var(--surface-muted)] disabled:cursor-not-allowed disabled:opacity-50"
            >
              {t('login.totp_back')}
            </button>
          </form>
        </div>
      </PublicShell>
    )
  }

  return (
    <PublicShell title={t('login.submit')}>
      <div className="space-y-4">
        {passwordSetupCompleted ? (
          <div className="rounded-xl border border-success-200 bg-success-500/10 px-3 py-2 text-sm font-medium text-success-700 dark:border-success-500/30 dark:text-success-300">
            {t('login.password_setup_success')}
          </div>
        ) : null}
        {submitError ? (
          <div role="alert" className="rounded-xl border border-danger-200 bg-danger-500/10 px-3 py-2 text-sm font-medium text-danger-700 dark:border-danger-500/30 dark:text-danger-300">
            {submitError}
          </div>
        ) : null}

        <form key="password-step" className="space-y-4" aria-busy={isSubmitting} onSubmit={(event) => { void handleSubmit(event) }}>
          <label className="block">
            <div className="text-sm font-semibold text-[var(--text)]">Email</div>
            <input
              className="mt-2 w-full rounded-xl border border-[var(--border)] bg-[var(--surface)] px-4 py-3 text-base text-[var(--text)] outline-none focus:border-[var(--primary)] focus-visible:ring-2 focus-visible:ring-[var(--ring)]"
              type="email"
              value={email}
              onChange={(event) => setEmail(event.target.value)}
              onBlur={() => setTouched((current) => ({ ...current, email: true }))}
              disabled={isSubmitting}
              autoComplete="username"
              placeholder={t('auth.email_placeholder')}
              aria-invalid={touched.email && !emailValid}
            />
            {touched.email && !emailValid ? <div className="mt-1 text-sm text-danger-500">{t('auth.validation.email')}</div> : null}
          </label>

          <div className="block">
            <label htmlFor="admin-login-password" className="text-sm font-semibold text-[var(--text)]">
              {t('auth.password_placeholder')}
            </label>
            <div className="relative mt-2">
              <input
                id="admin-login-password"
                ref={passwordInputRef}
                className="w-full rounded-xl border border-[var(--border)] bg-[var(--surface)] px-4 py-3 pr-12 text-base text-[var(--text)] outline-none focus:border-[var(--primary)] focus-visible:ring-2 focus-visible:ring-[var(--ring)]"
                type={isPasswordVisible ? 'text' : 'password'}
                value={password}
                onChange={(event) => setPassword(event.target.value)}
                onBlur={() => setTouched((current) => ({ ...current, password: true }))}
                disabled={isSubmitting}
                autoComplete="current-password"
                placeholder={t('auth.password_placeholder')}
                aria-invalid={passwordInvalid || undefined}
                aria-describedby={passwordInvalid ? 'admin-login-password-error' : undefined}
              />
              <button
                type="button"
                onClick={() => setIsPasswordVisible((current) => !current)}
                className="absolute right-3 top-1/2 inline-flex h-8 w-8 -translate-y-1/2 items-center justify-center rounded-lg text-[var(--text-muted)] hover:bg-[var(--surface-muted)] hover:text-[var(--text)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)]"
                aria-label={isPasswordVisible ? t('auth.hide_password') : t('auth.show_password')}
                title={isPasswordVisible ? t('auth.hide_password') : t('auth.show_password')}
                disabled={isSubmitting}
              >
                <PasswordVisibilityIcon visible={isPasswordVisible} />
              </button>
            </div>
            {passwordInvalid ? (
              <div id="admin-login-password-error" role="alert" className="mt-1 text-sm text-danger-500">
                {t('auth.validation.password')}
              </div>
            ) : null}
          </div>

          <button
            type="submit"
            disabled={!canSubmit}
            className="w-full rounded-xl bg-[var(--primary)] px-4 py-3 text-base font-semibold text-white hover:bg-[var(--primary-hover)] disabled:cursor-not-allowed disabled:opacity-50"
          >
            {isSubmitting ? (
              <span className="inline-flex items-center justify-center gap-2">
                <span className="h-4 w-4 animate-spin rounded-full border-2 border-white/30 border-t-white" aria-hidden="true" />
                {t('login.signing_in')}
              </span>
            ) : (
              t('login.submit')
            )}
          </button>
        </form>

        <div className="flex flex-col gap-2 border-t border-[var(--border)] pt-4">
          <Link
            to="/password-reset/request"
            className="text-sm font-semibold text-[var(--link)] hover:text-[var(--link-hover)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)]"
          >
            {t('login.forgot_password')}
          </Link>
          <p className="text-xs text-[var(--text-muted)]">{t('login.access_note')}</p>
        </div>
      </div>
    </PublicShell>
  )
}
