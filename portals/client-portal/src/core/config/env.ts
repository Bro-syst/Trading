import { z } from 'zod'

type RawClientEnvironment = {
  apiBaseUrl?: unknown
  apiTimeoutMs?: unknown
  appVersion?: unknown
}

function parseApiBaseUrl(value: unknown, production: boolean) {
  const candidate = z.string().parse(value ?? '')
  if (!candidate) return ''
  if (/\s|\u007f/u.test(candidate)) {
    throw new Error('VITE_CLIENT_API_BASE_URL must be an absolute HTTP(S) origin or empty.')
  }

  let parsed: URL
  try {
    parsed = new URL(candidate)
  } catch {
    throw new Error('VITE_CLIENT_API_BASE_URL must be an absolute HTTP(S) origin or empty.')
  }
  if (
    !['http:', 'https:'].includes(parsed.protocol) ||
    parsed.username ||
    parsed.password ||
    parsed.search ||
    parsed.hash ||
    !['', '/'].includes(parsed.pathname)
  ) {
    throw new Error('VITE_CLIENT_API_BASE_URL must be an absolute HTTP(S) origin or empty.')
  }
  if (production && parsed.protocol !== 'https:') {
    throw new Error('VITE_CLIENT_API_BASE_URL must use HTTPS in production.')
  }
  return parsed.origin
}

export function parseClientEnvironment(raw: RawClientEnvironment, production: boolean) {
  const timeout = z
    .union([
      z.number(),
      z
        .string()
        .min(1)
        .refine((value) => !/[^0-9]/u.test(value))
        .transform(Number),
    ])
    .pipe(z.number().int().min(1_000).max(120_000))
    .parse(raw.apiTimeoutMs ?? '15000')
  const appVersion = z
    .string()
    .min(1)
    .max(64)
    .regex(/^[\x21-\x7e]+$/)
    .parse(raw.appVersion ?? 'client-web-1.0.0')
  return {
    apiBaseUrl: parseApiBaseUrl(raw.apiBaseUrl, production),
    apiTimeoutMs: timeout,
    appVersion,
  } as const
}

export const env = parseClientEnvironment(
  {
    apiBaseUrl: import.meta.env.VITE_CLIENT_API_BASE_URL,
    apiTimeoutMs: import.meta.env.VITE_CLIENT_API_TIMEOUT_MS,
    appVersion: import.meta.env.VITE_CLIENT_APP_VERSION,
  },
  import.meta.env.PROD,
)
