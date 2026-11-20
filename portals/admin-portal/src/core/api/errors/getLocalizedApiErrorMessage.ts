import { projectApiError, readApiErrorKind } from '@/core/api/errors/ApiError'

type Translate = (key: string) => string

function translateIfExists(t: Translate, key: string) {
  const message = t(key)
  return message === key ? null : message
}

export function getLocalizedApiErrorMessage(error: unknown, t: Translate, fallback: string) {
  const safeError = projectApiError(error)
  const code = safeError.code
  if (code) {
    const message = translateIfExists(t, `errors.backend.${code}`)
    if (message) return message
  }

  const kind = error && typeof error === 'object'
    ? readApiErrorKind((error as { kind?: unknown }).kind)
    : undefined
  if (kind) {
    const message = translateIfExists(t, `errors.kind.${kind}`)
    if (message) return message
  }

  return fallback
}
