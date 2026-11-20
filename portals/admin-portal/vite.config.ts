import react from '@vitejs/plugin-react'
import { fileURLToPath } from 'node:url'
import { defineConfig } from 'vitest/config'

const devApiTarget = process.env.OTC_ADMIN_DEV_API_TARGET?.trim() || 'http://127.0.0.1:8011'
const devPortalOrigin = process.env.OTC_ADMIN_DEV_PORTAL_ORIGIN?.trim() || 'http://localhost:5173'

function normalizeSetCookieValues(setCookie: string | string[]) {
  const values = Array.isArray(setCookie) ? setCookie : [setCookie]
  return values.flatMap((value) => {
    const split = value
      .split(/,(?=[^;,\s]+=)/g)
      .map((chunk) => chunk.trim())
      .filter(Boolean)
    return split.length > 0 ? split : [value]
  })
}

function patchDevSetCookie(headers: Record<string, string | string[] | undefined>) {
  const setCookie = headers['set-cookie']
  if (!setCookie) return

  headers['set-cookie'] = normalizeSetCookieValues(setCookie).map((value) =>
    value
      .replace(/;\s*Secure/gi, '')
      .replace(/;\s*SameSite=None/gi, '; SameSite=Lax')
      .replace(/;\s*Domain=[^;]*/gi, '')
      .replace(/;\s*Partitioned/gi, ''),
  )
}

export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      '/api/admin/v1': {
        target: devApiTarget,
        changeOrigin: true,
        secure: false,
        cookieDomainRewrite: '',
        configure(proxy) {
          proxy.on('proxyReq', (proxyReq, req) => {
            proxyReq.setHeader('origin', devPortalOrigin)
            proxyReq.setHeader('referer', `${devPortalOrigin}${req.url ?? '/'}`)
          })
          proxy.on('proxyRes', (proxyRes) => {
            patchDevSetCookie(proxyRes.headers as Record<string, string | string[] | undefined>)
          })
        },
      },
    },
  },
  resolve: {
    alias: {
      '@': fileURLToPath(new URL('./src', import.meta.url)),
    },
  },
  test: {
    globals: true,
    environment: 'jsdom',
    setupFiles: ['./src/setupTests.ts'],
    coverage: {
      provider: 'v8',
      reporter: ['text', 'json-summary'],
      reportsDirectory: 'coverage',
      clean: true,
      include: ['src/**/*.{ts,tsx}'],
      exclude: [
        'src/**/*.test.{ts,tsx}',
        'src/setupTests.ts',
        'src/vite-env.d.ts',
      ],
      thresholds: { statements: 90, branches: 90, functions: 90, lines: 90 },
    },
  },
})
