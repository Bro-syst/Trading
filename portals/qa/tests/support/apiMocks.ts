import { randomInt, randomUUID } from 'node:crypto'
import type { Page, Request, Route } from '@playwright/test'

const requestId = '11111111-1111-4111-8111-111111111111'
const timestamp = '2030-01-01T00:00:00Z'

type RecordedRequest = {
  method: string
  pathname: string
  body: unknown
  headers: Record<string, string>
}

function requestBody(request: Request) {
  try {
    return request.postDataJSON()
  } catch {
    return null
  }
}

async function recordAndFulfill(
  route: Route,
  requests: RecordedRequest[],
  body: unknown,
  status = 200,
  responseHeaders: Record<string, string> = {},
) {
  const request = route.request()
  requests.push({
    method: request.method(),
    pathname: new URL(request.url()).pathname,
    body: requestBody(request),
    headers: request.headers(),
  })
  await route.fulfill({
    status,
    contentType: 'application/json',
    headers: { ...responseHeaders, 'X-Request-ID': requestId },
    body: JSON.stringify(body),
  })
}

function headerEquals(request: Request, name: string, expected: string) {
  return request.headers()[name.toLowerCase()] === expected
}

function exactBodyEquals(actual: unknown, expected: Record<string, unknown>) {
  if (!actual || typeof actual !== 'object' || Array.isArray(actual)) return false
  const actualRecord = actual as Record<string, unknown>
  const actualKeys = Object.keys(actualRecord).sort()
  const expectedKeys = Object.keys(expected).sort()
  return actualKeys.length === expectedKeys.length
    && actualKeys.every((key, index) => key === expectedKeys[index])
    && expectedKeys.every((key) => Object.is(actualRecord[key], expected[key]))
}

export function hasRecordedRequest(
  requests: readonly RecordedRequest[],
  expected: {
    method: string
    pathname: string
    body?: Record<string, unknown>
    headers?: Record<string, string | RegExp>
  },
) {
  return requests.some((request) => {
    if (request.method !== expected.method || request.pathname !== expected.pathname) return false
    if (expected.body && !exactBodyEquals(request.body, expected.body)) return false
    return Object.entries(expected.headers ?? {}).every(([name, value]) => {
      const actual = request.headers[name.toLowerCase()]
      return typeof value === 'string' ? actual === value : value.test(actual ?? '')
    })
  })
}

function backendError(code: string) {
  return { error: { code, message: 'Request was not accepted.', request_id: requestId } }
}

export async function installAdminApi(page: Page) {
  const requests: RecordedRequest[] = []
  let authenticated = false
  let staffCreated = false
  const challengeToken = `admin-challenge-${randomUUID()}`
  const totpCode = String(randomInt(100_000, 1_000_000))
  const csrfToken = `admin-csrf-${randomUUID()}`
  const adminId = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa'
  const clientUserId = 'cccccccc-cccc-4ccc-8ccc-cccccccccccc'
  const authPayload = {
    admin: {
      user_id: adminId,
      email: 'admin@example.test',
      display_name: null,
      tenant_id: null,
      role: 'platform_admin',
      permissions: [],
      auth_state: 'authenticated',
    },
    auth_state: 'authenticated',
    csrf_cookie_name: 'otc_admin_csrf',
  }
  const staffUser = {
    id: clientUserId,
    email: 'owner@example.test',
    role_code: 'client_user',
    status: 'active',
    totp_enabled: false,
    last_login_at: null,
    created_at: timestamp,
    updated_at: timestamp,
  }

  await page.route('**/api/admin/v1/**', async (route) => {
    const request = route.request()
    const pathname = new URL(request.url()).pathname
    const method = request.method()

    if (pathname === '/api/admin/v1/users/me' && method === 'GET') {
      await recordAndFulfill(route, requests, authenticated ? authPayload : backendError('unauthorized'), authenticated ? 200 : 401)
      return
    }
    if (pathname === '/api/admin/v1/auth/refresh' && method === 'POST') {
      await recordAndFulfill(route, requests, authenticated ? authPayload : backendError('refresh_invalid'), authenticated ? 200 : 401)
      return
    }
    if (pathname === '/api/admin/v1/auth/login' && method === 'POST') {
      await recordAndFulfill(route, requests, {
        auth_state: 'totp_required',
        challenge_token: challengeToken,
        expires_at: timestamp,
      })
      return
    }
    if (pathname === '/api/admin/v1/auth/totp/verify' && method === 'POST') {
      if (!exactBodyEquals(requestBody(request), { challenge_token: challengeToken, code: totpCode })) {
        await recordAndFulfill(route, requests, backendError('admin_login_challenge_invalid'), 401)
        return
      }
      authenticated = true
      await recordAndFulfill(
        route,
        requests,
        authPayload,
        200,
        { 'Set-Cookie': `otc_admin_csrf=${csrfToken}; Path=/; SameSite=Lax` },
      )
      return
    }
    if (pathname === '/api/admin/v1/auth/logout' && method === 'POST') {
      authenticated = false
      await recordAndFulfill(route, requests, { status: 'logged_out' })
      return
    }
    if (pathname === '/api/admin/v1/admins' && method === 'GET') {
      await recordAndFulfill(route, requests, {
        admins: [{ id: adminId, email: 'admin@example.test', role: 'platform_admin', status: 'active', last_login_at: timestamp }],
      })
      return
    }
    if (pathname === '/api/admin/v1/staff' && method === 'GET') {
      await recordAndFulfill(route, requests, { items: staffCreated ? [staffUser] : [], total: staffCreated ? 1 : 0, limit: 50, offset: 0 })
      return
    }
    if (pathname === '/api/admin/v1/staff' && method === 'POST') {
      if (!headerEquals(request, 'X-CSRF-Token', csrfToken)) {
        await recordAndFulfill(route, requests, backendError('csrf_failed'), 403)
        return
      }
      staffCreated = true
      await recordAndFulfill(route, requests, { user: staffUser }, 201)
      return
    }
    await recordAndFulfill(route, requests, backendError('unexpected_admin_browser_request'), 500)
  })

  return { requests, challengeToken, totpCode, csrfToken }
}

export async function installClientApi(page: Page) {
  const requests: RecordedRequest[] = []
  let authenticated = false
  const challengeToken = `client-challenge-${randomUUID()}`
  const totpCode = String(randomInt(100_000, 1_000_000))
  const csrfToken = `client-csrf-${randomUUID()}`
  const userId = 'dddddddd-dddd-4ddd-8ddd-dddddddddddd'
  const accountId = 'eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee'
  const currentSessionId = '11111111-2222-4333-8444-555555555555'
  const otherSessionId = '66666666-7777-4888-8999-aaaaaaaaaaaa'
  const authPayload = {
    client_user: {
      user_id: userId,
      client_account_id: accountId,
      email: 'client@example.test',
      role_code: 'client_admin',
      auth_state: 'authenticated',
    },
    auth_state: 'authenticated',
    csrf_cookie_name: 'otc_client_csrf',
  }
  const session = (id: string, current: boolean) => ({
    id,
    issued_at: timestamp,
    last_seen_at: timestamp,
    expires_at: '2030-02-01T00:00:00Z',
    idle_expires_at: '2030-01-01T01:00:00Z',
    current,
    status: 'active',
    revoked_at: null,
    revocation_reason: null,
  })
  const enabledTotp = {
    status: 'enabled',
    enrollment_id: null,
    expires_at: null,
    issuer: null,
    account_label: null,
    otpauth_uri: null,
    manual_setup_key: null,
  }

  await page.route('**/api/client/v1/**', async (route) => {
    const request = route.request()
    const pathname = new URL(request.url()).pathname
    const method = request.method()

    if (pathname === '/api/client/v1/users/me' && method === 'GET') {
      await recordAndFulfill(route, requests, authenticated ? authPayload : backendError('unauthorized'), authenticated ? 200 : 401)
      return
    }
    if (pathname === '/api/client/v1/auth/refresh' && method === 'POST') {
      await recordAndFulfill(route, requests, authenticated ? authPayload : backendError('refresh_invalid'), authenticated ? 200 : 401)
      return
    }
    if (pathname === '/api/client/v1/auth/login' && method === 'POST') {
      await recordAndFulfill(route, requests, {
        auth_state: 'totp_required',
        challenge_token: challengeToken,
        expires_at: timestamp,
      })
      return
    }
    if (pathname === '/api/client/v1/auth/totp/verify' && method === 'POST') {
      if (!exactBodyEquals(requestBody(request), { challenge_token: challengeToken, code: totpCode })) {
        await recordAndFulfill(route, requests, backendError('client_login_challenge_invalid'), 401)
        return
      }
      authenticated = true
      await recordAndFulfill(
        route,
        requests,
        authPayload,
        200,
        { 'Set-Cookie': `otc_client_csrf=${csrfToken}; Path=/; SameSite=Lax` },
      )
      return
    }
    if (pathname === '/api/client/v1/auth/sessions' && method === 'GET') {
      await recordAndFulfill(route, requests, { sessions: [session(currentSessionId, true), session(otherSessionId, false)] })
      return
    }
    if (pathname === `/api/client/v1/auth/sessions/${otherSessionId}` && method === 'DELETE') {
      if (!headerEquals(request, 'X-CSRF-Token', csrfToken)) {
        await recordAndFulfill(route, requests, backendError('csrf_failed'), 403)
        return
      }
      await recordAndFulfill(route, requests, { status: 'revoked', revoked_sessions: 1 })
      return
    }
    if (pathname === '/api/client/v1/auth/totp' && method === 'GET') {
      await recordAndFulfill(route, requests, enabledTotp)
      return
    }
    if (pathname === '/api/client/v1/auth/logout-all' && method === 'POST') {
      if (!headerEquals(request, 'X-CSRF-Token', csrfToken)) {
        await recordAndFulfill(route, requests, backendError('csrf_failed'), 403)
        return
      }
      authenticated = false
      await recordAndFulfill(route, requests, { status: 'logged_out', revoked_sessions: 2 })
      return
    }
    if (pathname === '/api/client/v1/auth/logout' && method === 'POST') {
      authenticated = false
      await recordAndFulfill(route, requests, { status: 'logged_out' })
      return
    }
    if (pathname === '/api/client/v1/auth/password-setup/confirm' && method === 'POST') {
      await recordAndFulfill(route, requests, { status: 'password_setup_completed' })
      return
    }

    await recordAndFulfill(route, requests, backendError('unexpected_client_browser_request'), 500)
  })

  return { requests, otherSessionId, challengeToken, totpCode, csrfToken }
}

// Trading routes of the client API. Registered after installClientApi, so these handlers take precedence for
// /api/client/v1/trading/** only (Playwright runs the most recently registered matching route first).
// Every payload satisfies the strict Zod schemas of src/modules/Trading (api/tradingApi.ts, api/tradingTransferApi.ts).
export const tradingMockCard = {
  term_id: 101,
  company: 'Тестовая компания QA',
  inn: '7700000000',
  source_chat: 'Источник QA',
  date: '2030-01-01',
  offer_type: 'company',
  version: 'v1',
  terms: { category: 'Материалы', rate: '10', rate_unit: 'percent', conditions: 'Без предоплаты' },
  client_fields: {},
  unknown: [],
  match: 'full',
}

const tradingMockChat = { id: 7, name: 'Чат получателя QA', recipient: true, hidden: false, platform: 'telegram' }

export async function installClientTradingApi(page: Page, requests: RecordedRequest[] = []) {
  await page.route('**/api/client/v1/trading/**', async (route) => {
    const request = route.request()
    const pathname = new URL(request.url()).pathname
    const method = request.method()
    const respond = (body: unknown, status = 200) => recordAndFulfill(route, requests, body, status)

    if (method !== 'GET') {
      await respond(backendError('unexpected_trading_browser_write'), 500)
      return
    }
    const path = pathname.replace('/api/client/v1/trading', '')
    if (path === '/search') {
      await respond({ results: [tradingMockCard], coverage_warning: 'История загружена не полностью (QA).' })
      return
    }
    if (path === '/sources') {
      await respond({ sources: [{ id: 1, name: 'Источник QA', count: 1 }] })
      return
    }
    if (path === '/product-groups') {
      await respond({ groups: ['Материалы'] })
      return
    }
    if (path === '/vat-options') {
      await respond({ values: ['С НДС'] })
      return
    }
    if (path === '/withdrawn') {
      await respond({ items: [] })
      return
    }
    if (path === '/chat-directory') {
      await respond({ chats: [tradingMockChat] })
      return
    }
    if (path === '/chats') {
      await respond({
        chats: [{ ...tradingMockChat, counts: { pending: 0, review: 0, sent: 0, excluded: 0, withdrawn: 0 } }],
        past_dates: [],
      })
      return
    }
    if (path === '/tasks') {
      await respond({ tasks: [], coverage: 'Покрытие QA.' })
      return
    }
    await respond(backendError('unexpected_trading_browser_request'), 500)
  })
  return { requests }
}
