import type { ReactNode } from 'react'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { authService, type AuthSession } from '@/core/auth/authService'
import { AuthContext } from '@/core/auth/AuthContext'
import type { AuthContextValue, AuthStatus } from '@/core/auth/types'
import { subscribeAuthUnauthorized } from '@/core/auth/authEvents'
import { projectApiError } from '@/core/api/errors/ApiError'

const blockedBootstrapCodes = new Set([
  'account_inactive',
  'account_locked',
  'admin_account_inactive',
  'admin_auth_account_inactive',
])

function classifyBootstrapFailure(error: unknown): Extract<AuthStatus, 'anonymous' | 'blocked' | 'unavailable'> {
  const safeError = projectApiError(error)

  if (safeError.status === 401) return 'anonymous'
  if (
    safeError.status === 423
    || (safeError.code !== undefined && blockedBootstrapCodes.has(safeError.code))
  ) return 'blocked'

  return 'unavailable'
}

function requireAuthenticatedSession(session: AuthSession) {
  if (!session.authState.authenticated) {
    throw new Error('Invalid administrator session state')
  }
  return session
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient()
  const [session, setSession] = useState<AuthSession | null>(null)
  const [status, setStatus] = useState<AuthStatus>('loading')
  const opIdRef = useRef(0)
  const bootstrapOpIdRef = useRef<number | null>(null)
  const identityRef = useRef<string | null>(null)

  const clearServerState = useCallback(() => {
    queryClient.clear()
    identityRef.current = null
  }, [queryClient])

  const becomeUnauthenticated = useCallback((nextStatus: Exclude<AuthStatus, 'loading' | 'authenticated'>) => {
    clearServerState()
    setSession(null)
    setStatus(nextStatus)
  }, [clearServerState])

  const acceptSession = useCallback((current: AuthSession) => {
    const authenticated = requireAuthenticatedSession(current)
    if (identityRef.current !== authenticated.adminUser.id) queryClient.clear()
    identityRef.current = authenticated.adminUser.id
    setSession(authenticated)
    setStatus('authenticated')
    return authenticated
  }, [queryClient])

  const bootstrap = useCallback(async () => {
    const opId = opIdRef.current + 1
    opIdRef.current = opId
    bootstrapOpIdRef.current = opId
    setSession(null)
    setStatus('loading')
    try {
      const current = requireAuthenticatedSession(await authService.getCurrentAdminUser())
      if (opId !== opIdRef.current) return
      acceptSession(current)
    } catch (error) {
      if (opId !== opIdRef.current) return
      becomeUnauthenticated(classifyBootstrapFailure(error))
    } finally {
      if (bootstrapOpIdRef.current === opId) bootstrapOpIdRef.current = null
    }
  }, [acceptSession, becomeUnauthenticated])

  const refresh = useCallback(async () => {
    const opId = opIdRef.current + 1
    opIdRef.current = opId
    setStatus('loading')
    try {
      const current = requireAuthenticatedSession(await authService.refresh())
      if (opId !== opIdRef.current) return
      acceptSession(current)
    } catch {
      if (opId !== opIdRef.current) return
      becomeUnauthenticated('anonymous')
    }
  }, [acceptSession, becomeUnauthenticated])

  useEffect(() => {
    void bootstrap()
  }, [bootstrap])

  useEffect(() => {
    return subscribeAuthUnauthorized(() => {
      // A bootstrap request owns its own normalized failure classification.
      // In particular, a locked response must not be flattened into anonymous.
      if (bootstrapOpIdRef.current !== null) return
      opIdRef.current += 1
      becomeUnauthenticated('anonymous')
    })
  }, [becomeUnauthenticated])

  const login = useCallback(async (email: string, password: string) => {
    const opId = opIdRef.current + 1
    opIdRef.current = opId
    setSession(null)
    setStatus('loading')
    try {
      const result = await authService.login(email, password)
      if (opId !== opIdRef.current) return result
      if (result.kind === 'authenticated') {
        acceptSession(result)
      } else {
        becomeUnauthenticated('anonymous')
      }
      return result
    } catch (error) {
      if (opId !== opIdRef.current) throw error
      becomeUnauthenticated('anonymous')
      throw error
    }
  }, [acceptSession, becomeUnauthenticated])

  const verifyTotp = useCallback(async (challengeToken: string, code: string) => {
    const opId = opIdRef.current + 1
    opIdRef.current = opId
    setSession(null)
    setStatus('loading')
    try {
      const current = requireAuthenticatedSession(await authService.verifyTotp(challengeToken, code))
      if (opId !== opIdRef.current) return
      acceptSession(current)
    } catch (error) {
      if (opId !== opIdRef.current) throw error
      becomeUnauthenticated('anonymous')
      throw error
    }
  }, [acceptSession, becomeUnauthenticated])

  const logout = useCallback(async () => {
    const opId = opIdRef.current + 1
    opIdRef.current = opId
    try {
      await authService.logout()
    } finally {
      if (opId === opIdRef.current) {
        becomeUnauthenticated('anonymous')
      }
    }
  }, [becomeUnauthenticated])

  const value = useMemo<AuthContextValue>(
    () => ({
      status,
      adminUser: session?.adminUser ?? null,
      authState: session?.authState ?? null,
      login,
      verifyTotp,
      logout,
      refresh,
      retryBootstrap: bootstrap,
    }),
    [status, session, login, verifyTotp, logout, refresh, bootstrap],
  )

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
}
