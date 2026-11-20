import { expectNoAccessibilityViolations } from './support/accessibility'
import { hasRecordedRequest, installClientApi } from './support/apiMocks'
import {
  createQaCapability,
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

test('Client TOTP login reaches Settings and shows the employee profile', async ({ page }) => {
  const password = createQaPassword()
  const api = await installClientApi(page)
  await page.goto('/login')

  await page.getByLabel('Email').fill('client@example.test')
  await page.getByLabel('Password', { exact: true }).fill(password)
  await page.getByRole('button', { name: 'Sign in' }).click()
  const code = page.getByLabel('Authenticator code')
  await expect(code).toBeFocused()
  await expectSensitiveValuesAbsentFromBrowserState(page, [password, api.challengeToken])

  await code.fill(api.totpCode)
  await page.getByRole('button', { name: 'Verify' }).click()

  await expect(page).toHaveURL(/\/trading$/)
  await page.getByRole('link', { name: 'Settings' }).click()
  await expect(page).toHaveURL(/\/settings$/)
  await expect(page.getByText('client@example.test')).toBeVisible()
  await expect(page.getByText('eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee')).toHaveCount(0)
  await expect(page.getByText('Authenticator is active.')).toBeVisible()
  await expectNoAccessibilityViolations(page)
  await expectSensitiveValuesAbsentFromBrowserState(
    page,
    [password, api.challengeToken, api.totpCode, api.csrfToken],
  )

  expect(hasRecordedRequest(api.requests, {
    method: 'POST',
    pathname: '/api/client/v1/auth/login',
    body: { email: 'client@example.test', password },
  })).toBe(true)
  expect(hasRecordedRequest(api.requests, {
    method: 'POST',
    pathname: '/api/client/v1/auth/totp/verify',
    body: { challenge_token: api.challengeToken, code: api.totpCode },
  })).toBe(true)
})

test('Client confirmation dialog traps keyboard focus, restores it, and logs out all sessions', async ({ page }) => {
  const password = createQaPassword()
  const api = await installClientApi(page)
  await page.goto('/login')
  await page.getByLabel('Email').fill('client@example.test')
  await page.getByLabel('Password', { exact: true }).fill(password)
  await page.getByRole('button', { name: 'Sign in' }).click()
  await page.getByLabel('Authenticator code').fill(api.totpCode)
  await page.getByRole('button', { name: 'Verify' }).click()
  await page.getByRole('link', { name: 'Settings' }).click()
  await expect(page.getByRole('heading', { name: 'Settings' })).toBeVisible()

  const trigger = page.getByRole('button', { name: 'Log out all sessions' })
  await trigger.click()
  const dialog = page.getByRole('dialog', { name: 'Log out all sessions' })
  await expect(dialog).toBeVisible()
  await expect(page.getByRole('button', { name: 'Cancel' })).toBeFocused()
  await page.keyboard.press('Shift+Tab')
  await expect(page.getByRole('button', { name: 'Confirm logout all' })).toBeFocused()
  await page.keyboard.press('Tab')
  await expect(page.getByRole('button', { name: 'Cancel' })).toBeFocused()
  await expectNoAccessibilityViolations(page)

  await page.keyboard.press('Escape')
  await expect(dialog).toBeHidden()
  await expect(trigger).toBeFocused()
  await trigger.click()
  await page.getByRole('button', { name: 'Confirm logout all' }).click()
  await expect(page).toHaveURL(/\/login$/)
  await expectSensitiveValuesAbsentFromBrowserState(
    page,
    [password, api.challengeToken, api.totpCode, api.csrfToken],
  )
  expect(hasRecordedRequest(api.requests, {
    method: 'POST',
    pathname: '/api/client/v1/auth/logout-all',
    body: {},
    headers: { 'x-csrf-token': api.csrfToken },
  })).toBe(true)
})

test('Client password setup scrubs its fragment and never persists the capability', async ({ page }) => {
  const capability = createQaCapability('client-password-setup')
  const password = createQaPassword()
  const api = await installClientApi(page)
  await page.goto(`/password/setup#setup_token=${encodeURIComponent(capability)}`)

  await expect(page).toHaveURL(/\/password\/setup$/)
  await expectSensitiveValuesAbsentFromBrowserState(page, [capability])
  await page.getByLabel('New password').fill(password)
  await page.getByLabel('Confirm password').fill(password)
  await page.getByRole('button', { name: 'Set password' }).click()
  await expect(page.getByText('Password setup is complete.')).toBeVisible()
  await expectNoAccessibilityViolations(page)
  await expectSensitiveValuesAbsentFromBrowserState(page, [capability, password])

  expect(hasRecordedRequest(api.requests, {
    method: 'POST',
    pathname: '/api/client/v1/auth/password-setup/confirm',
    body: { token: capability, new_password: password },
  })).toBe(true)
})
