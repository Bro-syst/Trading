import { useEffect, useState, type ReactNode } from 'react'
import { NavLink, useLocation, useNavigate } from 'react-router-dom'
import { useAuth } from '@/core/auth/useAuth'
import { useI18n } from '@/core/i18n/useI18n'
import { logoutIcon, navRoutes } from '@/shared/navigation'
import { ThemeSelect } from '@/shared/ThemeSelect'

export function AppShell({
  children,
  navigationBlockReason,
}: {
  children: ReactNode
  navigationBlockReason?: (path: string) => string | null
}) {
  const { logout } = useAuth()
  const [navigationNotice, setNavigationNotice] = useState('')
  const { t } = useI18n()
  const navigate = useNavigate()
  const { pathname } = useLocation()
  const current = navRoutes.find((item) => pathname === item.to || pathname.startsWith(`${item.to}/`))
  const title = current ? `${t(current.labelKey)} · ${t('brand')}` : t('brand')
  useEffect(() => {
    document.title = title
  }, [title])
  const handleLogout = async () => {
    await logout()
    navigate('/login', { replace: true })
  }
  return (
    <div className="app-layout">
      <header className="app-header">
        <span className="brandmark" aria-hidden="true">
          ↗
        </span>
        <span className="brand">{t('brand')}</span>
        <ThemeSelect />
      </header>
      <nav className="app-nav" aria-label={t('nav_label')}>
        {navRoutes.map((item) => (
          <NavLink
            key={item.to}
            to={item.to}
            className={({ isActive }) => `app-nav-item${isActive ? ' active' : ''}`}
            onClick={(event) => {
              const reason = navigationBlockReason?.(item.to)
              if (reason) {
                event.preventDefault()
                setNavigationNotice(reason)
              }
            }}
          >
            {item.icon}
            <span>{t(item.labelKey)}</span>
          </NavLink>
        ))}
        <button
          type="button"
          className="app-nav-item"
          onClick={() => {
            void handleLogout()
          }}
        >
          {logoutIcon}
          <span>{t('logout')}</span>
        </button>
      </nav>
      {navigationNotice && <p role="alert">{navigationNotice}</p>}
      <main className="app-main">{children}</main>
    </div>
  )
}
