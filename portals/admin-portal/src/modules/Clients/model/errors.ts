import { projectApiError, type ApiError, type ApiErrorKind } from '@/core/api/errors/ApiError'
import { mapApiError } from '@/core/api/errors/mapApiError'

const apiErrorKinds = new Set<ApiErrorKind>([
  'network',
  'timeout',
  'unauthorized',
  'forbidden',
  'not_found',
  'conflict',
  'locked',
  'validation',
  'server',
  'unknown',
])

function isApiErrorKind(value: unknown): value is ApiErrorKind {
  return typeof value === 'string' && apiErrorKinds.has(value as ApiErrorKind)
}

function readMappedError(error: unknown): ApiError {
  if (error && typeof error === 'object' && isApiErrorKind((error as { kind?: unknown }).kind)) {
    return projectApiError(error)
  }
  return mapApiError(error)
}

export function toSafeClientError(error: unknown): ApiError {
  return readMappedError(error)
}

export function isAmbiguousClientTransportError(error: unknown) {
  const kind = readMappedError(error).kind
  return kind === 'network' || kind === 'timeout'
}
