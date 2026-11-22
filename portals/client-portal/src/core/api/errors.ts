import { isAxiosError } from 'axios'

export type ApiErrorKind =
  | 'network'
  | 'timeout'
  | 'unauthorized'
  | 'forbidden'
  | 'not_found'
  | 'conflict'
  | 'locked'
  | 'validation'
  | 'server'
  | 'unknown'

const backendCodes = [
  'invalid_credentials',
  'client_account_inactive',
  'client_user_inactive',
  'client_login_temporarily_locked',
  'client_login_challenge_invalid',
  'client_login_challenge_expired',
  'client_login_challenge_consumed',
  'client_login_challenge_attempts_exceeded',
  'totp_code_invalid',
  'totp_enrollment_invalid',
  'client_session_missing',
  'client_access_token_invalid',
  'client_refresh_missing',
  'client_refresh_invalid',
  'client_refresh_reuse_detected',
  'client_session_invalid',
  'client_session_expired',
  'client_session_not_found',
  'client_current_session_revoke_forbidden',
  'client_password_token_invalid',
  'client_password_token_expired',
  'client_password_token_already_consumed',
  'client_public_origin_forbidden',
  'csrf_failed',
  'password_policy_failed',
  'validation_error',
  'deal_validation',
  'deal_not_found',
  'deal_stale',
  'deal_transition_invalid',
  'deal_inactive_confirmation',
  'deal_operation_conflict',
  'deal_executor_hidden',
  'deal_file_unavailable',
  'deal_file_too_large',
  'deal_unavailable',
  'deal_internal',
] as const

const localCodes = ['api_response_contract_invalid'] as const
export type ApiErrorCode = (typeof backendCodes)[number] | (typeof localCodes)[number]
export type ApiError = { kind: ApiErrorKind; status?: number; code?: ApiErrorCode; requestId?: string }

const codeSet = new Set<string>([...backendCodes, ...localCodes])
const kindSet = new Set<string>([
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
const requestIdPattern = /^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$/

function readStatus(value: unknown) {
  return typeof value === 'number' && Number.isFinite(value) && Number.isInteger(value) && value >= 100 && value <= 599
    ? value
    : undefined
}

function readCode(value: unknown) {
  return typeof value === 'string' && codeSet.has(value) ? (value as ApiErrorCode) : undefined
}

function readRequestId(value: unknown) {
  if (typeof value !== 'string') return undefined
  const normalized = value.trim()
  return requestIdPattern.test(normalized) ? normalized : undefined
}

function safeMetadata(response: unknown) {
  if (!response || typeof response !== 'object') return {}
  const source = response as { status?: unknown; headers?: unknown }
  const status = readStatus(source.status)
  const headers = source.headers as { get?: (name: string) => unknown; [key: string]: unknown } | undefined
  const rawRequestId = typeof headers?.get === 'function' ? headers.get('x-request-id') : headers?.['x-request-id']
  const requestId = readRequestId(rawRequestId)
  return { ...(status === undefined ? {} : { status }), ...(requestId ? { requestId } : {}) }
}

export function projectApiError(error: unknown): ApiError {
  if (!error || typeof error !== 'object') return { kind: 'unknown' }
  const source = error as Record<string, unknown>
  const kind = typeof source.kind === 'string' && kindSet.has(source.kind) ? (source.kind as ApiErrorKind) : 'unknown'
  const status = readStatus(source.status)
  const code = readCode(source.code)
  const requestId = readRequestId(source.requestId)
  return {
    kind,
    ...(status === undefined ? {} : { status }),
    ...(code ? { code } : {}),
    ...(requestId ? { requestId } : {}),
  }
}

export function mapApiError(error: unknown): ApiError {
  if (!isAxiosError(error)) return projectApiError(error)
  if (!error.response) return { kind: error.code === 'ECONNABORTED' ? 'timeout' : 'network' }
  const metadata = safeMetadata(error.response)
  const payload = error.response.data as { code?: unknown } | undefined
  const code = readCode(payload?.code)
  const safe = { ...metadata, ...(code ? { code } : {}) }
  const status = readStatus(error.response.status)
  if (status === 401) return { kind: 'unauthorized', ...safe }
  if (status === 403) return { kind: 'forbidden', ...safe }
  if (status === 404) return { kind: 'not_found', ...safe }
  if (status === 409) return { kind: 'conflict', ...safe }
  if (status === 423) return { kind: 'locked', ...safe }
  if (status === 400 || status === 413 || status === 422) return { kind: 'validation', ...safe }
  if (status !== undefined && status >= 500) return { kind: 'server', ...safe }
  return { kind: 'unknown', ...safe }
}

export function decodeApiResponse<T, R>(
  response: { data: T; status?: unknown; headers?: unknown },
  decoder: (data: T) => R,
): R {
  try {
    return decoder(response.data)
  } catch {
    throw { kind: 'unknown', ...safeMetadata(response), code: 'api_response_contract_invalid' } satisfies ApiError
  }
}

export function safeErrorMessage(
  error: unknown,
  context: 'login' | 'password' | 'general' = 'general',
  translate?: (key: import('@/core/i18n/i18nContext').MessageKey) => string,
) {
  const safe = projectApiError(error)
  const key =
    safe.status === 413
      ? 'error_too_large'
      : context === 'password' && safe.code === 'client_password_token_already_consumed'
        ? 'error_password_used'
        : context === 'password' &&
            (safe.code === 'client_password_token_expired' || safe.code === 'client_password_token_invalid')
          ? 'error_password_invalid'
          : context === 'login' || safe.code === 'totp_code_invalid'
            ? 'error_login'
            : safe.kind === 'network' || safe.kind === 'timeout'
              ? 'error_network'
              : safe.kind === 'forbidden'
                ? 'error_forbidden'
                : safe.kind === 'not_found'
                  ? 'error_not_found'
                  : safe.kind === 'conflict'
                    ? 'error_conflict'
                    : safe.kind === 'locked'
                      ? 'error_locked'
                      : 'error_general'
  const fallback: Record<typeof key, string> = {
    error_password_used: 'This password link was already used.',
    error_password_invalid: 'This password link is invalid or expired.',
    error_login: 'The credentials or code could not be accepted.',
    error_network: 'The service could not be reached. Try again.',
    error_forbidden: 'This action is not allowed.',
    error_not_found: 'The requested item was not found.',
    error_conflict: 'The request conflicts with the current state.',
    error_locked: 'Access is temporarily unavailable. Try again later.',
    error_general: 'The request could not be completed safely. Try again.',
    error_too_large: 'The upload exceeds the size limit.',
  }
  return translate ? translate(key) : fallback[key]
}
