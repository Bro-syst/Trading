import { useMemo, useState } from 'react'
import { useI18n } from '@/core/i18n/useI18n'
import type { AddClientUserInput } from '@/modules/Clients/model/types'
import {
  addClientUserSchema,
  clientEmailSchema,
  clientPasswordSchema,
} from '@/modules/Clients/model/validation'
import { ErrorSupportDetails } from '@/shared/ui/ErrorSupportDetails'

type AddClientUserFormProps = {
  isSubmitting: boolean
  error: unknown
  onCancel: () => void
  onSubmit: (input: AddClientUserInput) => Promise<void> | void
}

export function AddClientUserForm({ isSubmitting, error, onCancel, onSubmit }: AddClientUserFormProps) {
  const { t } = useI18n()
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [confirmPassword, setConfirmPassword] = useState('')
  const [touched, setTouched] = useState({ email: false, password: false, confirmPassword: false })
  const validation = useMemo(
    () => addClientUserSchema.safeParse({ email: email.trim(), password, confirmPassword }),
    [confirmPassword, email, password],
  )

  function clearSecrets() {
    setPassword('')
    setConfirmPassword('')
    setTouched((current) => ({ ...current, password: false, confirmPassword: false }))
  }

  return (
    <section className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-5 shadow-[var(--shadow-soft)]">
      <div className="flex items-start justify-between gap-3">
        <div>
          <h3 className="text-base font-bold text-[var(--text)]">{t('clients.users.add_title')}</h3>
          <p className="mt-1 text-sm text-[var(--text-muted)]">{t('clients.users.add_subtitle')}</p>
        </div>
        <button
          type="button"
          disabled={isSubmitting}
          onClick={() => {
            clearSecrets()
            onCancel()
          }}
          className="rounded-xl border border-[var(--border)] px-4 py-2 text-sm font-semibold text-[var(--text)] disabled:opacity-50"
        >
          {t('common.cancel')}
        </button>
      </div>

      <form
        className="mt-5 grid gap-4 md:grid-cols-2"
        onSubmit={(event) => {
          event.preventDefault()
          setTouched({ email: true, password: true, confirmPassword: true })
          if (!validation.success || isSubmitting) return
          const submittedPassword = password
          clearSecrets()
          void onSubmit({ email: email.trim(), password: submittedPassword })
        }}
      >
        <label className="grid gap-1">
          <span className="text-sm font-semibold text-[var(--text)]">{t('common.email')}</span>
          <input
            aria-label={t('clients.users.email_label')}
            type="email"
            value={email}
            disabled={isSubmitting}
            onChange={(event) => setEmail(event.target.value)}
            onBlur={() => setTouched((current) => ({ ...current, email: true }))}
            className="h-11 rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 text-sm text-[var(--text)]"
            autoComplete="email"
          />
          {touched.email && !clientEmailSchema.safeParse(email.trim()).success ? (
            <span role="alert" className="text-sm text-danger-600">{t('auth.validation.email')}</span>
          ) : null}
        </label>

        <label className="grid gap-1">
          <span className="text-sm font-semibold text-[var(--text)]">{t('clients.users.password_label')}</span>
          <input
            type="password"
            value={password}
            disabled={isSubmitting}
            onChange={(event) => setPassword(event.target.value)}
            onBlur={() => setTouched((current) => ({ ...current, password: true }))}
            className="h-11 rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 text-sm text-[var(--text)]"
            autoComplete="new-password"
          />
          {touched.password && !clientPasswordSchema.safeParse(password).success ? (
            <span role="alert" className="text-sm text-danger-600">{t('password.validation.policy')}</span>
          ) : null}
        </label>

        <label className="grid gap-1">
          <span className="text-sm font-semibold text-[var(--text)]">{t('password.confirm')}</span>
          <input
            type="password"
            value={confirmPassword}
            disabled={isSubmitting}
            onChange={(event) => setConfirmPassword(event.target.value)}
            onBlur={() => setTouched((current) => ({ ...current, confirmPassword: true }))}
            className="h-11 rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 text-sm text-[var(--text)]"
            autoComplete="new-password"
          />
          {touched.confirmPassword && password !== confirmPassword ? (
            <span role="alert" className="text-sm text-danger-600">{t('password.validation.confirm')}</span>
          ) : null}
        </label>

        {error ? (
          <div role="alert" className="rounded-xl border border-danger-300 bg-danger-500/10 p-3 text-sm text-danger-700 md:col-span-2 dark:text-danger-300">
            <div>{t('clients.users.add_error')}</div>
            <ErrorSupportDetails error={error} className="mt-2" />
          </div>
        ) : null}

        <div className="flex justify-end md:col-span-2">
          <button
            type="submit"
            disabled={!validation.success || isSubmitting}
            className="h-11 rounded-xl bg-[var(--primary)] px-5 text-sm font-semibold text-white disabled:opacity-50"
          >
            {isSubmitting ? t('clients.users.adding') : t('clients.users.add_submit')}
          </button>
        </div>
      </form>
    </section>
  )
}
