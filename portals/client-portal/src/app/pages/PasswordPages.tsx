import { useLayoutEffect, useState, type FormEvent } from 'react'
import { Link, useLocation } from 'react-router-dom'
import { clientApi } from '@/core/api/clientApi'
import { safeErrorMessage } from '@/core/api/errors'
import { preparePasswordAccessToken, scrubPasswordAccessLocation } from '@/core/auth/passwordAccessToken'
import { passwordSchema } from '@/core/security/passwordPolicy'
import { useI18n } from '@/core/i18n/useI18n'
import { PublicShell } from '@/shared/PublicShell'

function PasswordForm({
  action,
  kind,
}: {
  action: (password: string) => Promise<number | void>
  kind: 'setup' | 'reset'
}) {
  const { t } = useI18n()
  const [password, setPassword] = useState('')
  const [confirmation, setConfirmation] = useState('')
  const [error, setError] = useState('')
  const [result, setResult] = useState<number | null | undefined>(undefined)
  const [pending, setPending] = useState(false)
  const submit = async (event: FormEvent) => {
    event.preventDefault()
    if (!passwordSchema.safeParse(password).success || password !== confirmation) {
      setError(t('password_policy'))
      return
    }
    setError('')
    setPending(true)
    const submittedPassword = password
    setPassword('')
    setConfirmation('')
    try {
      setResult((await action(submittedPassword)) ?? null)
    } catch (cause) {
      setError(safeErrorMessage(cause, 'password', t))
    } finally {
      setPending(false)
    }
  }
  if (result !== undefined) {
    return (
      <p role="status">
        {kind === 'setup' ? t('password_setup_complete') : t('password_reset_complete')}
        {typeof result === 'number' && result > 0 ? ` ${t('password_sessions_revoked', { count: result })}` : ''}
      </p>
    )
  }
  return (
    <form
      onSubmit={(event) => {
        void submit(event)
      }}
    >
      <label>
        {t('password_new')}
        <input
          type="password"
          autoComplete="new-password"
          value={password}
          onChange={(event) => setPassword(event.target.value)}
        />
      </label>
      <label>
        {t('password_confirm')}
        <input
          type="password"
          autoComplete="new-password"
          value={confirmation}
          onChange={(event) => setConfirmation(event.target.value)}
        />
      </label>
      {error && <p role="alert">{error}</p>}
      <button type="submit" disabled={pending}>
        {pending ? t('password_submitting') : t(kind === 'setup' ? 'password_set' : 'password_reset')}
      </button>
    </form>
  )
}

function TokenPage({ kind }: { kind: 'setup' | 'reset' }) {
  const { t } = useI18n()
  const location = useLocation()
  const [passwordAccess] = useState(() => preparePasswordAccessToken(kind, location))
  const token = passwordAccess.token
  useLayoutEffect(() => {
    scrubPasswordAccessLocation(passwordAccess)
  }, [passwordAccess])
  const title = t(kind === 'setup' ? 'password_setup_title' : 'password_reset_title')
  if (!token)
    return (
      <PublicShell title={title}>
        <p role="alert">{t('password_link_invalid')}</p>
        <Link to="/login">{t('return_to_login')}</Link>
      </PublicShell>
    )
  const action =
    kind === 'setup'
      ? (password: string) => clientApi.setupPassword(token, password)
      : (password: string) => clientApi.confirmPasswordReset(token, password)
  return (
    <PublicShell title={title}>
      <PasswordForm action={action} kind={kind} />
    </PublicShell>
  )
}

export function PasswordSetupPage() {
  return <TokenPage kind="setup" />
}
export function PasswordResetConfirmPage() {
  return <TokenPage kind="reset" />
}

export function PasswordResetRequestPage() {
  const { t } = useI18n()
  const [email, setEmail] = useState('')
  const [error, setError] = useState('')
  const [complete, setComplete] = useState(false)
  const [pending, setPending] = useState(false)
  const submit = async (event: FormEvent) => {
    event.preventDefault()
    if (!email.includes('@')) {
      setError(t('auth_invalid_email'))
      return
    }
    setError('')
    setPending(true)
    try {
      await clientApi.requestPasswordReset(email)
      setComplete(true)
    } catch (cause) {
      setError(safeErrorMessage(cause, 'password', t))
    } finally {
      setPending(false)
    }
  }
  return (
    <PublicShell title={t('password_access')}>
      <p>{t('password_reset_help')}</p>
      {complete ? (
        <p role="status">{t('password_reset_accepted')}</p>
      ) : (
        <form
          onSubmit={(event) => {
            void submit(event)
          }}
        >
          <label>
            {t('auth_email')}
            <input type="email" value={email} onChange={(event) => setEmail(event.target.value)} />
          </label>
          {error && <p role="alert">{error}</p>}
          <button type="submit" disabled={pending}>
            {pending ? t('password_requesting') : t('password_request_reset')}
          </button>
        </form>
      )}
      <Link to="/login">{t('return_to_login')}</Link>
    </PublicShell>
  )
}
