import { useState, type ReactNode } from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { BrowserRouter } from 'react-router-dom'
import { AuthProvider } from '@/core/auth/AuthProvider'
import { AppErrorBoundary } from '@/core/errors/AppErrorBoundary'
import { ThemeProvider } from '@/core/theme/ThemeProvider'
import { I18nProvider } from '@/core/i18n/I18nProvider'
import { createPortalQueryClient } from '@/core/query/createPortalQueryClient'
import { AppSettingsProvider } from '@/core/settings/AppSettingsProvider'
const routerFutureConfig = {
  v7_startTransition: true,
  v7_relativeSplatPath: true,
} as const

export function AppProviders({
  children,
  queryClient: externalQueryClient,
}: {
  children: ReactNode
  queryClient?: QueryClient
}) {
  const [queryClient] = useState(
    () => externalQueryClient ?? createPortalQueryClient(),
  )
  return (
    <QueryClientProvider client={queryClient}>
      <ThemeProvider>
        <I18nProvider>
          <AppErrorBoundary>
            <AppSettingsProvider>
              <BrowserRouter future={routerFutureConfig}>
                <AuthProvider>{children}</AuthProvider>
              </BrowserRouter>
            </AppSettingsProvider>
          </AppErrorBoundary>
        </I18nProvider>
      </ThemeProvider>
    </QueryClientProvider>
  )
}
