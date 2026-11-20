import { Link, Navigate, useParams } from 'react-router-dom'
import { useState } from 'react'
import { useAuth } from '@/core/auth/useAuth'
import { useI18n } from '@/core/i18n/useI18n'
import { projectApiError } from '@/core/api/errors/ApiError'
import {
  archiveAdmin,
  blockAdmin,
  readApiErrorMessage,
  revokeAdminSessions,
} from '@/modules/Admins/api/adminsApi'
import { useAdminDetail } from '@/modules/Admins/model/useAdminDetail'
import { useAdminDateFormatter } from '@/modules/Admins/model/useAdminDateFormatter'
import { AdminActions, type AdminActionKind } from '@/modules/Admins/ui/AdminActions'
import { AdminStatusBadge } from '@/modules/Admins/ui/AdminStatusBadge'
import { ErrorSupportDetails } from '@/shared/ui/ErrorSupportDetails'
import { AppShell } from '@/shared/ui/AppShell'

function resolveRoleLabel(role: string, t: (key: string) => string) {
  const translated = t(`admins.role.${role}`)
  return translated === `admins.role.${role}` ? role : translated
}

export function AdminDetailPage() {
  const { adminUser: currentAdmin } = useAuth()
  const { adminId } = useParams<{ adminId: string }>()
  const { t } = useI18n()
  const formatDateTime = useAdminDateFormatter()
  const [pendingAction, setPendingAction] = useState<AdminActionKind | null>(null)
  const [actionError, setActionError] = useState<string | null>(null)
  const [actionErrorCause, setActionErrorCause] = useState<unknown>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const { admin, error, errorDetails, status, reload } = useAdminDetail(adminId ?? null)

  if (!adminId) return <Navigate to="/admins" replace />

  async function runAction(kind: AdminActionKind) {
    if (!admin) return

    setPendingAction(kind)
    setActionError(null)
    setActionErrorCause(null)
    setNotice(null)

    try {
      if (kind === 'block') {
        await blockAdmin(admin.id)
        setNotice(t('admins.notice.blocked'))
      } else if (kind === 'archive') {
        await archiveAdmin(admin.id)
        setNotice(t('admins.notice.archived'))
      } else {
        await revokeAdminSessions(admin.id)
        setNotice(t('admins.notice.revoked'))
      }
      await reload()
    } catch (nextError) {
      setActionError(readApiErrorMessage(nextError, t('admins.actions.submit_error'), t))
      setActionErrorCause(projectApiError(nextError))
    } finally {
      setPendingAction(null)
    }
  }

  return (
    <AppShell title={t('admins.detail_title')}>
      <div className="mx-auto max-w-5xl space-y-4">
        <div>
          <Link className="text-sm font-semibold text-[var(--link)] hover:underline" to="/admins">
            {t('common.back')}
          </Link>
        </div>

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
          <div className="h-72 animate-pulse rounded-2xl border border-[var(--border)] bg-[var(--surface-muted)]" />
        ) : null}

        {status === 'error' ? (
          <section className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-6 text-center shadow-[var(--shadow-soft)]">
            <h2 className="text-base font-bold text-[var(--text)]">{t('admins.detail_error_title')}</h2>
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

        {status === 'ready' && admin ? (
          <>
            <section className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-5 shadow-[var(--shadow-soft)]">
              <div className="flex flex-col gap-4 lg:flex-row lg:items-start lg:justify-between">
                <div>
                  <div className="flex flex-wrap items-center gap-3">
                    <h2 className="text-xl font-bold text-[var(--text)]">{admin.email}</h2>
                    <AdminStatusBadge status={admin.status} />
                  </div>
                  <p className="mt-2 text-sm text-[var(--text-muted)]">{t('admins.detail_subtitle')}</p>
                </div>

                <AdminActions
                  adminId={admin.id}
                  adminEmail={admin.email}
                  adminStatus={admin.status}
                  currentAdminId={currentAdmin?.id ?? null}
                  pendingAction={pendingAction}
                  onBlock={() => runAction('block')}
                  onArchive={() => runAction('archive')}
                  onRevokeSessions={() => runAction('revoke')}
                />
              </div>
            </section>

            <section className="grid gap-4 lg:grid-cols-2">
              <article className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-5 shadow-[var(--shadow-soft)]">
                <h3 className="text-sm font-semibold uppercase tracking-wide text-[var(--text-muted)]">
                  {t('admins.detail_identity')}
                </h3>
                <dl className="mt-4 space-y-4">
                  <div>
                    <dt className="text-xs font-semibold uppercase tracking-wide text-[var(--text-muted)]">{t('admins.table.email')}</dt>
                    <dd className="mt-1 text-sm font-medium text-[var(--text)]">{admin.email}</dd>
                  </div>
                  <div>
                    <dt className="text-xs font-semibold uppercase tracking-wide text-[var(--text-muted)]">{t('admins.table.role')}</dt>
                    <dd className="mt-1 text-sm font-medium text-[var(--text)]">{resolveRoleLabel(admin.role, t)}</dd>
                  </div>
                  <div>
                    <dt className="text-xs font-semibold uppercase tracking-wide text-[var(--text-muted)]">{t('admins.table.status')}</dt>
                    <dd className="mt-1 text-sm font-medium text-[var(--text)]">{t(`admins.status.${admin.status}`)}</dd>
                  </div>
                  <div>
                    <dt className="text-xs font-semibold uppercase tracking-wide text-[var(--text-muted)]">{t('admins.detail_id')}</dt>
                    <dd className="mt-1 break-all text-sm font-medium text-[var(--text)]">{admin.id}</dd>
                  </div>
                </dl>
              </article>

              <article className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-5 shadow-[var(--shadow-soft)]">
                <h3 className="text-sm font-semibold uppercase tracking-wide text-[var(--text-muted)]">
                  {t('admins.detail_activity')}
                </h3>
                <dl className="mt-4 space-y-4">
                  <div>
                    <dt className="text-xs font-semibold uppercase tracking-wide text-[var(--text-muted)]">{t('admins.table.last_login')}</dt>
                    <dd className="mt-1 text-sm font-medium text-[var(--text)]">{formatDateTime(admin.lastLoginAt)}</dd>
                  </div>
                  <div>
                    <dt className="text-xs font-semibold uppercase tracking-wide text-[var(--text-muted)]">{t('admins.detail_created_at')}</dt>
                    <dd className="mt-1 text-sm font-medium text-[var(--text)]">{formatDateTime(admin.createdAt)}</dd>
                  </div>
                  <div>
                    <dt className="text-xs font-semibold uppercase tracking-wide text-[var(--text-muted)]">{t('admins.detail_updated_at')}</dt>
                    <dd className="mt-1 text-sm font-medium text-[var(--text)]">{formatDateTime(admin.updatedAt)}</dd>
                  </div>
                </dl>
              </article>
            </section>
          </>
        ) : null}
      </div>
    </AppShell>
  )
}
