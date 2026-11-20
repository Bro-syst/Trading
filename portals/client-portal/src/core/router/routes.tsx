import { lazy, Suspense } from 'react'
import { Navigate, Outlet, useRoutes } from 'react-router-dom'
import { useI18n } from '@/core/i18n/useI18n'
import { HOME_PATH, SETTINGS_PATH } from '@/core/router/paths'
import { RequireAuth } from '@/core/router/RequireAuth'
import { AppShell } from '@/shared/AppShell'

const lazyPage = <T extends Record<string, React.ComponentType>>(load: () => Promise<T>, name: keyof T) =>
  lazy(() => load().then((module) => ({ default: module[name] })))

const LoginPage = lazyPage(() => import('@/app/pages/LoginPage'), 'LoginPage')
const PasswordSetupPage = lazyPage(() => import('@/app/pages/PasswordPages'), 'PasswordSetupPage')
const PasswordResetRequestPage = lazyPage(() => import('@/app/pages/PasswordPages'), 'PasswordResetRequestPage')
const PasswordResetConfirmPage = lazyPage(() => import('@/app/pages/PasswordPages'), 'PasswordResetConfirmPage')
const TradingPage = lazyPage(() => import('@/modules/Trading/TradingPage'), 'TradingPage')
const SettingsPage = lazyPage(() => import('@/modules/Settings'), 'SettingsPage')
const NotFoundPage = lazyPage(() => import('@/shared/NotFoundPage'), 'NotFoundPage')

/** Layout route: one guard and one shell for every authenticated page. */
function ProtectedLayout() {
  return <RequireAuth><AppShell><Outlet /></AppShell></RequireAuth>
}

export function AppRoutes() {
  const { t } = useI18n()
  const element = useRoutes([
    { path: '/login', element: <LoginPage /> },
    { path: '/password/setup', element: <PasswordSetupPage /> },
    { path: '/password/reset', element: <PasswordResetRequestPage /> },
    { path: '/password/reset/confirm', element: <PasswordResetConfirmPage /> },
    {
      element: <ProtectedLayout />,
      children: [
        { path: '/', element: <Navigate to={HOME_PATH} replace /> },
        { path: '/trading', element: <TradingPage /> },
        { path: SETTINGS_PATH, element: <SettingsPage /> },
      ],
    },
    { path: '*', element: <NotFoundPage /> },
  ])
  return <Suspense fallback={<main><p role="status">{t('route_loading_page')}</p></main>}>{element}</Suspense>
}
