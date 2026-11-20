import { createContext } from 'react'
import type { LoginResult, ClientUser } from '@/core/api/clientApi'

export type AuthStatus = 'loading' | 'authenticated' | 'anonymous' | 'blocked' | 'unavailable'

export type AuthValue = {
  status: AuthStatus
  user: ClientUser | null
  retryBootstrap: () => Promise<void>
  login: (email: string, password: string) => Promise<LoginResult>
  verifyTotp: (challengeToken: string, code: string) => Promise<void>
  logout: () => Promise<void>
  logoutAll: () => Promise<number>
}

export const AuthContext = createContext<AuthValue | null>(null)
