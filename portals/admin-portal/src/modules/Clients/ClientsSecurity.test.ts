import { describe, expect, it } from 'vitest'

const sourceModules = import.meta.glob('./**/*.{ts,tsx}', {
  eager: true,
  query: '?raw',
  import: 'default',
}) as Record<string, string>

const productionSources = Object.fromEntries(
  Object.entries(sourceModules).filter(([path]) => !path.includes('.test.')),
)
const joinedProductionSource = Object.values(productionSources).join('\n')

describe('Clients browser security boundary', () => {
  it('contains no Client Portal namespace, trusted context headers, logging or browser persistence', () => {
    expect(joinedProductionSource).not.toContain('/api/client/v1')
    expect(joinedProductionSource).not.toMatch(/x-(actor|account|client|project)-id/i)
    expect(joinedProductionSource).not.toMatch(/\b(localStorage|sessionStorage|document\.cookie)\b/)
    expect(joinedProductionSource).not.toMatch(/\b(console\.|logger\.)/)
  })

  it('keeps every browser endpoint under the accepted Admin namespace', () => {
    const apiSource = productionSources['./api/clientsApi.ts']
    expect(apiSource).toBeTruthy()
    const literalPaths = [...apiSource.matchAll(/['"`]\/api\/[^'"`$]+/g)].map((match) => match[0].slice(1))
    expect(literalPaths.length).toBeGreaterThan(0)
    expect(literalPaths.every((path) => path.startsWith('/api/admin/v1/'))).toBe(true)
  })

  it('keeps transport and centralized security details out of pages and UI', () => {
    const presentationSource = Object.entries(productionSources)
      .filter(([path]) => path.startsWith('./pages/') || path.startsWith('./ui/'))
      .map(([, source]) => source)
      .join('\n')
    expect(presentationSource).not.toMatch(/\b(apiClient|axios)\b/)
    expect(presentationSource).not.toMatch(/\b(created_at|updated_at|client_account_id|role_code|totp_enabled|last_login_at|revoked_sessions|target_type|new_password)\b/)
    expect(productionSources['./api/clientsApi.ts']).not.toMatch(/X-CSRF|requireCsrf|Authorization/i)
  })

  it('does not implement excluded edit, impersonation, deletion or unarchive operations', () => {
    expect(joinedProductionSource).not.toMatch(/impersonat|unarchive|hard.?delete|edit.?email|edit.?role/i)
    expect(joinedProductionSource).not.toMatch(/deleteClient(Account|User)/)
  })

  it('keeps idempotency metadata confined to request construction and deliberate-submit orchestration', () => {
    const carriers = Object.entries(productionSources)
      .filter(([, source]) => /Idempotency-Key|idempotencyKey|createIdempotencyKey/.test(source))
      .map(([path]) => path)
      .sort()
    expect(carriers).toEqual(['./api/clientsApi.ts', './model/useClientMutations.ts'])
  })
})
