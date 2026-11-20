import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useAuth } from '@/core/auth/useAuth'
import { useI18n } from '@/core/i18n/useI18n'
import { projectApiError } from '@/core/api/errors/ApiError'
import {
  archiveAdmin,
  blockAdmin,
  createAdmin,
  readApiErrorMessage,
  revokeAdminSessions,
  type AdminListItem,
  type CreateAdminInput,
} from '@/modules/Admins/api/adminsApi'
import { useAdminsList } from '@/modules/Admins/model/useAdminsList'
import { CreateAdminForm } from '@/modules/Admins/ui/CreateAdminForm'
import { AdminsList } from '@/modules/Admins/ui/AdminsList'
import { ErrorSupportDetails } from '@/shared/ui/ErrorSupportDetails'
import { AppShell } from '@/shared/ui/AppShell'

export function AdminsPage() {
  const { adminUser } = useAuth()
  const { t } = useI18n()
  const navigate = useNavigate()
  const { admins, error, errorDetails, status, reload } = useAdminsList()
  const [createOpen, setCreateOpen] = useState(false)
  const [createSubmitting, setCreateSubmitting] = useState(false)
  const [createError, setCreateError] = useState<string | null>(null)
  const [createErrorCause, setCreateErrorCause] = useState<unknown>(null)
  const [pendingActionKey, setPendingActionKey] = useState<string | null>(null)
  const [actionError, setActionError] = useState<string | null>(null)
  const [actionErrorCause, setActionErrorCause] = useState<unknown>(null)
  const [notice, setNotice] = useState<string | null>(null)

  async function handleCreate(input: CreateAdminInput) {
    setCreateSubmitting(true)
    setCreateError(null)
    setCreateErrorCause(null)
    setNotice(null)
    setActionError(null)
    setActionErrorCause(null)

    try {
      const created = await createAdmin(input)
      setCreateOpen(false)
      navigate(`/admins/${created.id}`)
    } catch (nextError) {
      setCreateError(readApiErrorMessage(nextError, t('admins.create_submit_error'), t))
      setCreateErrorCause(projectApiError(nextError))
    } finally {
      setCreateSubmitting(false)
    }
  }

  async function runAction(kind: 'block' | 'archive' | 'revoke', targetAdmin: AdminListItem) {
    setPendingActionKey(`${kind}:${targetAdmin.id}`)
    setActionError(null)
    setActionErrorCause(null)
    setNotice(null)

    try {
      if (kind === 'block') {
        await blockAdmin(targetAdmin.id)
        setNotice(t('admins.notice.blocked'))
      } else if (kind === 'archive') {
        await archiveAdmin(targetAdmin.id)
        setNotice(t('admins.notice.archived'))
      } else {
        await revokeAdminSessions(targetAdmin.id)
        setNotice(t('admins.notice.revoked'))
      }
      await reload()
    } catch (nextError) {
      setActionError(readApiErrorMessage(nextError, t('admins.actions.submit_error'), t))
      setActionErrorCause(projectApiError(nextError))
    } finally {
      setPendingActionKey(null)
    }
  }

  return (
    <AppShell title={t('nav.admins')}>
      <div className="mx-auto max-w-6xl space-y-4">
        <section className="flex flex-col gap-3 rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-5 shadow-[var(--shadow-soft)] sm:flex-row sm:items-start sm:justify-between">
          <div>
            <h2 className="text-base font-bold text-[var(--text)]">{t('admins.title')}</h2>
            <p className="mt-1 max-w-2xl text-sm text-[var(--text-muted)]">{t('admins.subtitle')}</p>
          </div>

          <button
            type="button"
            onClick={() => {
              setCreateOpen((current) => !current)
              setCreateError(null)
            }}
            className="inline-flex h-11 items-center justify-center rounded-xl bg-[var(--primary)] px-5 text-sm font-semibold text-white hover:bg-[var(--primary-hover)]"
          >
            {createOpen ? t('common.cancel') : t('admins.create_toggle')}
          </button>
        </section>

        {createOpen ? (
          <CreateAdminForm
            isSubmitting={createSubmitting}
            submitError={createError}
            submitErrorCause={createErrorCause}
            onCancel={() => {
              setCreateOpen(false)
              setCreateError(null)
              setCreateErrorCause(null)
            }}
            onSubmit={handleCreate}
          />
        ) : null}

        {notice ? (
          <div role="status" className="rounded-2xl border border-success-300 bg-success-500/10 px-4 py-3 text-sm font-medium text-success-700 dark:border-success-500/25 dark:bg-success-500/15 dark:text-success-300">
            {notice}
          </div>
        ) : null}

        {actionError ? (
          <div role="alert" className="rounded-2xl border border-danger-300 bg-danger-500/10 px-4 py-3 text-sm font-medium text-danger-700 dark:border-danger-500/25 dark:bg-danger-500/15 dark:text-danger-300">
            <div>{actionError}</div>
            <ErrorSupportDetails error={actionErrorCause} className="mt-3" />
          </div>
        ) : null}

        {status === 'loading' ? (
          <div className="space-y-3">
            {Array.from({ length: 3 }).map((_, index) => (
              <div
                key={index}
                className="h-32 animate-pulse rounded-2xl border border-[var(--border)] bg-[var(--surface-muted)]"
              />
            ))}
          </div>
        ) : null}

        {status === 'error' ? (
          <section className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-6 text-center shadow-[var(--shadow-soft)]">
            <h3 className="text-base font-bold text-[var(--text)]">{t('admins.list_error_title')}</h3>
            <p className="mt-2 text-sm text-[var(--text-muted)]">{error}</p>
            <ErrorSupportDetails error={errorDetails} className="mt-4 text-left text-[var(--text-muted)]" />
            <button
              type="button"
              onClick={() => void reload()}
              className="mt-4 inline-flex h-10 items-center justify-center rounded-xl border border-[var(--border)] px-4 text-sm font-semibold text-[var(--text)] hover:bg-[var(--surface-muted)]"
            >
              {t('common.retry')}
            </button>
          </section>
        ) : null}

        {status === 'ready' && admins.length === 0 ? (
          <section className="rounded-2xl border border-dashed border-[var(--border)] bg-[var(--surface)] p-8 text-center shadow-[var(--shadow-soft)]">
            <h3 className="text-base font-bold text-[var(--text)]">{t('admins.empty_title')}</h3>
            <p className="mt-2 text-sm text-[var(--text-muted)]">{t('admins.empty_subtitle')}</p>
          </section>
        ) : null}

        {status === 'ready' && admins.length > 0 ? (
        <AdminsList
          admins={admins}
          currentAdminId={adminUser?.id ?? null}
          pendingActionKey={pendingActionKey}
          onBlock={(targetAdmin) => runAction('block', targetAdmin)}
          onArchive={(targetAdmin) => runAction('archive', targetAdmin)}
          onRevokeSessions={(targetAdmin) => runAction('revoke', targetAdmin)}
        />
      ) : null}
      </div>
    </AppShell>
  )
}
