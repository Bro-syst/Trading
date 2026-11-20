import { readValidatedApiRequestId, readValidHttpStatus } from '@/core/api/errors/ApiError'

type SafeResponseLike = {
  status?: unknown
  headers?: unknown
}

function readHeaderValue(headers: unknown, name: string) {
  if (!headers || typeof headers !== 'object') return undefined

  if ('get' in headers && typeof headers.get === 'function') {
    return headers.get(name)
  }

  const normalizedName = name.toLowerCase()
  for (const [headerName, headerValue] of Object.entries(headers as Record<string, unknown>)) {
    if (headerName.toLowerCase() === normalizedName) return headerValue
  }
  return undefined
}

export function readSafeResponseMetadata(response: SafeResponseLike | null | undefined) {
  const status = readValidHttpStatus(response?.status)
  const requestId = readValidatedApiRequestId(readHeaderValue(response?.headers, 'x-request-id'))
  return {
    ...(status === undefined ? {} : { status }),
    ...(requestId === undefined ? {} : { requestId }),
  }
}
