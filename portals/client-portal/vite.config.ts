import react from '@vitejs/plugin-react'
import { fileURLToPath } from 'node:url'
import { loadEnv } from 'vite'
import { defineConfig } from 'vitest/config'

export default defineConfig(({ mode }) => {
  const localEnv = loadEnv(mode, process.cwd(), '')
  const apiTarget = localEnv.OTC_CLIENT_DEV_API_TARGET?.trim() || 'http://127.0.0.1:8011'
  const portalOrigin = localEnv.OTC_CLIENT_DEV_PORTAL_ORIGIN?.trim() || 'http://localhost:5174'
  return {
    plugins: [react()],
    server: {
      port: 5174,
      proxy: {
        '/api/client/v1': {
          target: apiTarget,
          changeOrigin: true,
          secure: false,
          cookieDomainRewrite: '',
          configure(proxy) {
            proxy.on('proxyReq', (proxyReq, request) => {
              if (request.url?.startsWith('/api/client/v1/trading/')) return
              proxyReq.setHeader('origin', portalOrigin)
              proxyReq.setHeader('referer', `${portalOrigin}${request.url ?? '/'}`)
            })
            proxy.on('proxyRes', (proxyResponse) => {
              const cookies = proxyResponse.headers['set-cookie']
              if (!cookies) return
              proxyResponse.headers['set-cookie'] = cookies.map((cookie) => cookie
                .replace(/;\s*Secure/gi, '')
                .replace(/;\s*SameSite=None/gi, '; SameSite=Lax')
                .replace(/;\s*Domain=[^;]*/gi, ''))
            })
          },
        },
      },
    },
    resolve: { alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) } },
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
          'src/main.tsx',
          'src/vite-env.d.ts',
          'src/**/index.ts',
          'src/**/types.ts',
        ],
        thresholds: { statements: 90, branches: 90, functions: 90, lines: 90 },
      },
    },
  }
})
