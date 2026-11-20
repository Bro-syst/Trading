import type { ReactNode } from 'react'
import { NavLink, useNavigate } from 'react-router-dom'
import { useAuth } from '@/core/auth/useAuth'
import { useI18n } from '@/core/i18n/useI18n'
import { ThemeSelect } from '@/shared/ThemeSelect'

export function AppShell({ children }: { children: ReactNode }) {
  const { logout } = useAuth()
  const { t } = useI18n()
  const navigate = useNavigate()
  const handleLogout = async () => {
    await logout()
    navigate('/login', { replace: true })
  }
  return (
    <div className="app-layout">
      <header className="app-header">
        <span className="brandmark" aria-hidden="true">↗</span>
        <span className="brand">{t('brand')}</span>
        <ThemeSelect />
      </header>
      <aside>
        <nav aria-label={t('nav_label')}>
          <NavLink to="/trading">Предложения</NavLink>
          <NavLink to="/settings">{t('settings')}</NavLink>
          <button type="button" onClick={() => { void handleLogout() }}>{t('logout')}</button>
        </nav>
      </aside>
      <main className="app-main">{children}</main>
    </div>
  )
}
