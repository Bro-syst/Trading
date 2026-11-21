import type { ReactNode } from 'react'
import { LocaleThemeToggle } from '@/shared/ui/LocaleThemeToggle'
import { PUBLIC_BRAND_NAME } from '@/shared/brand'
import { PortalLogoIcon } from '@/shared/ui/icons/PortalLogo'

export function PublicShell({ title, children }: { title?: string; children: ReactNode }) {
  return (
    <div className="min-h-screen bg-[var(--app-bg)]">
      <div className="mx-auto max-w-md px-4 py-12">
        <header className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <div className="flex min-w-0 items-center gap-3">
            <div className="grid h-9 w-9 shrink-0 place-items-center rounded-xl bg-success-500/15 text-success-600">
              <PortalLogoIcon className="h-5 w-5" />
            </div>
            <div className="text-base font-extrabold tracking-tight text-[var(--text)] sm:text-lg">{PUBLIC_BRAND_NAME}</div>
          </div>
          <LocaleThemeToggle variant="compact" />
        </header>

        <main className="mt-6 rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-5">
          {title ? <h1 className="text-lg font-bold tracking-tight text-[var(--text)]">{title}</h1> : null}
          <div className={title ? 'mt-3' : undefined}>{children}</div>
        </main>
      </div>
    </div>
  )
}
