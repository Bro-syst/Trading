export const CLIENT_PAGE_SIZE = 50

export type ClientStatus = 'active' | 'blocked' | 'archived'
export type ClientRole = 'client_admin' | 'client_user'
export type ClientTargetType = 'client_account' | 'client_user'

export type ClientUser = {
  id: string
  email: string
  roleCode: ClientRole
  status: ClientStatus
  totpEnabled: boolean
  lastLoginAt: string | null
  createdAt: string
  updatedAt: string
}

export type Page<T> = {
  items: T[]
  total: number
  limit: number
  offset: number
}

export type AddClientUserInput = {
  email: string
  password: string
}

export type LifecycleResult = {
  targetType: ClientTargetType
  id: string
  status: ClientStatus
  revokedSessions: number
}

export type PasswordReplacementResult = {
  targetType: 'client_user'
  id: string
  result: 'password_replaced'
  revokedSessions: number
}

export type ClientUserAction = 'block' | 'unblock' | 'archive' | 'revoke-sessions' | 'reset-totp'
