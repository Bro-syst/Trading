import { AxiosHeaders } from 'axios'
import type { AxiosInstance } from 'axios'
import { env } from '@/core/config/env'
import { readPreferredLocale } from '@/core/i18n/preferredLocale'

function createRequestId() {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID()
  }
  throw new Error('Secure request ID generation is unavailable.')
}

const canonicalRequestId = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/

export function setupRequestMetadataInterceptor(apiClient: AxiosInstance) {
  apiClient.interceptors.request.use((config) => {
    const headers = config.headers instanceof AxiosHeaders ? config.headers : new AxiosHeaders(config.headers)

    const suppliedRequestId = headers.get('X-Request-ID')
    if (typeof suppliedRequestId !== 'string' || !canonicalRequestId.test(suppliedRequestId)) {
      headers.set('X-Request-ID', createRequestId())
    }

    headers.set('X-Locale', readPreferredLocale())
    headers.set('X-App-Version', env.appVersion)
    config.headers = headers

    return config
  })
}
