import axios, { AxiosError, AxiosHeaders, type AxiosRequestConfig } from 'axios'
import {
  setupAuthInterceptor,
  setupCsrfInterceptor,
  setupErrorInterceptor,
  setupRequestMetadataInterceptor,
} from './apiClient'
import { clearAuthRuntime, setCsrfCookieName, subscribeUnauthorized } from '@/core/auth/authRuntime'
import { preferences } from '@/core/preferences'

function response(config: AxiosRequestConfig, data: unknown = {}) {
  return {
    data,
    status: 200,
    statusText: 'OK',
    headers: {},
    config: { ...config, headers: AxiosHeaders.from(config.headers as AxiosHeaders) },
  }
}

function rejected401(config: AxiosRequestConfig) {
  const normalized = { ...config, headers: AxiosHeaders.from(config.headers as AxiosHeaders) }
  return Promise.reject(
    new AxiosError('raw transport', 'ERR_BAD_RESPONSE', normalized, null, {
      data: { code: 'client_access_token_invalid', message: 'raw backend text' },
      status: 401,
      statusText: 'Unauthorized',
      headers: {},
      config: normalized,
    }),
  )
}

describe('client CSRF and auth interceptors', () => {
  beforeEach(() => clearAuthRuntime())

  test('uses the runtime server CSRF cookie name and exact client namespace only', async () => {
    document.cookie = 'non_default_client_csrf=token-123; path=/'
    setCsrfCookieName('non_default_client_csrf')
    const seen: AxiosRequestConfig[] = []
    const client = axios.create({
      adapter: async (config) => {
        seen.push(config)
        return response(config)
      },
    })
    setupCsrfInterceptor(client)
    await client.post('/api/client/v1/auth/logout', {})
    await client.get('/api/client/v1/auth/sessions')
    await client.post('/outside', {})

    expect(AxiosHeaders.from(seen[0]?.headers as AxiosHeaders).get('X-CSRF-Token')).toBe('token-123')
    expect(AxiosHeaders.from(seen[1]?.headers as AxiosHeaders).has('X-CSRF-Token')).toBe(false)
    expect(AxiosHeaders.from(seen[2]?.headers as AxiosHeaders).has('X-CSRF-Token')).toBe(false)
  })

  test('omits CSRF when runtime name/cookie is unavailable and handles a plain header object', async () => {
    const seen: AxiosRequestConfig[] = []
    const client = axios.create({
      adapter: async (config) => {
        seen.push(config)
        return response(config)
      },
    })
    setupCsrfInterceptor(client)
    await client.post('/api/client/v1/auth/logout', {}, { headers: { Accept: 'application/json' } })
    setCsrfCookieName('missing_cookie')
    await client.post('/api/client/v1/auth/logout', {})
    expect(seen.every((config) => !AxiosHeaders.from(config.headers as AxiosHeaders).has('X-CSRF-Token'))).toBe(true)
  })

  test('defaults missing request method and URL to a safe read policy', () => {
    const client = axios.create()
    setupCsrfInterceptor(client)
    const manager = client.interceptors.request as unknown as {
      handlers: Array<{ fulfilled: (config: AxiosRequestConfig) => AxiosRequestConfig }>
    }
    const result = manager.handlers.at(-1)?.fulfilled({ headers: new AxiosHeaders() })
    expect(result).toEqual(expect.objectContaining({ headers: expect.any(AxiosHeaders) }))
  })

  test('runs one refresh for concurrent protected 401s and retries each request once', async () => {
    let refreshCalls = 0
    const calls = new Map<string, number>()
    const client = axios.create({
      adapter: async (config) => {
        const url = String(config.url)
        calls.set(url, (calls.get(url) ?? 0) + 1)
        if (url.endsWith('/auth/refresh')) {
          refreshCalls += 1
          await Promise.resolve()
          return response(config, {})
        }
        if (!(config as { _retry?: boolean })._retry) return rejected401(config)
        return response(config, { ok: true })
      },
    })
    setupAuthInterceptor(client)
    const [a, b] = await Promise.all([
      client.get('/api/client/v1/auth/sessions'),
      client.get('/api/client/v1/users/me'),
    ])
    expect(a.data).toEqual({ ok: true })
    expect(b.data).toEqual({ ok: true })
    expect(refreshCalls).toBe(1)
    expect(calls.get('/api/client/v1/auth/sessions')).toBe(2)
    expect(calls.get('/api/client/v1/users/me')).toBe(2)
  })

  test('never auto-retries public or single-use auth operations and emits unauthorized safely', async () => {
    let unauthorized = 0
    const unsubscribe = subscribeUnauthorized(() => {
      unauthorized += 1
    })
    const client = axios.create({ adapter: rejected401 })
    setupAuthInterceptor(client)
    setupErrorInterceptor(client)
    await expect(client.post('/api/client/v1/auth/login', {})).rejects.toEqual(
      expect.objectContaining({ kind: 'unauthorized' }),
    )
    await expect(client.post('/api/client/v1/auth/totp/verify', {})).rejects.toEqual(
      expect.objectContaining({ kind: 'unauthorized' }),
    )
    await expect(client.post('/api/client/v1/auth/password-reset/confirm', {})).rejects.toEqual(
      expect.objectContaining({ kind: 'unauthorized' }),
    )
    expect(unauthorized).toBe(0)
    unsubscribe()
  })

  test('clears auth on a protected mutation 401 without retrying the single-use operation', async () => {
    let unauthorized = 0
    const unsubscribe = subscribeUnauthorized(() => {
      unauthorized += 1
    })
    let calls = 0
    const client = axios.create({
      adapter: (config) => {
        calls += 1
        return rejected401(config)
      },
    })
    setupAuthInterceptor(client)
    setupErrorInterceptor(client)
    await expect(client.post('/api/client/v1/auth/totp/confirm', {}, { skipAuthRefresh: true })).rejects.toMatchObject({
      kind: 'unauthorized',
    })
    expect(calls).toBe(1)
    expect(unauthorized).toBe(1)
    unsubscribe()
  })

  test('failed protected refresh emits unauthorized and projects away raw transport state', async () => {
    let unauthorized = 0
    const unsubscribe = subscribeUnauthorized(() => {
      unauthorized += 1
    })
    const client = axios.create({ adapter: rejected401 })
    setupAuthInterceptor(client)
    setupErrorInterceptor(client)
    const error = await client.get('/api/client/v1/auth/sessions').catch((cause) => cause)
    expect(error).toEqual(expect.objectContaining({ kind: 'unauthorized', code: 'client_access_token_invalid' }))
    expect(error).not.toHaveProperty('message')
    expect(unauthorized).toBe(1)
    unsubscribe()
  })
})

describe('client request metadata interceptor', () => {
  test('adds bounded locale, application-version and canonical request-id headers', async () => {
    const randomUuidSpy = vi.spyOn(crypto, 'randomUUID').mockReturnValue('00000000-0000-4000-8000-000000000011')
    preferences.setLocale('ru')
    const seen: AxiosRequestConfig[] = []
    const client = axios.create({
      adapter: async (config) => {
        seen.push(config)
        return response(config)
      },
    })
    setupRequestMetadataInterceptor(client)

    try {
      await client.get('/api/client/v1/users/me')
      const headers = AxiosHeaders.from(seen[0]?.headers as AxiosHeaders)
      expect(headers.get('X-Request-ID')).toBe('00000000-0000-4000-8000-000000000011')
      expect(headers.get('X-Locale')).toBe('ru')
      expect(headers.get('X-App-Version')).toBe('client-web-1.0.0')
    } finally {
      randomUuidSpy.mockRestore()
      preferences.setLocale('en')
    }
  })

  test('preserves only a canonical request id and replaces attacker input', async () => {
    const randomUuidSpy = vi.spyOn(crypto, 'randomUUID').mockReturnValue('00000000-0000-4000-8000-000000000012')
    const seen: AxiosRequestConfig[] = []
    const client = axios.create({
      adapter: async (config) => {
        seen.push(config)
        return response(config)
      },
    })
    setupRequestMetadataInterceptor(client)

    try {
      await client.get('/api/client/v1/users/me', {
        headers: { 'X-Request-ID': 'not-a-uuid\r\nX-Forged: value' },
      })
      await client.get('/api/client/v1/users/me', {
        headers: { 'X-Request-ID': '00000000-0000-4000-8000-000000000013' },
      })
      expect(AxiosHeaders.from(seen[0]?.headers as AxiosHeaders).get('X-Request-ID')).toBe(
        '00000000-0000-4000-8000-000000000012',
      )
      expect(AxiosHeaders.from(seen[1]?.headers as AxiosHeaders).get('X-Request-ID')).toBe(
        '00000000-0000-4000-8000-000000000013',
      )
    } finally {
      randomUuidSpy.mockRestore()
    }
  })

  test('fails closed when secure request-id generation is unavailable', async () => {
    const client = axios.create({ adapter: async (config) => response(config) })
    setupRequestMetadataInterceptor(client)
    vi.stubGlobal('crypto', {})

    try {
      await expect(client.get('/api/client/v1/users/me')).rejects.toThrow(
        'Secure request ID generation is unavailable.',
      )
    } finally {
      vi.unstubAllGlobals()
    }
  })
})

test.each(['network', 'server'] as const)(
  'preserves %s failure from protected request after successful refresh',
  async (failure) => {
    let unauthorizedEvents = 0
    const stop = subscribeUnauthorized(() => {
      unauthorizedEvents++
    })
    let calls = 0
    const client = axios.create({
      adapter: async (config) => {
        if (String(config.url).endsWith('/auth/refresh')) return response(config)
        calls++
        if (calls === 1) return rejected401(config)
        if (failure === 'network') throw new AxiosError('network', 'ERR_NETWORK', config)
        const c = { ...config, headers: AxiosHeaders.from(config.headers) }
        throw new AxiosError('server', 'ERR_BAD_RESPONSE', c, null, {
          data: {},
          status: 500,
          statusText: 'Server error',
          headers: {},
          config: c,
        })
      },
    })
    setupAuthInterceptor(client)
    setupErrorInterceptor(client)
    await expect(
      client.post('/api/client/v1/trading/offers/create', { operation_id: 'stable-operation' }),
    ).rejects.toMatchObject(failure === 'network' ? { kind: 'network' } : { kind: 'server', status: 500 })
    expect(calls).toBe(2)
    expect(unauthorizedEvents).toBe(0)
    stop()
  },
)
