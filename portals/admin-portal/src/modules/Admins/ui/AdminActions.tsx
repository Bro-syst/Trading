import { useState } from 'react'
import { useI18n } from '@/core/i18n/useI18n'
import { ConfirmDialog } from '@/shared/ui/ConfirmDialog'

export type AdminActionKind = 'block' | 'archive' | 'revoke'

type AdminActionsProps = {
  adminId: string
  adminEmail: string
  adminStatus: string
  currentAdminId?: string | null
  pendingAction: AdminActionKind | null
  onBlock: () => Promise<void> | void
  onArchive: () => Promise<void> | void
  onRevokeSessions: () => Promise<void> | void
}

export function AdminActions({
  adminId,
  adminEmail,
  adminStatus,
  currentAdminId,
  pendingAction,
  onBlock,
  onArchive,
  onRevokeSessions,
}: AdminActionsProps) {
  const { t } = useI18n()
  const [confirmAction, setConfirmAction] = useState<AdminActionKind | null>(null)
  const [isConfirmSubmitting, setIsConfirmSubmitting] = useState(false)
  const isSelf = currentAdminId === adminId
  const isBusy = pendingAction !== null

  const canBlock = !isSelf && adminStatus !== 'archived'
  const canArchive = !isSelf && adminStatus !== 'archived'
  const canRevoke = !isSelf
  const lifecycleDisabledTitle = isSelf
    ? t('admins.actions.self_disabled')
    : adminStatus === 'archived'
      ? t('admins.actions.archived_disabled')
      : undefined
  const revokeDisabledTitle = isSelf ? t('admins.actions.self_disabled') : undefined

  async function handleConfirm() {
    if (!confirmAction) return

    setIsConfirmSubmitting(true)

    try {
      if (confirmAction === 'block') {
        await onBlock()
      } else if (confirmAction === 'archive') {
        await onArchive()
      } else {
        await onRevokeSessions()
      }
      setConfirmAction(null)
    } finally {
      setIsConfirmSubmitting(false)
    }
  }

  const confirmTitle =
    confirmAction === 'block'
      ? t('admins.actions.block')
      : confirmAction === 'archive'
        ? t('admins.actions.archive')
        : confirmAction === 'revoke'
          ? t('admins.actions.revoke_sessions')
          : ''

  const confirmDescription =
    confirmAction === 'block'
      ? t('admins.actions.block_confirm')
      : confirmAction === 'archive'
        ? t('admins.actions.archive_confirm')
        : confirmAction === 'revoke'
          ? t('admins.actions.revoke_confirm')
          : ''

  return (
    <>
      <div className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          disabled={!canBlock || isBusy}
          title={!canBlock ? lifecycleDisabledTitle : undefined}
          onClick={() => setConfirmAction('block')}
          className="rounded-lg border border-warning-300 px-3 py-2 text-xs font-semibold text-warning-700 transition hover:bg-warning-500/10 disabled:cursor-not-allowed disabled:opacity-50 dark:border-warning-500/25 dark:text-warning-300"
        >
          {pendingAction === 'block' ? t('admins.actions.working') : t('admins.actions.block')}
        </button>

        <button
          type="button"
          disabled={!canArchive || isBusy}
          title={!canArchive ? lifecycleDisabledTitle : undefined}
          onClick={() => setConfirmAction('archive')}
          className="rounded-lg border border-danger-300 px-3 py-2 text-xs font-semibold text-danger-700 transition hover:bg-danger-500/10 disabled:cursor-not-allowed disabled:opacity-50 dark:border-danger-500/25 dark:text-danger-300"
        >
          {pendingAction === 'archive' ? t('admins.actions.working') : t('admins.actions.archive')}
        </button>

        <button
          type="button"
          disabled={!canRevoke || isBusy}
          title={!canRevoke ? revokeDisabledTitle : undefined}
          onClick={() => setConfirmAction('revoke')}
          className="rounded-lg border border-[var(--border)] px-3 py-2 text-xs font-semibold text-[var(--text)] transition hover:bg-[var(--surface-muted)] disabled:cursor-not-allowed disabled:opacity-50"
        >
          {pendingAction === 'revoke' ? t('admins.actions.working') : t('admins.actions.revoke_sessions')}
        </button>

        <span className="sr-only">{adminEmail}</span>
      </div>

      <ConfirmDialog
        isOpen={confirmAction !== null}
        title={confirmTitle}
        description={confirmDescription}
        confirmLabel={confirmTitle}
        tone={confirmAction === 'revoke' ? 'danger' : confirmAction ? 'danger' : 'default'}
        isSubmitting={isConfirmSubmitting}
        onCancel={() => setConfirmAction(null)}
        onConfirm={handleConfirm}
      />
    </>
  )
}
