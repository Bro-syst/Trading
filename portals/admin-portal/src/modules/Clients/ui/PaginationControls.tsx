import { useI18n } from '@/core/i18n/useI18n'
import {
  getClientPageRange,
  hasNextClientPage,
} from '@/modules/Clients/model/pagination'
import { CLIENT_PAGE_SIZE } from '@/modules/Clients/model/types'

type PaginationControlsProps = {
  offset: number
  itemCount: number
  total: number
  disabled: boolean
  onOffsetChange: (offset: number) => void
}

export function PaginationControls({
  offset,
  itemCount,
  total,
  disabled,
  onOffsetChange,
}: PaginationControlsProps) {
  const { t } = useI18n()
  const range = getClientPageRange(offset, itemCount, total)
  const hasPrevious = offset > 0
  const hasNext = hasNextClientPage(offset, itemCount, total)

  return (
    <nav aria-label={t('clients.pagination.label')} className="flex flex-wrap items-center justify-between gap-3">
      <span className="text-sm text-[var(--text-muted)]">
        {t('clients.pagination.range')
          .replace('{first}', String(range.first))
          .replace('{last}', String(range.last))
          .replace('{total}', String(total))}
      </span>
      <div className="flex gap-2">
        <button
          type="button"
          disabled={disabled || !hasPrevious}
          onClick={() => onOffsetChange(Math.max(0, offset - CLIENT_PAGE_SIZE))}
          className="rounded-xl border border-[var(--border)] px-4 py-2 text-sm font-semibold text-[var(--text)] hover:bg-[var(--surface-muted)] disabled:cursor-not-allowed disabled:opacity-50"
        >
          {t('clients.pagination.previous')}
        </button>
        <button
          type="button"
          disabled={disabled || !hasNext}
          onClick={() => onOffsetChange(offset + CLIENT_PAGE_SIZE)}
          className="rounded-xl border border-[var(--border)] px-4 py-2 text-sm font-semibold text-[var(--text)] hover:bg-[var(--surface-muted)] disabled:cursor-not-allowed disabled:opacity-50"
        >
          {t('clients.pagination.next')}
        </button>
      </div>
    </nav>
  )
}
