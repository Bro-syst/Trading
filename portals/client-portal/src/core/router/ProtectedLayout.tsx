import { Outlet, useLocation } from 'react-router-dom'
import { PageErrorBoundary } from '@/core/errors/AppErrorBoundary'
import { RequireAuth } from '@/core/router/RequireAuth'
import { AppShell } from '@/shared/AppShell'

/** Layout route: one guard and one shell for every authenticated page; a crashing page keeps the navigation. */
export function ProtectedLayout({
  navigationBlockReason,
}: {
  navigationBlockReason?: (path: string) => string | null
}) {
  const { pathname } = useLocation()
  return (
    <RequireAuth>
      <AppShell navigationBlockReason={navigationBlockReason}>
        <PageErrorBoundary key={pathname}>
          <Outlet />
        </PageErrorBoundary>
      </AppShell>
    </RequireAuth>
  )
}
