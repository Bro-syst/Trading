import type { ReactNode } from 'react'
import { useI18n } from '@/core/i18n/useI18n'
import { LocaleSelect } from '@/shared/LocaleSelect'
import { ThemeSelect } from '@/shared/ThemeSelect'

export function PublicShell({ title, children }: { title: string; children: ReactNode }) {
  const { t } = useI18n()
  return (
    <div className="public-shell">
      <div className="public-toolbar">
        <LocaleSelect />
        <ThemeSelect />
      </div>
      <main className="public-main">
        <section className="card public-card">
          <div className="public-brand">
            <span className="brandmark" aria-hidden="true">
              ↗
            </span>
            <p className="brand">{t('brand_public')}</p>
          </div>
          <h1>{title}</h1>
          {children}
        </section>
      </main>
    </div>
  )
}
