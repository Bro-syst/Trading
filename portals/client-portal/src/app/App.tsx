import { useEffect, useState } from 'react'
import { QueryClientProvider } from '@tanstack/react-query'
import { BrowserRouter } from 'react-router-dom'
import { AuthProvider } from '@/core/auth/AuthProvider'
import { AppErrorBoundary } from '@/core/errors/AppErrorBoundary'
import { AppRoutes } from '@/core/router/AppRoutes'
import { I18nProvider } from '@/core/i18n/I18nProvider'
import { createPortalQueryClient } from '@/core/query/createPortalQueryClient'
import { registerSignOutCleanup } from './registerSignOutCleanup'

const routerFutureConfig = {
  v7_startTransition: true,
  v7_relativeSplatPath: true,
} as const

export function App() {
  const [queryClient] = useState(createPortalQueryClient)
  useEffect(registerSignOutCleanup, [])
  return (
    <QueryClientProvider client={queryClient}>
      <BrowserRouter future={routerFutureConfig}>
        <I18nProvider>
          <AppErrorBoundary>
            <AuthProvider>
              <AppRoutes />
            </AuthProvider>
          </AppErrorBoundary>
        </I18nProvider>
      </BrowserRouter>
    </QueryClientProvider>
  )
}
