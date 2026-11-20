import { expect, test as base } from '@playwright/test'


export const test = base.extend<{ secureFailureTeardown: void }>({
  secureFailureTeardown: [async ({ page }, use) => {
    try {
      await use()
    } finally {
      if (!page.isClosed()) {
        await page.evaluate(() => {
          document.querySelectorAll<HTMLInputElement | HTMLTextAreaElement>('input, textarea')
            .forEach((field) => { field.value = '' })
          document.querySelectorAll<HTMLElement>('[contenteditable="true"]')
            .forEach((field) => { field.textContent = '' })
          localStorage.clear()
          sessionStorage.clear()
        }).catch(() => undefined)
        await page.goto('about:blank', { waitUntil: 'commit', timeout: 5_000 })
          .catch(() => undefined)
      }
    }
  }, { auto: true }],
})

export { expect }
