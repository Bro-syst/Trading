import { Link } from 'react-router-dom'
import { useI18n } from '@/core/i18n/useI18n'
import type { AdminListItem } from '@/modules/Admins/api/adminsApi'
import { useAdminDateFormatter } from '@/modules/Admins/model/useAdminDateFormatter'
import { AdminActions, type AdminActionKind } from '@/modules/Admins/ui/AdminActions'
import { AdminStatusBadge } from '@/modules/Admins/ui/AdminStatusBadge'

type AdminsListProps = {
  admins: AdminListItem[]
  currentAdminId?: string | null
  pendingActionKey: string | null
  onBlock: (admin: AdminListItem) => Promise<void> | void
  onArchive: (admin: AdminListItem) => Promise<void> | void
  onRevokeSessions: (admin: AdminListItem) => Promise<void> | void
}

function resolveRoleLabel(role: string, t: (key: string) => string) {
  const translated = t(`admins.role.${role}`)
  return translated === `admins.role.${role}` ? role : translated
}

function readPendingAction(pendingActionKey: string | null, adminId: string): AdminActionKind | null {
  if (!pendingActionKey) return null
  const [action, targetAdminId] = pendingActionKey.split(':')
  if (targetAdminId !== adminId) return null
  if (action === 'block' || action === 'archive' || action === 'revoke') return action
  return null
}

export function AdminsList({
  admins,
  currentAdminId,
  pendingActionKey,
  onBlock,
  onArchive,
  onRevokeSessions,
}: AdminsListProps) {
  const { t } = useI18n()
  const formatDateTime = useAdminDateFormatter()

  return (
    <div className="space-y-3">
      {admins.map((admin) => (
        <article
          key={admin.id}
          className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-4 shadow-[var(--shadow-soft)]"
        >
          <div className="flex flex-col gap-3 lg:flex-row lg:items-start lg:justify-between">
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-2">
                <Link
                  to={`/admins/${admin.id}`}
                  className="truncate text-base font-bold text-[var(--text)] hover:text-[var(--link)]"
                >
                  {admin.email}
                </Link>
                <AdminStatusBadge status={admin.status} />
              </div>

              <div className="mt-3 grid gap-3 text-sm text-[var(--text-muted)] sm:grid-cols-3">
                <div>
                  <div className="text-xs font-semibold uppercase tracking-wide">{t('admins.table.role')}</div>
                  <div className="mt-1 font-medium text-[var(--text)]">{resolveRoleLabel(admin.role, t)}</div>
                </div>
                <div>
                  <div className="text-xs font-semibold uppercase tracking-wide">{t('admins.table.status')}</div>
                  <div className="mt-1 font-medium text-[var(--text)]">{t(`admins.status.${admin.status}`)}</div>
                </div>
                <div>
                  <div className="text-xs font-semibold uppercase tracking-wide">{t('admins.table.last_login')}</div>
                  <div className="mt-1 font-medium text-[var(--text)]">{formatDateTime(admin.lastLoginAt)}</div>
                </div>
              </div>
            </div>

            <div className="lg:max-w-[360px]">
              <AdminActions
                adminId={admin.id}
                adminEmail={admin.email}
                adminStatus={admin.status}
                currentAdminId={currentAdminId}
                pendingAction={readPendingAction(pendingActionKey, admin.id)}
                onBlock={() => onBlock(admin)}
                onArchive={() => onArchive(admin)}
                onRevokeSessions={() => onRevokeSessions(admin)}
              />
            </div>
          </div>
        </article>
      ))}
    </div>
  )
}
