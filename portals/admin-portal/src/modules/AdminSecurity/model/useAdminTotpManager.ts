import { useCallback, useEffect, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { projectApiError } from '@/core/api/errors/ApiError'
import { useI18n } from '@/core/i18n/useI18n'
import {
  beginAdminTotpEnrollment,
  confirmAdminTotpEnrollment,
  disableAdminTotp,
  getAdminTotpState,
  isAdminAccountLockedError,
  readApiErrorMessage,
  type AdminTotpEnrollment,
  type AdminTotpState,
} from '@/modules/AdminSecurity/api/adminSecurityApi'

type TotpPanelStatus = 'loading' | 'ready' | 'error'
type TotpPendingAction = 'enrollment' | 'confirm' | 'disable' | null

function isValidationLikeError(error: unknown) {
  if (!error || typeof error !== 'object') return false
  const payload = error as { kind?: string }
  return payload.kind === 'validation'
}

export function useAdminTotpManager() {
  const { t } = useI18n()
  const queryClient = useQueryClient()
  const [status, setStatus] = useState<TotpPanelStatus>('loading')
  const [totp, setTotp] = useState<AdminTotpState | null>(null)
  const [enrollment, setEnrollment] = useState<AdminTotpEnrollment | null>(null)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [loadErrorCause, setLoadErrorCause] = useState<unknown>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [actionError, setActionError] = useState<string | null>(null)
  const [actionErrorCause, setActionErrorCause] = useState<unknown>(null)
  const [pendingAction, setPendingAction] = useState<TotpPendingAction>(null)
  const totpQuery = useQuery({
    queryKey: ['admin-auth', 'totp'],
    queryFn: async ({ signal }) => {
      try {
        return await getAdminTotpState(signal)
      } catch (nextError) {
        throw projectApiError(nextError)
      }
    },
  })
  const {
    data: serverTotp,
    error: serverTotpError,
    refetch: refetchTotp,
  } = totpQuery

  const applyTotpState = useCallback((nextTotp: AdminTotpState, nextEnrollment?: AdminTotpEnrollment | null) => {
    setTotp(nextTotp)
    setEnrollment((currentEnrollment) => {
      if (nextTotp.enabled || !nextTotp.pendingEnrollment) return null
      return nextEnrollment === undefined ? currentEnrollment : nextEnrollment
    })
  }, [])

  const clearFeedback = useCallback(() => {
    setNotice(null)
    setActionError(null)
    setActionErrorCause(null)
  }, [])

  const syncFromServer = useCallback(async () => {
    const result = await refetchTotp({ throwOnError: true })
    if (!result.data) throw projectApiError(result.error)
    const nextTotp = result.data
    applyTotpState(nextTotp)
    setStatus('ready')
    return nextTotp
  }, [applyTotpState, refetchTotp])

  const load = useCallback(async () => {
    setStatus('loading')
    setLoadError(null)
    setLoadErrorCause(null)

    await syncFromServer().catch((nextError) => {
      const safeError = projectApiError(nextError)
      if (isAdminAccountLockedError(safeError)) return
      setLoadError(readApiErrorMessage(safeError, t('settings.totp.load_error'), t))
      setLoadErrorCause(safeError)
      setStatus('error')
    })
  }, [syncFromServer, t])

  useEffect(() => {
    if (serverTotp) {
      applyTotpState(serverTotp)
      setStatus('ready')
      return
    }
    if (serverTotpError) {
      const safeError = projectApiError(serverTotpError)
      if (isAdminAccountLockedError(safeError)) return
      setLoadError(readApiErrorMessage(safeError, t('settings.totp.load_error'), t))
      setLoadErrorCause(safeError)
      setStatus('error')
    }
  }, [applyTotpState, serverTotp, serverTotpError, t])

  const beginEnrollment = useCallback(async () => {
    setPendingAction('enrollment')
    clearFeedback()

    try {
      const result = await beginAdminTotpEnrollment()
      applyTotpState(result.totp, result.enrollment)
      queryClient.setQueryData(['admin-auth', 'totp'], result.totp)
      setStatus('ready')
      setNotice(t('settings.totp.notice_enrollment_started'))
    } catch (nextError) {
      const safeError = projectApiError(nextError)
      if (isAdminAccountLockedError(safeError)) return

      if (isValidationLikeError(safeError)) {
        setEnrollment(null)
        try {
          await syncFromServer()
        } catch {
          return
        }
      }

      setActionError(readApiErrorMessage(safeError, t('settings.totp.enrollment_error'), t))
      setActionErrorCause(safeError)
    } finally {
      setPendingAction(null)
    }
  }, [applyTotpState, clearFeedback, queryClient, syncFromServer, t])

  const confirmEnrollment = useCallback(
    async (code: string) => {
      setPendingAction('confirm')
      clearFeedback()

      try {
        if (!enrollment?.enrollmentId) {
          throw new Error(t('settings.totp.confirm_error'))
        }

        const result = await confirmAdminTotpEnrollment(enrollment.enrollmentId, code)
        applyTotpState(result.totp, null)
        queryClient.setQueryData(['admin-auth', 'totp'], result.totp)
        setStatus('ready')
        setNotice(t('settings.totp.notice_confirmed'))
      } catch (nextError) {
        const safeError = projectApiError(nextError)
        if (isAdminAccountLockedError(safeError)) return

        setActionError(readApiErrorMessage(safeError, t('settings.totp.confirm_error'), t))
        setActionErrorCause(safeError)
      } finally {
        setPendingAction(null)
      }
    },
    [applyTotpState, clearFeedback, enrollment?.enrollmentId, queryClient, t],
  )

  const disableTotp = useCallback(
    async (code: string) => {
      setPendingAction('disable')
      clearFeedback()

      try {
        const result = await disableAdminTotp(code)
        applyTotpState(result.totp, null)
        queryClient.setQueryData(['admin-auth', 'totp'], result.totp)
        setStatus('ready')
        setNotice(t('settings.totp.notice_disabled'))
      } catch (nextError) {
        const safeError = projectApiError(nextError)
        if (isAdminAccountLockedError(safeError)) return

        setActionError(readApiErrorMessage(safeError, t('settings.totp.disable_error'), t))
        setActionErrorCause(safeError)
      } finally {
        setPendingAction(null)
      }
    },
    [applyTotpState, clearFeedback, queryClient, t],
  )

  return {
    status,
    totp,
    enrollment,
    loadError,
    loadErrorCause,
    notice,
    actionError,
    actionErrorCause,
    pendingAction,
    reload: load,
    beginEnrollment,
    confirmEnrollment,
    disableTotp,
  }
}
