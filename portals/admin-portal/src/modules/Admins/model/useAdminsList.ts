import { useQuery } from '@tanstack/react-query'
import { useI18n } from '@/core/i18n/useI18n'
import { projectApiError } from '@/core/api/errors/ApiError'
import { listAdmins, readApiErrorMessage, type AdminListItem } from '@/modules/Admins/api/adminsApi'

export function useAdminsList() {
  const { t } = useI18n()
  const query = useQuery({
    queryKey: ['admin-users', 'list'],
    queryFn: async ({ signal }) => {
      try {
        return await listAdmins(signal)
      } catch (error) {
        throw projectApiError(error)
      }
    },
  })
  const safeError = query.error ? projectApiError(query.error) : null

  return {
    admins: query.data ?? ([] as AdminListItem[]),
    error: safeError
      ? readApiErrorMessage(safeError, t('admins.list.load_error'), t)
      : null,
    errorDetails: safeError,
    status: query.isPending || query.isFetching
      ? 'loading' as const
      : query.isError
        ? 'error' as const
        : 'ready' as const,
    reload: async () => { await query.refetch() },
  }
}
