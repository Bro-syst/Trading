import { projectApiError } from '@/core/api/errors/ApiError'

export type ApiErrorSupportDetails = {
  code: string | null
  requestId: string | null
}

export function readApiErrorSupportDetails(error: unknown): ApiErrorSupportDetails | null {
  const safeError = projectApiError(error)
  const code = safeError.code ?? null
  const requestId = safeError.requestId ?? null

  if (!code && !requestId) return null

  return {
    code,
    requestId,
  }
}
