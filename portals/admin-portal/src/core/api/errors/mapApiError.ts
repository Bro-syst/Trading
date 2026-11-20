import { isAxiosError } from 'axios'
import type { ApiError } from './ApiError'
import { readBackendErrorCode } from './readBackendErrorCode'
import { readSafeResponseMetadata } from './safeResponseMetadata'

export function mapApiError(error: unknown): ApiError {
  if (!isAxiosError(error)) {
    return { kind: 'unknown' }
  }

  const { status, requestId } = readSafeResponseMetadata(error.response)
  const code = readBackendErrorCode(error.response?.data)

  const safeFields = {
    ...(status === undefined ? {} : { status }),
    ...(code ? { code } : {}),
    ...(requestId ? { requestId } : {}),
  }

  if (!error.response) {
    if (error.code === 'ECONNABORTED') return { kind: 'timeout' }
    return { kind: 'network' }
  }

  if (status === 401) return { kind: 'unauthorized', ...safeFields }
  if (status === 403) return { kind: 'forbidden', ...safeFields }
  if (status === 404) return { kind: 'not_found', ...safeFields }
  if (status === 409) return { kind: 'conflict', ...safeFields }
  if (status === 423) return { kind: 'locked', ...safeFields }
  if (status !== undefined && status >= 500) return { kind: 'server', ...safeFields }
  if (status === 422 || status === 400) return { kind: 'validation', ...safeFields }

  return { kind: 'unknown', ...safeFields }
}
