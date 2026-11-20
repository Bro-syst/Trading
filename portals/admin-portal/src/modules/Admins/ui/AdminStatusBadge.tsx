import { useI18n } from '@/core/i18n/useI18n'

function statusClasses(status: string) {
  if (status === 'active') {
    return 'border-success-200 bg-success-500/10 text-success-700 dark:border-success-500/25 dark:bg-success-500/15 dark:text-success-300'
  }

  if (status === 'blocked') {
    return 'border-warning-200 bg-warning-500/10 text-warning-700 dark:border-warning-500/25 dark:bg-warning-500/15 dark:text-warning-300'
  }

  if (status === 'archived') {
    return 'border-neutral-300 bg-neutral-500/10 text-neutral-700 dark:border-neutral-500/25 dark:bg-neutral-500/15 dark:text-neutral-300'
  }

  return 'border-[var(--border)] bg-[var(--surface-muted)] text-[var(--text-muted)]'
}

export function AdminStatusBadge({ status }: { status: string }) {
  const { t } = useI18n()
  const translated = t(`admins.status.${status}`)
  const label = translated === `admins.status.${status}` ? status : translated

  return (
    <span
      className={[
        'inline-flex items-center rounded-full border px-2.5 py-1 text-xs font-semibold uppercase tracking-wide',
        statusClasses(status),
      ].join(' ')}
    >
      {label}
    </span>
  )
}
