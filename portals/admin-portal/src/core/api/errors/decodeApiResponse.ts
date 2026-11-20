import type { ApiError } from '@/core/api/errors/ApiError'
import { readSafeResponseMetadata } from '@/core/api/errors/safeResponseMetadata'

type DecodableResponse<TData> = {
  data: TData
  status?: unknown
  headers?: unknown
}

export function decodeApiResponse<TData, TResult>(
  response: DecodableResponse<TData>,
  decode: (data: TData) => TResult,
): TResult {
  try {
    return decode(response.data)
  } catch {
    const error: ApiError = {
      kind: 'unknown',
      ...readSafeResponseMetadata(response),
      code: 'api_response_contract_invalid',
    }
    throw error
  }
}
