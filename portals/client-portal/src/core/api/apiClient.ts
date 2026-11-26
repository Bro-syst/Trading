import axios, { AxiosHeaders, type AxiosInstance } from 'axios'
import { emitUnauthorized, getCsrfCookieName } from '@/core/auth/authRuntime'
import { env } from '@/core/config/env'
import { preferences } from '@/core/preferences'
import { isLegacyBackendCode, mapApiError } from './errors'

declare module 'axios' {
  interface AxiosRequestConfig {
    skipAuthRefresh?: boolean
    _retry?: boolean
  }
}

const PREFIX = '/api/client/v1'
const REFRESH = `${PREFIX}/auth/refresh`
const authOperations = [
  `${PREFIX}/auth/login`,
  REFRESH,
  `${PREFIX}/auth/logout`,
  `${PREFIX}/auth/logout-all`,
  `${PREFIX}/auth/totp/verify`,
  `${PREFIX}/auth/password-setup/confirm`,
  `${PREFIX}/auth/password-reset/request`,
  `${PREFIX}/auth/password-reset/confirm`,
]
const publicAuthOperations = [
  `${PREFIX}/auth/login`,
  `${PREFIX}/auth/totp/verify`,
  `${PREFIX}/auth/password-setup/confirm`,
  `${PREFIX}/auth/password-reset/request`,
  `${PREFIX}/auth/password-reset/confirm`,
]
const safeMethods = new Set(['get', 'head', 'options'])
const canonicalRequestId = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/

function createRequestId() {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID()
  }
  throw new Error('Secure request ID generation is unavailable.')
}

export function setupRequestMetadataInterceptor(client: AxiosInstance) {
  client.interceptors.request.use((config) => {
    const headers = AxiosHeaders.from(config.headers)
    const suppliedRequestId = headers.get('X-Request-ID')
    if (typeof suppliedRequestId !== 'string' || !canonicalRequestId.test(suppliedRequestId)) {
      headers.set('X-Request-ID', createRequestId())
    }
    headers.set('X-Locale', preferences.getLocale())
    headers.set('X-App-Version', env.appVersion)
    config.headers = headers
    return config
  })
}

function readCookie(name: string) {
  if (!name) return ''
  const prefix = `${name}=`
  const found = document.cookie
    .split(';')
    .map((part) => part.trim())
    .find((part) => part.startsWith(prefix))
  return found ? decodeURIComponent(found.slice(prefix.length)) : ''
}

function isAuthOperation(url: string) {
  return authOperations.some((path) => url.includes(path))
}

function isPublicAuthOperation(url: string) {
  return publicAuthOperations.some((path) => url.includes(path))
}

export function setupCsrfInterceptor(client: AxiosInstance) {
  client.interceptors.request.use((config) => {
    const method = String(config.method ?? 'get').toLowerCase()
    const url = String(config.url ?? '')
    if (safeMethods.has(method) || !url.includes(PREFIX)) return config
    const token = readCookie(getCsrfCookieName())
    if (!token) return config
    const headers = AxiosHeaders.from(config.headers)
    headers.set('X-CSRF-Token', token)
    config.headers = headers
    return config
  })
}

export function setupAuthInterceptor(client: AxiosInstance) {
  let refreshPromise: Promise<void> | null = null
  const refresh = () => {
    if (!refreshPromise) {
      refreshPromise = client
        .post(REFRESH, {}, { skipAuthRefresh: true })
        .then(() => undefined)
        .finally(() => {
          refreshPromise = null
        })
    }
    return refreshPromise
  }
  client.interceptors.response.use(
    (response) => response,
    async (error) => {
      const status = error?.response?.status
      const config = error?.config ?? {}
      const url = String(config.url ?? '')
      if (status === 401 && !config.skipAuthRefresh && !config._retry && !isAuthOperation(url)) {
        config._retry = true
        try {
          await refresh()
        } catch {
          emitUnauthorized()
          return Promise.reject(error)
        }
        return client(config)
      }
      if (status === 401 && url !== REFRESH && !isPublicAuthOperation(url)) emitUnauthorized()
      return Promise.reject(error)
    },
  )
}

// JSON.parse accepts duplicate names; reject them before treating an envelope as authoritative.
function uniqueEnvelopeKeys(raw: string) {
  const keys = new Set<string>()
  let depth = 0
  let inString = false
  let escaped = false
  let keyStart = -1
  let expectingKey = false
  for (let i = 0; i < raw.length; i += 1) {
    const ch = raw[i]
    if (inString) {
      if (escaped) escaped = false
      else if (ch === '\\') escaped = true
      else if (ch === '"') {
        inString = false
        if (keyStart >= 0) {
          const key = JSON.parse(raw.slice(keyStart, i + 1)) as string
          if (keys.has(key)) return false
          keys.add(key)
          keyStart = -1
          expectingKey = false
        }
      }
    } else if (ch === '"') {
      inString = true
      if (depth === 1 && expectingKey) keyStart = i
    } else if (ch === '{' || ch === '[') {
      depth += 1
      if (depth === 1 && ch === '{') expectingKey = true
    } else if (ch === '}' || ch === ']') depth -= 1
    else if (ch === ',' && depth === 1) expectingKey = true
  }
  return true
}

// Axios returns error envelopes as Blob for archive downloads. Decode only a small JSON
// error from this endpoint; raw messages never leave the transport interceptor.
async function decodeArchiveDownloadError(error: unknown) {
  if (!axios.isAxiosError(error) || !error.response || !error.config) return
  const path = String(error.config.url ?? '')
  if (
    String(error.config.method ?? '').toLowerCase() !== 'get' ||
    !/\/api\/client\/v1\/trading\/telegram\/messages\/[0-9a-f-]+\/files\/[0-9a-f-]+(?:[?#]|$)/i.test(path)
  )
    return
  const body = error.response.data
  if (!(body instanceof Blob) || body.size === 0 || body.size > 65536) return
  const header = AxiosHeaders.from(error.response.headers as AxiosHeaders).get('content-type')
  const isJson = (value: string) => /^application\/json(?:\s*;|\s*$)/i.test(value)
  if ((typeof header === 'string' && !isJson(header)) || (body.type && !isJson(body.type)) || (!header && !body.type))
    return
  try {
    const raw =
      typeof body.text === 'function'
        ? await body.text()
        : await new Promise<string>((resolve, reject) => {
            const reader = new FileReader()
            reader.onload = () =>
              typeof reader.result === 'string' ? resolve(reader.result) : reject(new Error('Invalid blob'))
            reader.onerror = () => reject(new Error('Invalid blob'))
            reader.readAsText(body)
          })
    const parsed: unknown = JSON.parse(raw)
    if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed) || !uniqueEnvelopeKeys(raw)) return
    const obj = parsed as Record<string, unknown>
    if (isLegacyBackendCode(obj.code)) {
      error.response.data = { code: obj.code }
      return
    }
    if (
      Object.keys(obj).some((key) => !['code', 'message', 'request_id'].includes(key)) ||
      typeof obj.code !== 'string' ||
      typeof obj.message !== 'string'
    )
      return
    error.response.data = {
      code: obj.code,
      message: '',
      ...(typeof obj.request_id === 'string' ? { request_id: obj.request_id } : {}),
    }
  } catch {
    // Keep the Blob opaque: the normal mapper will return a safe general error.
  }
}
export function setupErrorInterceptor(client: AxiosInstance) {
  client.interceptors.response.use(
    (response) => response,
    async (error) => {
      await decodeArchiveDownloadError(error)
      return Promise.reject(mapApiError(error))
    },
  )
}

export function createApiClient() {
  const client = axios.create({
    baseURL: env.apiBaseUrl,
    timeout: env.apiTimeoutMs,
    withCredentials: true,
    headers: { 'x-client-app': 'otc-client-portal' },
  })
  setupRequestMetadataInterceptor(client)
  setupCsrfInterceptor(client)
  setupAuthInterceptor(client)
  setupErrorInterceptor(client)
  return client
}

export const apiClient = createApiClient()
