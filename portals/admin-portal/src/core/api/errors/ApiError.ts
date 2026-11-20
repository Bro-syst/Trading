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

export const APPROVED_BACKEND_API_ERROR_CODES = [
  'invalid_request',
  'authentication_failed',
  'csrf_failed',
  'permission_denied',
  'refresh_reuse_detected',
  'account_locked',
  'validation_failed',
  'validation_error',
  'invalid_credentials',
  'account_inactive',
  'unsupported_portal_contour',
  'admin_session_missing',
  'admin_access_token_invalid',
  'admin_account_inactive',
  'admin_auth_account_inactive',
  'admin_auth_account_not_found',
  'admin_public_origin_forbidden',
  'admin_session_invalid',
  'admin_session_expired',
  'admin_refresh_missing',
  'admin_refresh_invalid',
  'admin_refresh_reuse_detected',
  'admin_session_not_found',
  'admin_current_session_revoke_forbidden',
  'admin_not_found',
  'admin_email_exists',
  'admin_self_action_forbidden',
  'admin_password_token_invalid',
  'admin_password_token_expired',
  'admin_password_token_already_consumed',
  'admin_login_challenge_invalid',
  'admin_login_challenge_expired',
  'admin_login_challenge_attempts_exceeded',
  'admin_login_challenge_consumed',
  'admin_totp_code_invalid',
  'totp_code_invalid',
  'totp_enrollment_invalid',
  'idempotency_key_required',
  'idempotency_key_conflict',
  'client_account_not_found',
  'client_user_not_found',
  'client_user_email_exists',
  'client_account_inactive',
  'client_invalid_role',
  'client_invalid_status_transition',
  'password_policy_failed',
] as const

export const LOCAL_API_ERROR_CODES = [
  'api_response_contract_invalid',
  'client_page_protocol_mismatch',
] as const

export const APPROVED_API_ERROR_CODES = [
  ...APPROVED_BACKEND_API_ERROR_CODES,
  ...LOCAL_API_ERROR_CODES,
] as const

export type ApprovedBackendApiErrorCode = (typeof APPROVED_BACKEND_API_ERROR_CODES)[number]
export type LocalApiErrorCode = (typeof LOCAL_API_ERROR_CODES)[number]
export type ApprovedApiErrorCode = (typeof APPROVED_API_ERROR_CODES)[number]

const approvedCodeSet = new Set<string>(APPROVED_API_ERROR_CODES)
const approvedBackendCodeSet = new Set<string>(APPROVED_BACKEND_API_ERROR_CODES)
const apiErrorKindSet = new Set<string>([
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

export type ApiError = {
  kind: ApiErrorKind
  status?: number
  code?: ApprovedApiErrorCode
  requestId?: string
}

export function readApprovedApiErrorCode(value: unknown): ApprovedApiErrorCode | undefined {
  return typeof value === 'string' && approvedCodeSet.has(value)
    ? value as ApprovedApiErrorCode
    : undefined
}

export function readApprovedBackendApiErrorCode(value: unknown): ApprovedBackendApiErrorCode | undefined {
  return typeof value === 'string' && approvedBackendCodeSet.has(value)
    ? value as ApprovedBackendApiErrorCode
    : undefined
}

export function readValidatedApiRequestId(value: unknown): string | undefined {
  if (typeof value !== 'string') return undefined
  const normalized = value.trim()
  return requestIdPattern.test(normalized) ? normalized : undefined
}

export function readApiErrorKind(value: unknown): ApiErrorKind | undefined {
  return typeof value === 'string' && apiErrorKindSet.has(value)
    ? value as ApiErrorKind
    : undefined
}

export function readValidHttpStatus(value: unknown): number | undefined {
  return typeof value === 'number' && Number.isFinite(value) && Number.isInteger(value) && value >= 100 && value <= 599
    ? value
    : undefined
}

export function projectApiError(error: unknown): ApiError {
  if (!error || typeof error !== 'object') return { kind: 'unknown' }
  const payload = error as Record<string, unknown>
  const kind = readApiErrorKind(payload.kind) ?? 'unknown'
  const status = readValidHttpStatus(payload.status)
  const code = readApprovedApiErrorCode(payload.code)
  const requestId = readValidatedApiRequestId(payload.requestId)
  return {
    kind,
    ...(status === undefined ? {} : { status }),
    ...(code === undefined ? {} : { code }),
    ...(requestId === undefined ? {} : { requestId }),
  }
}
