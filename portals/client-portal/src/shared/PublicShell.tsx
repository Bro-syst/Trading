import type { ReactNode } from 'react'
import { useI18n } from '@/core/i18n/useI18n'

export function PublicShell({ title, children }: { title: string; children: ReactNode }) {
  const { t } = useI18n()
  return (
    <main className="public-shell">
      <section className="card public-card">
        <p className="brand">{t('brand')}</p>
        <h1>{title}</h1>
        {children}
      </section>
    </main>
  )
}
