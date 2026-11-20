import { lazy, Suspense, type ReactElement } from 'react'
import { Navigate, useLocation, useRoutes } from 'react-router-dom'
import { useAuth } from '@/core/auth/useAuth'
import { useI18n } from '@/core/i18n/useI18n'
import { AppShell } from '@/shared/AppShell'

const LoginPage = lazy(() => import('@/app/pages/LoginPage').then((module) => ({ default: module.LoginPage })))
const PasswordPages = {
  Setup: lazy(() => import('@/app/pages/PasswordPages').then((module) => ({ default: module.PasswordSetupPage }))),
  Request: lazy(() => import('@/app/pages/PasswordPages').then((module) => ({ default: module.PasswordResetRequestPage }))),
  Confirm: lazy(() => import('@/app/pages/PasswordPages').then((module) => ({ default: module.PasswordResetConfirmPage }))),
}
const TradingPage = lazy(() => import('@/modules/Trading/TradingPage').then((module) => ({ default: module.TradingPage })))
const SettingsPage = lazy(() => import('@/modules/Settings').then((module) => ({ default: module.SettingsPage })))
const NotFoundPage = lazy(() => import('@/shared/NotFoundPage').then((module) => ({ default: module.NotFoundPage })))

function RequireAuth({ children }: { children: ReactElement }) {
  const { status, retryBootstrap } = useAuth()
  const { t } = useI18n()
  const location = useLocation()
  if (status === 'loading') return <main><p role="status">{t('auth_loading_session')}</p></main>
  if (status === 'unavailable') return <main><p role="alert">{t('route_unavailable')}</p><button type="button" onClick={() => { void retryBootstrap() }}>{t('route_retry_session')}</button></main>
  if (status === 'blocked') return <main><p role="alert">{t('route_blocked')}</p></main>
  if (status === 'anonymous') return <Navigate to="/login" replace state={{ from: `${location.pathname}${location.search}` }} />
  return children
}

function ProtectedSettings() {
  return <RequireAuth><AppShell><SettingsPage /></AppShell></RequireAuth>
}

function RootRedirect() {
  return <RequireAuth><Navigate to="/settings" replace /></RequireAuth>
}

export function AppRoutes() {
  const { t } = useI18n()
  const element = useRoutes([
    { path: '/login', element: <LoginPage /> },
    { path: '/password/setup', element: <PasswordPages.Setup /> },
    { path: '/password/reset', element: <PasswordPages.Request /> },
    { path: '/password/reset/confirm', element: <PasswordPages.Confirm /> },
    { path: '/', element: <RootRedirect /> },
    { path: '/settings', element: <ProtectedSettings /> },
    { path: '/trading', element: <RequireAuth><AppShell><TradingPage /></AppShell></RequireAuth> },
    { path: '*', element: <NotFoundPage /> },
  ])
  return <Suspense fallback={<main><p role="status">{t('route_loading_page')}</p></main>}>{element}</Suspense>
}
