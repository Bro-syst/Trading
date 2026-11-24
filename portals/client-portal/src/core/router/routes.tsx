import { lazy } from 'react'
import { Navigate, type RouteObject } from 'react-router-dom'
import { COMPANIES_PATH, DEALS_PATH, HOME_PATH, SETTINGS_PATH, TRADING_PATH } from '@/core/router/paths'
import { TradingProtectedLayout } from '@/app/TradingProtectedLayout'

const lazyPage = <T extends Record<string, React.ComponentType>>(load: () => Promise<T>, name: keyof T) =>
  lazy(() => load().then((module) => ({ default: module[name] })))

const LoginPage = lazyPage(() => import('@/app/pages/LoginPage'), 'LoginPage')
const PasswordSetupPage = lazyPage(() => import('@/app/pages/PasswordPages'), 'PasswordSetupPage')
const PasswordResetRequestPage = lazyPage(() => import('@/app/pages/PasswordPages'), 'PasswordResetRequestPage')
const PasswordResetConfirmPage = lazyPage(() => import('@/app/pages/PasswordPages'), 'PasswordResetConfirmPage')
const TradingPage = lazyPage(() => import('@/modules/Trading'), 'TradingPage')
const DealsPage = lazyPage(() => import('@/modules/Deals'), 'DealsPage')
const DealPage = lazyPage(() => import('@/modules/Deals'), 'DealPage')
const CreateDealPage = lazyPage(() => import('@/modules/Deals'), 'CreateDealPage')
const CompanyCheckPage = lazyPage(() => import('@/modules/Companies'), 'CompanyCheckPage')
const SettingsPage = lazyPage(() => import('@/modules/Settings'), 'SettingsPage')
const NotFoundPage = lazyPage(() => import('@/shared/NotFoundPage'), 'NotFoundPage')

/** The whole route tree. To add a page: lazy-import it here and add a menu entry in `shared/navigation.tsx`. */
export const appRoutes: RouteObject[] = [
  { path: '/login', element: <LoginPage /> },
  { path: '/password/setup', element: <PasswordSetupPage /> },
  { path: '/password/reset', element: <PasswordResetRequestPage /> },
  { path: '/password/reset/confirm', element: <PasswordResetConfirmPage /> },
  {
    element: <TradingProtectedLayout />,
    children: [
      { path: '/', element: <Navigate to={HOME_PATH} replace /> },
      { path: TRADING_PATH, element: <TradingPage /> },
      { path: DEALS_PATH, element: <DealsPage /> },
      { path: `${DEALS_PATH}/new`, element: <CreateDealPage /> },
      { path: `${DEALS_PATH}/:dealId`, element: <DealPage /> },
      { path: COMPANIES_PATH, element: <CompanyCheckPage /> },
      { path: SETTINGS_PATH, element: <SettingsPage /> },
    ],
  },
  { path: '*', element: <NotFoundPage /> },
]
