import axios, { AxiosHeaders, type AxiosInstance } from 'axios'
import { emitUnauthorized, getCsrfCookieName } from '@/core/auth/authRuntime'
import { env } from '@/core/config/env'
import { preferences } from '@/core/preferences'
import { mapApiError } from './errors'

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

export function setupErrorInterceptor(client: AxiosInstance) {
  client.interceptors.response.use(
    (response) => response,
    (error) => Promise.reject(mapApiError(error)),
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
