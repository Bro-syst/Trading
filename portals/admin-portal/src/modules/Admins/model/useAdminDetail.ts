import { useQuery } from '@tanstack/react-query'
import { useI18n } from '@/core/i18n/useI18n'
import { projectApiError } from '@/core/api/errors/ApiError'
import { getAdmin, readApiErrorMessage, type AdminDetail } from '@/modules/Admins/api/adminsApi'

export function useAdminDetail(adminId: string | null) {
  const { t } = useI18n()
  const query = useQuery({
    queryKey: ['admin-users', 'detail', adminId],
    enabled: Boolean(adminId),
    queryFn: async ({ signal }) => {
      try {
        return await getAdmin(adminId as string, signal)
      } catch (error) {
        throw projectApiError(error)
      }
    },
  })
  const missingId = !adminId
  const safeError = query.error ? projectApiError(query.error) : null

  return {
    admin: query.data ?? (null as AdminDetail | null),
    error: missingId
      ? t('admins.detail.load_error')
      : safeError
        ? readApiErrorMessage(safeError, t('admins.detail.load_error'), t)
        : null,
    errorDetails: safeError,
    status: missingId
      ? 'error' as const
      : query.isPending || query.isFetching
        ? 'loading' as const
        : query.isError
          ? 'error' as const
          : 'ready' as const,
    reload: async () => { await query.refetch() },
  }
}
