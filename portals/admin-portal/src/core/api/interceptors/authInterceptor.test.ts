import type { AxiosInstance } from 'axios'
import { describe, expect, it, vi } from 'vitest'
import { setupAuthInterceptor } from '@/core/api/interceptors/authInterceptor'

type InterceptorHandler = (error: {
  response?: { status?: number; data?: unknown }
  config?: Record<string, unknown>
}) => Promise<unknown>

function createApiClientMock() {
  let rejectedHandler: InterceptorHandler | null = null
  const requestMock = vi.fn(async (config: unknown) => ({ data: { retried: true }, config }))
  const postMock = vi.fn()

  const client = requestMock as unknown as AxiosInstance
  ;(client as unknown as { post: typeof postMock }).post = postMock
  ;(client as unknown as { interceptors: { response: { use: (onFulfilled: unknown, onRejected: InterceptorHandler) => number } } }).interceptors = {
    response: {
      use: (_onFulfilled, onRejected) => {
        rejectedHandler = onRejected
        return 0
      },
    },
  }

  return {
    client,
    requestMock,
    postMock,
    reject: (error: { response?: { status?: number; data?: unknown }; config?: Record<string, unknown> }) => {
      if (!rejectedHandler) throw new Error('Interceptor is not initialized')
      return rejectedHandler(error)
    },
  }
}

describe('setupAuthInterceptor', () => {
  it('retries protected request after successful refresh', async () => {
    const unauthorizedHandler = vi.fn()
    window.addEventListener('auth:unauthorized', unauthorizedHandler)

    try {
      const { client, postMock, requestMock, reject } = createApiClientMock()
      setupAuthInterceptor(client)
      postMock.mockResolvedValue({ data: { success: true } })

      const request = {
        url: '/api/admin/v1/clients',
        headers: { 'Idempotency-Key': 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa' },
        data: { email: 'client@example.test', password: 'ephemeral' },
      }
      const result = await reject({ response: { status: 401 }, config: request })

      expect(postMock).toHaveBeenCalledTimes(1)
      expect(postMock).toHaveBeenCalledWith('/api/admin/v1/auth/refresh', {})
      expect(request).toMatchObject({ _retry: true })
      expect(requestMock).toHaveBeenCalledTimes(1)
      expect(requestMock).toHaveBeenCalledWith(request)
      expect(request.headers['Idempotency-Key']).toBe('aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa')
      expect(result).toMatchObject({ data: { retried: true } })
      expect(unauthorizedHandler).not.toHaveBeenCalled()
    } finally {
      window.removeEventListener('auth:unauthorized', unauthorizedHandler)
    }
  })

  it('does not refresh public password reset endpoint and does not emit unauthorized event', async () => {
    const unauthorizedHandler = vi.fn()
    window.addEventListener('auth:unauthorized', unauthorizedHandler)

    try {
      const { client, postMock, reject } = createApiClientMock()
      setupAuthInterceptor(client)

      await expect(
        reject({ response: { status: 401 }, config: { url: '/api/admin/v1/auth/password-reset/request' } }),
      ).rejects.toBeDefined()

      expect(postMock).not.toHaveBeenCalled()
      expect(unauthorizedHandler).not.toHaveBeenCalled()
    } finally {
      window.removeEventListener('auth:unauthorized', unauthorizedHandler)
    }
  })

  it('does not refresh login failures and does not emit unauthorized event', async () => {
    const unauthorizedHandler = vi.fn()
    window.addEventListener('auth:unauthorized', unauthorizedHandler)

    try {
      const { client, postMock, reject } = createApiClientMock()
      setupAuthInterceptor(client)

      await expect(
        reject({ response: { status: 401 }, config: { url: '/api/admin/v1/auth/login' } }),
      ).rejects.toBeDefined()

      expect(postMock).not.toHaveBeenCalled()
      expect(unauthorizedHandler).not.toHaveBeenCalled()
    } finally {
      window.removeEventListener('auth:unauthorized', unauthorizedHandler)
    }
  })

  it('emits unauthorized event when refresh fails for protected request', async () => {
    const unauthorizedHandler = vi.fn()
    window.addEventListener('auth:unauthorized', unauthorizedHandler)

    try {
      const { client, postMock, reject } = createApiClientMock()
      setupAuthInterceptor(client)
      postMock.mockRejectedValue(new Error('refresh failed'))

      await expect(reject({ response: { status: 401 }, config: { url: '/api/admin/v1/users/me' } })).rejects.toBeDefined()

      expect(postMock).toHaveBeenCalledWith('/api/admin/v1/auth/refresh', {})
      expect(unauthorizedHandler).toHaveBeenCalledTimes(1)
    } finally {
      window.removeEventListener('auth:unauthorized', unauthorizedHandler)
    }
  })

  it('emits unauthorized event for locked protected request when admin user is locked', async () => {
    const unauthorizedHandler = vi.fn()
    window.addEventListener('auth:unauthorized', unauthorizedHandler)

    try {
      const { client, postMock, reject } = createApiClientMock()
      setupAuthInterceptor(client)

      await expect(
        reject({
          response: { status: 423, data: { error_code: 'account_locked' } },
          config: { url: '/api/admin/v1/users/me' },
        }),
      ).rejects.toBeDefined()

      expect(postMock).not.toHaveBeenCalled()
      expect(unauthorizedHandler).toHaveBeenCalledTimes(1)
    } finally {
      window.removeEventListener('auth:unauthorized', unauthorizedHandler)
    }
  })

  it('does not emit unauthorized event for locked public password setup attempt', async () => {
    const unauthorizedHandler = vi.fn()
    window.addEventListener('auth:unauthorized', unauthorizedHandler)

    try {
      const { client, postMock, reject } = createApiClientMock()
      setupAuthInterceptor(client)

      await expect(reject({ response: { status: 423 }, config: { url: '/api/admin/v1/auth/password-setup/confirm' } })).rejects.toBeDefined()

      expect(postMock).not.toHaveBeenCalled()
      expect(unauthorizedHandler).not.toHaveBeenCalled()
    } finally {
      window.removeEventListener('auth:unauthorized', unauthorizedHandler)
    }
  })

  it('does not emit unauthorized event for validation errors on TOTP confirm', async () => {
    const unauthorizedHandler = vi.fn()
    window.addEventListener('auth:unauthorized', unauthorizedHandler)

    try {
      const { client, postMock, reject } = createApiClientMock()
      setupAuthInterceptor(client)

      await expect(
        reject({
          response: { status: 400, data: { error_code: 'validation_failed' } },
          config: { url: '/api/admin/v1/auth/totp/confirm' },
        }),
      ).rejects.toBeDefined()

      expect(postMock).not.toHaveBeenCalled()
      expect(unauthorizedHandler).not.toHaveBeenCalled()
    } finally {
      window.removeEventListener('auth:unauthorized', unauthorizedHandler)
    }
  })

  it('shares single refresh call for parallel 401 errors', async () => {
    const { client, postMock, requestMock, reject } = createApiClientMock()
    setupAuthInterceptor(client)

    let resolveRefresh: ((value: { data: { success: boolean } }) => void) | undefined
    postMock.mockImplementation(
      () =>
        new Promise<{ data: { success: boolean } }>((resolve) => {
          resolveRefresh = resolve
        }),
    )

    const firstRequest = { url: '/api/admin/v1/users/me' }
    const secondRequest = { url: '/api/admin/v1/auth/sessions' }

    const firstPromise = reject({ response: { status: 401 }, config: firstRequest })
    const secondPromise = reject({ response: { status: 401 }, config: secondRequest })

    expect(postMock).toHaveBeenCalledTimes(1)

    if (!resolveRefresh) throw new Error('Refresh resolver is not set')
    resolveRefresh({ data: { success: true } })
    await Promise.all([firstPromise, secondPromise])

    expect(requestMock).toHaveBeenCalledTimes(2)
  })

  it('does not automatically retry an explicitly non-retryable protected command', async () => {
    const unauthorizedHandler = vi.fn()
    window.addEventListener('auth:unauthorized', unauthorizedHandler)

    try {
      const { client, postMock, requestMock, reject } = createApiClientMock()
      setupAuthInterceptor(client)

      await expect(reject({
        response: { status: 401 },
        config: {
          url: '/api/admin/v1/client-users/22222222-2222-4222-8222-222222222222/password',
          _retry: true,
        },
      })).rejects.toBeDefined()

      expect(postMock).not.toHaveBeenCalled()
      expect(requestMock).not.toHaveBeenCalled()
      expect(unauthorizedHandler).toHaveBeenCalledTimes(1)
    } finally {
      window.removeEventListener('auth:unauthorized', unauthorizedHandler)
    }
  })
})
