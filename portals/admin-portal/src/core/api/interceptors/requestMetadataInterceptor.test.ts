import type { AxiosInstance } from 'axios'
import { AxiosHeaders } from 'axios'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { setupRequestMetadataInterceptor } from '@/core/api/interceptors/requestMetadataInterceptor'
import { getStorageKey } from '@/shared/storage/storageKeys'

type RequestHandler = (config: { headers?: AxiosHeaders | Record<string, string> }) => {
  headers?: AxiosHeaders | Record<string, string>
}

function createApiClientMock() {
  let requestHandler: RequestHandler | null = null

  const client = {
    interceptors: {
      request: {
        use: (onFulfilled: RequestHandler) => {
          requestHandler = onFulfilled
          return 0
        },
      },
    },
  } as unknown as AxiosInstance

  return {
    client,
    apply(config: { headers?: AxiosHeaders | Record<string, string> } = {}) {
      if (!requestHandler) throw new Error('Interceptor is not initialized')
      return requestHandler(config)
    },
  }
}

describe('setupRequestMetadataInterceptor', () => {
  beforeEach(() => {
    window.localStorage.clear()
  })

  it('adds bounded locale, application-version and request-id headers', () => {
    const randomUuidSpy = vi
      .spyOn(crypto, 'randomUUID')
      .mockReturnValue('00000000-0000-4000-8000-000000000001')
    window.localStorage.setItem(getStorageKey('locale_v1'), 'es')

    try {
      const { client, apply } = createApiClientMock()
      setupRequestMetadataInterceptor(client)

      const result = apply({ headers: {} })
      const headers = result.headers instanceof AxiosHeaders ? result.headers : new AxiosHeaders(result.headers)

      expect(headers.get('X-Locale')).toBe('es')
      expect(headers.get('X-App-Version')).toBe('web-1.0.0')
      expect(headers.get('X-Request-ID')).toBe('00000000-0000-4000-8000-000000000001')
    } finally {
      randomUuidSpy.mockRestore()
    }
  })

  it('preserves existing x-request-id header', () => {
    const { client, apply } = createApiClientMock()
    setupRequestMetadataInterceptor(client)

    const result = apply({
      headers: new AxiosHeaders({
        'X-Request-ID': '00000000-0000-4000-8000-000000000002',
      }),
    })
    const headers = result.headers instanceof AxiosHeaders ? result.headers : new AxiosHeaders(result.headers)

    expect(headers.get('X-Request-ID')).toBe('00000000-0000-4000-8000-000000000002')
  })

  it('replaces an attacker-controlled non-canonical request id', () => {
    const randomUuidSpy = vi
      .spyOn(crypto, 'randomUUID')
      .mockReturnValue('00000000-0000-4000-8000-000000000003')

    try {
      const { client, apply } = createApiClientMock()
      setupRequestMetadataInterceptor(client)
      const result = apply({
        headers: new AxiosHeaders({
          'X-Request-ID': 'attacker-input\r\nX-Forged: value',
        }),
      })
      const headers = result.headers instanceof AxiosHeaders
        ? result.headers
        : new AxiosHeaders(result.headers)

      expect(headers.get('X-Request-ID')).toBe('00000000-0000-4000-8000-000000000003')
      expect(JSON.stringify(headers.toJSON())).not.toContain('attacker-input')
    } finally {
      randomUuidSpy.mockRestore()
    }
  })

  it('fails closed when secure request-id generation is unavailable', () => {
    const { client, apply } = createApiClientMock()
    setupRequestMetadataInterceptor(client)
    vi.stubGlobal('crypto', {})

    try {
      expect(() => apply({ headers: {} })).toThrow('Secure request ID generation is unavailable.')
    } finally {
      vi.unstubAllGlobals()
    }
  })
})
