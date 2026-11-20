import { useI18n } from '@/core/i18n/useI18n'
import type { ClientStatus } from '@/modules/Clients/model/types'

export function ClientStatusBadge({ status }: { status: ClientStatus }) {
  const { t } = useI18n()
  const tone =
    status === 'active'
      ? 'border-success-300 bg-success-500/10 text-success-700 dark:border-success-500/25 dark:text-success-300'
      : status === 'blocked'
        ? 'border-warning-300 bg-warning-500/10 text-warning-700 dark:border-warning-500/25 dark:text-warning-300'
        : 'border-neutral-300 bg-neutral-500/10 text-neutral-700 dark:border-neutral-500/25 dark:text-neutral-300'

  return (
    <span className={`inline-flex rounded-full border px-2.5 py-1 text-xs font-semibold ${tone}`}>
      {t(`clients.status.${status}`)}
    </span>
  )
}
