import { randomUUID } from 'node:crypto'
import { expect } from '@playwright/test'
import type { Page } from '@playwright/test'

export function createQaPassword() {
  return `Qa${randomUUID().replace(/-/g, '')}9`
}

export function createQaCapability(label: string) {
  return `${label}-${randomUUID()}`
}

export async function browserStorageSnapshot(page: Page) {
  return page.evaluate(() => {
    const snapshot = (storage: Storage) => Array.from(
      { length: storage.length },
      (_, index) => {
        const key = storage.key(index) ?? ''
        return `${key}:${storage.getItem(key) ?? ''}`
      },
    ).join('|')
    return `${snapshot(localStorage)}|${snapshot(sessionStorage)}`
  })
}

export async function expectSensitiveValuesAbsentFromBrowserState(
  page: Page,
  sensitiveValues: readonly string[],
) {
  const browserState = `${page.url()}|${await browserStorageSnapshot(page)}`
  const retained = sensitiveValues.some((value) => (
    value.length > 0
    && (browserState.includes(value) || browserState.includes(encodeURIComponent(value)))
  ))
  expect(retained, 'A sensitive value remained in the browser URL or storage.').toBe(false)
}
