import { useMemo, useRef, useState } from 'react'
import { useI18n } from '@/core/i18n/useI18n'
import type {
  ClientStatus,
  ClientUserAction,
} from '@/modules/Clients/model/types'
import { replaceClientPasswordSchema } from '@/modules/Clients/model/validation'
import { ConfirmDialog } from '@/shared/ui/ConfirmDialog'

type UserConfirmAction = ClientUserAction | 'password'

function actionLabel(action: ClientUserAction, t: (key: string) => string) {
  return t(`clients.actions.${action.replace('-', '_')}`)
}

function actionTone(action: ClientUserAction) {
  return action === 'archive' || action === 'block' || action === 'reset-totp'
    ? 'border-danger-300 text-danger-700 dark:border-danger-500/25 dark:text-danger-300'
    : 'border-[var(--border)] text-[var(--text)]'
}

export function ClientUserActions({
  userId,
  userEmail,
  status,
  pendingKey,
  disabled = false,
  onAction,
  onReplacePassword,
}: {
  userId: string
  userEmail: string
  status: ClientStatus
  pendingKey: string | null
  disabled?: boolean
  onAction: (action: ClientUserAction) => Promise<void> | void
  onReplacePassword: (password: string) => Promise<void> | void
}) {
  const { t } = useI18n()
  const [confirmAction, setConfirmAction] = useState<UserConfirmAction | null>(null)
  const [password, setPassword] = useState('')
  const [confirmPassword, setConfirmPassword] = useState('')
  const [passwordTouched, setPasswordTouched] = useState(false)
  const passwordInputRef = useRef<HTMLInputElement | null>(null)
  const isBusy = disabled || pendingKey !== null
  const readOnly = status === 'archived'
  const actions: UserConfirmAction[] = readOnly
    ? []
    : [status === 'active' ? 'block' : 'unblock', 'archive', 'revoke-sessions', 'reset-totp', 'password']
  const passwordValidation = useMemo(
    () => replaceClientPasswordSchema.safeParse({ password, confirmPassword }),
    [confirmPassword, password],
  )

  function clearPassword() {
    setPassword('')
    setConfirmPassword('')
    setPasswordTouched(false)
  }

  if (readOnly) {
    return <p className="text-sm font-medium text-[var(--text-muted)]">{t('clients.actions.archived_read_only')}</p>
  }

  const title = confirmAction === 'password'
    ? t('clients.actions.replace_password')
    : confirmAction
      ? actionLabel(confirmAction, t)
      : ''

  return (
    <>
      <div className="flex flex-wrap gap-2">
        {actions.map((action) => {
          const key = `user:${action}:${userId}`
          return (
            <button
              key={action}
              type="button"
              disabled={isBusy}
              onClick={() => {
                clearPassword()
                setConfirmAction(action)
              }}
              className={`rounded-xl border px-3 py-2 text-xs font-semibold disabled:opacity-50 ${
                action === 'password' ? 'border-[var(--border)] text-[var(--text)]' : actionTone(action)
              }`}
            >
              {pendingKey === key
                ? t('clients.actions.working')
                : action === 'password'
                  ? t('clients.actions.replace_password')
                  : actionLabel(action, t)}
            </button>
          )
        })}
      </div>

      <ConfirmDialog
        isOpen={confirmAction !== null}
        title={title}
        description={
          confirmAction
            ? t(`clients.actions.user_confirm.${confirmAction.replace('-', '_')}`)
                .replace('{email}', userEmail)
            : ''
        }
        confirmLabel={title}
        tone="danger"
        isSubmitting={isBusy}
        initialFocusRef={confirmAction === 'password' ? passwordInputRef : undefined}
        onCancel={() => {
          clearPassword()
          setConfirmAction(null)
        }}
        onConfirm={async () => {
          if (!confirmAction) return
          if (confirmAction === 'password') {
            setPasswordTouched(true)
            if (!passwordValidation.success) return
            const submittedPassword = password
            clearPassword()
            await onReplacePassword(submittedPassword)
          } else {
            await onAction(confirmAction)
          }
          setConfirmAction(null)
        }}
      >
        {confirmAction === 'password' ? (
          <div className="mt-4 grid gap-3">
            <label className="grid gap-1">
              <span className="text-sm font-semibold text-[var(--text)]">{t('password.new')}</span>
              <input
                ref={passwordInputRef}
                type="password"
                value={password}
                disabled={isBusy}
                onChange={(event) => setPassword(event.target.value)}
                className="h-10 rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 text-sm text-[var(--text)]"
                autoComplete="new-password"
              />
            </label>
            <label className="grid gap-1">
              <span className="text-sm font-semibold text-[var(--text)]">{t('password.confirm')}</span>
              <input
                type="password"
                value={confirmPassword}
                disabled={isBusy}
                onChange={(event) => setConfirmPassword(event.target.value)}
                className="h-10 rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 text-sm text-[var(--text)]"
                autoComplete="new-password"
              />
            </label>
            {passwordTouched && !passwordValidation.success ? (
              <p role="alert" className="text-sm text-danger-600">{t('clients.actions.password_validation')}</p>
            ) : null}
          </div>
        ) : null}
      </ConfirmDialog>
    </>
  )
}
