import { useAuth } from '@/core/auth/useAuth'
import { DEALS_PATH } from '@/core/router/paths'
import { ProtectedLayout } from '@/core/router/ProtectedLayout'
import { hasAnyDocumentWork } from '@/modules/Trading/ui/DocumentUpload'
import { storageOwner } from '@/modules/Trading/model/storageKeys'

export function TradingProtectedLayout() {
  const { user } = useAuth()
  return (
    <ProtectedLayout
      navigationBlockReason={(path) =>
        path === DEALS_PATH && user && hasAnyDocumentWork(storageOwner(user.clientAccountId, user.userId))
          ? 'Завершите работу с выбранными файлами перед переходом к сделкам.'
          : null
      }
    />
  )
}
