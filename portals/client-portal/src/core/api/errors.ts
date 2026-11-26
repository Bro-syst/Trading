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

const telegramCodes = {
  unauthorized: 401,
  forbidden: 403,
  csrf_invalid: 403,
  origin_invalid: 403,
  not_found: 404,
  operation_not_found: 404,
  archive_item_not_found: 404,
  idempotency_conflict: 409,
  revision_conflict: 409,
  binding_conflict: 409,
  name_conflict: 409,
  bot_mismatch: 409,
  snapshot_stale: 409,
  operation_blocked: 409,
  archive_collision: 409,
  file_not_available: 409,
  file_too_large: 413,
  request_too_large: 413,
  file_type_unsupported: 415,
  invalid_request: 422,
  invalid_cursor: 422,
  empty_message: 422,
  no_recipients: 422,
  invalid_file: 422,
  invalid_action: 422,
  invalid_bot_token: 422,
  caption_too_long: 422,
  operation_paused: 423,
  rate_limited: 429,
  internal_error: 500,
  collector_unavailable: 503,
  archive_unavailable: 503,
  telegram_unavailable: 503,
  storage_unavailable: 503,
} as const
const telegramCodeSet = new Set<string>(Object.keys(telegramCodes))
const canonicalUuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/

export function isLegacyBackendCode(value: unknown): value is (typeof backendCodes)[number] {
  return typeof value === 'string' && (backendCodes as readonly string[]).includes(value)
}

const localCodes = ['api_response_contract_invalid'] as const
export type ApiErrorCode = (typeof backendCodes)[number] | (typeof localCodes)[number] | keyof typeof telegramCodes
export type ApiError = { kind: ApiErrorKind; status?: number; code?: ApiErrorCode; requestId?: string }

const codeSet = new Set<string>([...backendCodes, ...localCodes, ...Object.keys(telegramCodes)])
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
  const candidate = readCode(source.code)
  const code =
    candidate && telegramCodeSet.has(candidate) && telegramCodes[candidate as keyof typeof telegramCodes] !== status
      ? undefined
      : candidate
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
  const payload = error.response.data as { code?: unknown; message?: unknown; request_id?: unknown } | undefined
  const candidate = readCode(payload?.code)
  const status = readStatus(error.response.status)
  const telegram = candidate && telegramCodeSet.has(candidate)
  const validEnvelope =
    typeof payload?.message === 'string' &&
    typeof payload?.request_id === 'string' &&
    canonicalUuid.test(payload.request_id)
  const code =
    telegram && (!validEnvelope || telegramCodes[candidate as keyof typeof telegramCodes] !== status)
      ? undefined
      : candidate
  const telegramRoute = String(error.config?.url ?? '').includes('/trading/telegram/')
  const bodyRequestId =
    telegramRoute && typeof payload?.request_id === 'string' && canonicalUuid.test(payload.request_id)
      ? payload.request_id
      : undefined
  const safe = {
    ...metadata,
    ...(!metadata.requestId && bodyRequestId ? { requestId: bodyRequestId } : {}),
    ...(code ? { code } : {}),
  }
  // Middleware auth envelopes retain their existing contract. Invalid Telegram
  // envelopes and unsupported pairs must not become actionable errors.
  const legacyCode = candidate && (backendCodes as readonly string[]).includes(candidate)
  if (telegramRoute && !legacyCode && !code && status !== 401)
    return { kind: 'unknown', ...(safe.requestId ? { requestId: safe.requestId } : {}) }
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
