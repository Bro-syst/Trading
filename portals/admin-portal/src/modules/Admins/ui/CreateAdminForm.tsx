import { useMemo, useState } from 'react'
import { z } from 'zod'
import { useI18n } from '@/core/i18n/useI18n'
import { passwordSchema } from '@/core/security/passwordPolicy'
import type { CreateAdminInput } from '@/modules/Admins/api/adminsApi'
import { ErrorSupportDetails } from '@/shared/ui/ErrorSupportDetails'

const createAdminSchema = z.object({
  email: z.string().email(),
  password: passwordSchema,
})

type CreateAdminFormProps = {
  isSubmitting: boolean
  submitError: string | null
  submitErrorCause?: unknown
  onCancel: () => void
  onSubmit: (input: CreateAdminInput) => Promise<void> | void
}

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

export function CreateAdminForm({
  isSubmitting,
  submitError,
  submitErrorCause,
  onCancel,
  onSubmit,
}: CreateAdminFormProps) {
  const { t } = useI18n()
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [isPasswordVisible, setIsPasswordVisible] = useState(false)
  const [touched, setTouched] = useState<{ email: boolean; password: boolean }>({
    email: false,
    password: false,
  })

  const validation = useMemo(() => createAdminSchema.safeParse({ email: email.trim(), password }), [email, password])
  const emailValid = createAdminSchema.shape.email.safeParse(email.trim()).success
  const passwordValid = createAdminSchema.shape.password.safeParse(password).success

  return (
    <section className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-5 shadow-[var(--shadow-soft)]">
      <div className="flex flex-col gap-2 sm:flex-row sm:items-start sm:justify-between">
        <div>
          <h2 className="text-base font-bold text-[var(--text)]">{t('admins.create_title')}</h2>
          <p className="mt-1 text-sm text-[var(--text-muted)]">{t('admins.create_subtitle')}</p>
        </div>
        <button
          type="button"
          onClick={onCancel}
          className="inline-flex h-10 items-center justify-center rounded-xl border border-[var(--border)] px-4 text-sm font-semibold text-[var(--text)] hover:bg-[var(--surface-muted)]"
        >
          {t('common.cancel')}
        </button>
      </div>

      <form
        className="mt-5 grid gap-4 md:grid-cols-2"
        onSubmit={(event) => {
          event.preventDefault()
          setTouched({ email: true, password: true })
          if (!validation.success || isSubmitting) return
          void onSubmit({
            email: email.trim(),
            password,
            role: 'platform_admin',
          })
        }}
      >
        <label className="grid gap-1">
          <span className="text-sm font-semibold text-[var(--text)]">{t('common.email')}</span>
          <input
            type="email"
            value={email}
            disabled={isSubmitting}
            onChange={(event) => setEmail(event.target.value)}
            onBlur={() => setTouched((current) => ({ ...current, email: true }))}
            className="h-11 rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 text-sm font-medium text-[var(--text)] outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)]"
            placeholder={t('auth.email_placeholder')}
            autoComplete="email"
            spellCheck={false}
            autoCapitalize="none"
            autoCorrect="off"
          />
          {touched.email && !emailValid ? (
            <span className="text-sm text-danger-500">{t('auth.validation.email')}</span>
          ) : null}
        </label>

        <label className="grid gap-1">
          <span className="text-sm font-semibold text-[var(--text)]">{t('common.role')}</span>
          <input
            type="text"
            value={t('admins.role.platform_admin')}
            disabled
            className="h-11 rounded-xl border border-[var(--border)] bg-[var(--surface-muted)] px-3 text-sm font-medium text-[var(--text)] opacity-100"
          />
          <span className="text-xs text-[var(--text-muted)]">{t('admins.create_role_hint')}</span>
        </label>

        <label className="grid gap-1">
          <span className="text-sm font-semibold text-[var(--text)]">{t('common.password')}</span>
          <div className="relative">
            <input
              type={isPasswordVisible ? 'text' : 'password'}
              value={password}
              disabled={isSubmitting}
              onChange={(event) => setPassword(event.target.value)}
              onBlur={() => setTouched((current) => ({ ...current, password: true }))}
              className="h-11 w-full rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 pr-12 text-sm font-medium text-[var(--text)] outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)]"
              placeholder={t('auth.password_placeholder')}
              autoComplete="new-password"
            />
            <button
              type="button"
              onClick={() => setIsPasswordVisible((current) => !current)}
              className="absolute right-3 top-1/2 inline-flex h-8 w-8 -translate-y-1/2 items-center justify-center rounded-lg text-[var(--text-muted)] hover:bg-[var(--surface-muted)] hover:text-[var(--text)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)]"
              aria-label={isPasswordVisible ? t('auth.hide_password') : t('auth.show_password')}
              title={isPasswordVisible ? t('auth.hide_password') : t('auth.show_password')}
            >
              <PasswordVisibilityIcon visible={isPasswordVisible} />
            </button>
          </div>
          <span className="text-xs text-[var(--text-muted)]">{t('admins.create_password_hint')}</span>
          {touched.password && !passwordValid ? (
            <span className="text-sm text-danger-500">{t('admins.create_password_error')}</span>
          ) : null}
        </label>

        {submitError ? (
          <div role="alert" className="md:col-span-2 rounded-xl border border-danger-300 bg-danger-500/10 px-3 py-3 text-sm text-danger-700 dark:border-danger-500/25 dark:bg-danger-500/15 dark:text-danger-300">
            <div>{submitError}</div>
            <ErrorSupportDetails error={submitErrorCause} className="mt-3" />
          </div>
        ) : null}

        <div className="md:col-span-2 flex justify-end">
          <button
            type="submit"
            disabled={!validation.success || isSubmitting}
            className="inline-flex h-11 items-center justify-center rounded-xl bg-[var(--primary)] px-5 text-sm font-semibold text-white hover:bg-[var(--primary-hover)] disabled:cursor-not-allowed disabled:opacity-50"
          >
            {isSubmitting ? t('admins.create_submitting') : t('admins.create_submit')}
          </button>
        </div>
      </form>
    </section>
  )
}
