import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { clientApi, type AuthenticatedSession } from '@/core/api/clientApi'
import { projectApiError } from '@/core/api/errors'
import { preferences } from '@/core/preferences'
import { clearAuthRuntime, notifySignedOut, setCsrfCookieName, subscribeUnauthorized } from './authRuntime'
import { AuthContext, type AuthStatus, type AuthValue } from './AuthContext'

export function AuthProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient()
  const [session, setSession] = useState<AuthenticatedSession | null>(null)
  const [status, setStatus] = useState<AuthStatus>('loading')
  const generation = useRef(0)
  const identity = useRef<string | null>(null)
  // Who is signed in, for the sign-out notification: it must still be known when the request ends with 401.
  const signedIn = useRef<AuthenticatedSession['user'] | null>(null)

  const acceptSession = useCallback(
    (next: AuthenticatedSession) => {
      if (identity.current !== next.user.userId) queryClient.clear()
      identity.current = next.user.userId
      signedIn.current = next.user
      setCsrfCookieName(next.csrfCookieName)
      setSession(next)
      setStatus('authenticated')
    },
    [queryClient],
  )

  const becomeAnonymous = useCallback(() => {
    queryClient.clear()
    identity.current = null
    signedIn.current = null
    clearAuthRuntime()
    setSession(null)
    setStatus('anonymous')
  }, [queryClient])

  const bootstrap = useCallback(async () => {
    const currentGeneration = ++generation.current
    setStatus('loading')
    try {
      const current = await clientApi.current()
      if (generation.current === currentGeneration) acceptSession(current)
    } catch (error) {
      if (generation.current !== currentGeneration) return
      clearAuthRuntime()
      queryClient.clear()
      identity.current = null
      signedIn.current = null
      setSession(null)
      const safe = projectApiError(error)
      if (safe.kind === 'locked' || safe.code === 'client_account_inactive' || safe.code === 'client_user_inactive')
        setStatus('blocked')
      else if (safe.kind === 'network' || safe.kind === 'timeout' || safe.kind === 'server') setStatus('unavailable')
      else setStatus('anonymous')
    }
  }, [acceptSession, queryClient])

  useEffect(() => {
    void bootstrap()
  }, [bootstrap])
  useEffect(
    () =>
      subscribeUnauthorized(() => {
        generation.current += 1
        becomeAnonymous()
      }),
    [becomeAnonymous],
  )

  const login = useCallback(
    async (email: string, password: string) => {
      const currentGeneration = ++generation.current
      setStatus('loading')
      try {
        const result = await clientApi.login(email, password)
        if (generation.current !== currentGeneration) return result
        preferences.setLastLoginEmail(email)
        if (result.kind === 'authenticated') acceptSession(result)
        else becomeAnonymous()
        return result
      } catch (error) {
        if (generation.current === currentGeneration) becomeAnonymous()
        throw error
      }
    },
    [acceptSession, becomeAnonymous],
  )

  const verifyTotp = useCallback(
    async (challengeToken: string, code: string) => {
      const currentGeneration = ++generation.current
      setSession(null)
      setStatus('loading')
      try {
        const result = await clientApi.verifyTotp(challengeToken, code)
        if (generation.current === currentGeneration) acceptSession(result)
      } catch (error) {
        if (generation.current === currentGeneration) becomeAnonymous()
        throw error
      }
    },
    [acceptSession, becomeAnonymous],
  )

  // Only an explicit sign-out announces itself (after the request, also when it fails): see `notifySignedOut`.
  const announceSignOut = useCallback(
    (user: AuthenticatedSession['user'] | null) => {
      if (user) notifySignedOut({ accountId: user.clientAccountId, userId: user.userId })
      becomeAnonymous()
    },
    [becomeAnonymous],
  )

  const logout = useCallback(async () => {
    generation.current += 1
    const user = signedIn.current
    try {
      await clientApi.logout()
    } catch {
      // Local session state is authoritative for browser logout completion.
    } finally {
      announceSignOut(user)
    }
  }, [announceSignOut])

  const logoutAll = useCallback(async () => {
    generation.current += 1
    const user = signedIn.current
    try {
      return await clientApi.logoutAll()
    } finally {
      announceSignOut(user)
    }
  }, [announceSignOut])

  const value = useMemo<AuthValue>(
    () => ({
      status,
      user: session?.user ?? null,
      retryBootstrap: bootstrap,
      login,
      verifyTotp,
      logout,
      logoutAll,
    }),
    [status, session, bootstrap, login, verifyTotp, logout, logoutAll],
  )

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
}
