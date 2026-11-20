import type {
  AdminLoginResult,
  AuthAdminUser,
  AuthState,
} from '@/core/auth/authService'

export type AuthStatus =
  | 'loading'
  | 'authenticated'
  | 'anonymous'
  | 'blocked'
  | 'unavailable'

export type AuthContextValue = {
  status: AuthStatus
  adminUser: AuthAdminUser | null
  authState: AuthState | null
  login: (email: string, password: string) => Promise<AdminLoginResult>
  verifyTotp: (challengeToken: string, code: string) => Promise<void>
  logout: () => Promise<void>
  refresh: () => Promise<void>
  retryBootstrap: () => Promise<void>
}
