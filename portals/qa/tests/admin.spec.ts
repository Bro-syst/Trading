import { expectNoAccessibilityViolations } from './support/accessibility'
import { hasRecordedRequest, installAdminApi } from './support/apiMocks'
import {
  createQaPassword,
  expectSensitiveValuesAbsentFromBrowserState,
} from './support/browserSecurity'
import { expect, test } from './support/secureTest'

test.beforeEach(async ({ page }) => {
  await page.addInitScript(() => {
    localStorage.clear()
    sessionStorage.clear()
  })
})

test('Admin TOTP login reaches protected navigation without persisting the challenge', async ({ page }) => {
  const password = createQaPassword()
  const api = await installAdminApi(page)
  await page.goto('/login')

  await expect(page.getByRole('heading', { name: 'Sign in' })).toBeVisible()
  await page.getByLabel('Email').fill('admin@example.test')
  await page.locator('#admin-login-password').fill(password)
  await page.getByRole('button', { name: 'Sign in' }).click()

  const code = page.getByLabel('Authenticator code')
  await expect(code).toBeFocused()
  await expectSensitiveValuesAbsentFromBrowserState(page, [password, api.challengeToken])

  await code.fill(api.totpCode)
  await page.getByRole('button', { name: 'Verify' }).click()

  await expect(page).toHaveURL(/\/admins$/)
  await expect(page.getByRole('link', { name: /admin@example\.test/ })).toBeVisible()
  await expectNoAccessibilityViolations(page)
  await expectSensitiveValuesAbsentFromBrowserState(
    page,
    [password, api.challengeToken, api.totpCode, api.csrfToken],
  )

  expect(hasRecordedRequest(api.requests, {
    method: 'POST',
    pathname: '/api/admin/v1/auth/login',
    body: { email: 'admin@example.test', password },
  })).toBe(true)
  expect(hasRecordedRequest(api.requests, {
    method: 'POST',
    pathname: '/api/admin/v1/auth/totp/verify',
    body: { challenge_token: api.challengeToken, code: api.totpCode },
  })).toBe(true)
})

test('Admin creates a staff user through the protected UI', async ({ page }) => {
  const password = createQaPassword()
  const clientPassword = createQaPassword()
  const api = await installAdminApi(page)
  await page.goto('/login')
  await page.getByLabel('Email').fill('admin@example.test')
  await page.locator('#admin-login-password').fill(password)
  await page.getByRole('button', { name: 'Sign in' }).click()
  await page.getByLabel('Authenticator code').fill(api.totpCode)
  await page.getByRole('button', { name: 'Verify' }).click()

  await page.getByRole('link', { name: 'Users' }).click()
  await expect(page).toHaveURL(/\/staff\?offset=0$/)
  await page.getByRole('button', { name: 'Add user' }).click()
  await page.getByLabel('Employee email').fill('owner@example.test')
  await page.getByLabel('Initial password').fill(clientPassword)
  await page.getByLabel('Confirm password').fill(clientPassword)
  await page.getByRole('button', { name: 'Add user' }).click()

  await expect(page).toHaveURL(/\/staff\?offset=0$/)
  await expect(page.getByText('owner@example.test')).toBeVisible()
  await expectNoAccessibilityViolations(page)
  await expectSensitiveValuesAbsentFromBrowserState(
    page,
    [password, clientPassword, api.challengeToken, api.totpCode, api.csrfToken],
  )

  expect(hasRecordedRequest(api.requests, {
    method: 'POST',
    pathname: '/api/admin/v1/staff',
    body: { email: 'owner@example.test', password: clientPassword },
    headers: {
      'idempotency-key': /^[0-9a-f-]{36}$/,
      'x-csrf-token': api.csrfToken,
    },
  })).toBe(true)
})
