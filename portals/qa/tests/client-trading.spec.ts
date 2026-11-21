import type { Locator, Page } from '@playwright/test'
import { expectNoAccessibilityViolations } from './support/accessibility'
import { installClientApi, installClientTradingApi, tradingMockCard } from './support/apiMocks'
import { createQaPassword } from './support/browserSecurity'
import { expect, test } from './support/secureTest'

type Theme = 'light' | 'dark'

const themeKey = 'otc_client_portal:theme'
const desktop = { width: 1280, height: 900 }
const phone = { width: 390, height: 844 }

// Clean storage on every document load, then pick the portal theme the way the Settings page stores it.
async function prepare(page: Page, theme: Theme, viewport: { width: number; height: number }) {
  await page.addInitScript(([key, value]) => {
    localStorage.clear()
    sessionStorage.clear()
    localStorage.setItem(key, value)
  }, [themeKey, theme])
  await page.emulateMedia({ colorScheme: theme })
  await page.setViewportSize(viewport)
}

async function openTrading(page: Page, theme: Theme, viewport: { width: number; height: number }) {
  await prepare(page, theme, viewport)
  const password = createQaPassword()
  const api = await installClientApi(page)
  await installClientTradingApi(page, api.requests)
  await page.goto('/login')
  await page.getByLabel('Email').fill('client@example.test')
  await page.getByLabel('Password', { exact: true }).fill(password)
  await page.getByRole('button', { name: 'Sign in' }).click()
  await page.getByLabel('Authenticator code').fill(api.totpCode)
  await page.getByRole('button', { name: 'Verify' }).click()
  await expect(page).toHaveURL(/\/trading$/)
  await expect(page.getByRole('heading', { level: 1, name: 'Предложения и передачи' })).toBeVisible()
  await expect(page.locator('html')).toHaveAttribute('data-theme', theme)
  // Wait for the mocked offer so the axe run sees the loaded page, not the loading state.
  await expect(page.getByText(tradingMockCard.company).first()).toBeVisible()
  await page.waitForLoadState('networkidle')
  return api
}

async function openQueueTab(page: Page) {
  await page.getByRole('navigation', { name: 'Разделы торговли' }).getByRole('button', { name: 'Чаты-получатели' }).click()
  await expect(page.getByRole('heading', { level: 2, name: 'Чаты и очередь получателей' })).toBeVisible()
  await expect(page.getByText('Чат получателя QA').first()).toBeVisible()
  await expect(page.getByRole('status').filter({ hasText: 'Загружаем' })).toHaveCount(0)
}

async function expectFocusInside(dialog: Locator) {
  await expect.poll(() => dialog.evaluate((element) => element.contains(document.activeElement))).toBe(true)
}

// Tab and Shift+Tab never leave the window, for more presses than the window has controls.
async function expectKeyboardTrap(page: Page, dialog: Locator) {
  const controls = await dialog
    .locator('button:not(:disabled), input:not(:disabled):not([type="hidden"]), select:not(:disabled), textarea:not(:disabled)')
    .count()
  expect(controls).toBeGreaterThan(1)
  const visited = new Set<string>()
  for (let press = 0; press < controls + 3; press += 1) {
    await page.keyboard.press('Tab')
    await expectFocusInside(dialog)
    visited.add(await page.evaluate(() => {
      const active = document.activeElement
      return active ? `${active.tagName}:${active.textContent?.slice(0, 20) ?? ''}:${active.getAttribute('aria-label') ?? ''}` : ''
    }))
  }
  expect(visited.size).toBeGreaterThan(1)
  for (let press = 0; press < controls + 3; press += 1) {
    await page.keyboard.press('Shift+Tab')
    await expectFocusInside(dialog)
  }
}

test('Trading page shows the heading, the section tabs and an offer card', async ({ page }) => {
  await openTrading(page, 'light', desktop)

  const sections = page.getByRole('navigation', { name: 'Разделы торговли' })
  for (const name of ['Предложения по источникам', 'Чаты-получатели', 'Проверка файлов', 'История']) {
    await expect(sections.getByRole('button', { name })).toBeVisible()
  }
  await expect(sections.getByRole('button', { name: 'Предложения по источникам' })).toHaveAttribute('aria-current', 'page')
  await expect(page.getByRole('heading', { level: 2, name: /^Предложения · 1$/ })).toBeVisible()
  await expect(page.getByText(tradingMockCard.company).first()).toBeVisible()
  await expect(page.getByRole('button', { name: 'Новое предложение' })).toBeEnabled()
})

test('Trading new-offer window keeps focus inside, closes on Escape and returns focus', async ({ page }) => {
  await openTrading(page, 'light', desktop)

  const trigger = page.getByRole('button', { name: 'Новое предложение' })
  await trigger.click()
  const dialog = page.getByRole('dialog', { name: 'Новое предложение' })
  await expect(dialog).toBeVisible()
  await expect(dialog).toHaveAttribute('aria-modal', 'true')
  await expectFocusInside(dialog)
  await expectKeyboardTrap(page, dialog)

  await page.keyboard.press('Escape')
  await expect(dialog).toBeHidden()
  await expect(trigger).toBeFocused()
})

test('Trading chat-management window keeps focus inside, closes on Escape and returns focus', async ({ page }) => {
  await openTrading(page, 'light', desktop)
  await openQueueTab(page)

  const trigger = page.getByRole('button', { name: 'Управление чатами', exact: true })
  await trigger.click()
  const dialog = page.getByRole('dialog', { name: 'Управление чатами' })
  await expect(dialog).toBeVisible()
  await expect(dialog).toHaveAttribute('aria-modal', 'true')
  await expectFocusInside(dialog)
  await expectKeyboardTrap(page, dialog)

  await page.keyboard.press('Escape')
  await expect(dialog).toBeHidden()
  await expect(page.getByRole('button', { name: 'Управление чатами', exact: true })).toBeFocused()
})

// axe does not check the focus indicator: the outline must be opaque and keep 3:1 against the page (WCAG 1.4.11).
for (const theme of ['light', 'dark'] as const) {
  test(`Trading focus ring keeps 3:1 contrast against the page (${theme})`, async ({ page }) => {
    await openTrading(page, theme, desktop)
    await page.getByRole('button', { name: 'Новое предложение' }).focus()
    await page.keyboard.press('Shift+Tab')
    await page.keyboard.press('Tab')
    const ratio = await page.evaluate(() => {
      const channels = (color: string) => {
        const match = color.match(/^rgba?\((\d+), (\d+), (\d+)(?:, ([\d.]+))?\)$/)
        if (!match || (match[4] !== undefined && Number(match[4]) < 1)) return null
        return [match[1], match[2], match[3]].map((part) => {
          const value = Number(part) / 255
          return value <= 0.03928 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4
        })
      }
      const luminance = (color: string) => {
        const rgb = channels(color)
        return rgb && 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2]
      }
      const focused = document.activeElement as HTMLElement
      const ring = luminance(getComputedStyle(focused).outlineColor)
      const background = luminance(getComputedStyle(document.body).backgroundColor)
      if (ring === null || background === null) return 0
      return (Math.max(ring, background) + 0.05) / (Math.min(ring, background) + 0.05)
    })
    expect(ratio).toBeGreaterThanOrEqual(3)
  })
}

// On a phone the floating bottom navigation stays under the backdrop of an open window.
test('Trading windows cover the bottom navigation on a phone', async ({ page }) => {
  await openTrading(page, 'light', phone)
  const nav = await page.locator('.app-nav').boundingBox()
  expect(nav).not.toBeNull()
  const navCenterIsNav = () =>
    page.evaluate(
      ([x, y]) => !!document.elementFromPoint(x, y)?.closest('.app-nav'),
      [nav!.x + nav!.width / 2, nav!.y + nav!.height / 2],
    )
  expect(await navCenterIsNav()).toBe(true)

  await page.getByRole('button', { name: 'Новое предложение' }).click()
  await expect(page.getByRole('dialog', { name: 'Новое предложение' })).toBeVisible()
  expect(await navCenterIsNav()).toBe(false)
  await page.keyboard.press('Escape')

  await openQueueTab(page)
  await page.getByRole('button', { name: 'Управление чатами', exact: true }).click()
  await expect(page.getByRole('dialog', { name: 'Управление чатами' })).toBeVisible()
  expect(await navCenterIsNav()).toBe(false)
})

for (const theme of ['light', 'dark'] as const) {
  for (const viewport of [desktop, phone]) {
    test(`Trading has no axe violations on the page and in both windows (${theme}, ${viewport.width}px)`, async ({ page }) => {
      await openTrading(page, theme, viewport)
      await expectNoAccessibilityViolations(page)

      await page.getByRole('button', { name: 'Новое предложение' }).click()
      const offerDialog = page.getByRole('dialog', { name: 'Новое предложение' })
      await expect(offerDialog).toBeVisible()
      await expectFocusInside(offerDialog)
      // The window finishes loading its reference lists before it is scanned.
      await page.waitForLoadState('networkidle')
      await expectNoAccessibilityViolations(page)
      await page.keyboard.press('Escape')
      await expect(offerDialog).toBeHidden()

      await openQueueTab(page)
      await expectNoAccessibilityViolations(page)
      await page.getByRole('button', { name: 'Управление чатами', exact: true }).click()
      const chatDialog = page.getByRole('dialog', { name: 'Управление чатами' })
      await expect(chatDialog).toBeVisible()
      await expectFocusInside(chatDialog)
      await expectNoAccessibilityViolations(page)
      await page.keyboard.press('Escape')
      await expect(chatDialog).toBeHidden()
    })
  }
}
