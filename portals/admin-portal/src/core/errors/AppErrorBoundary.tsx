import { Component, type ErrorInfo, type ReactNode } from 'react'
import { reportFrontendDiagnostic } from '@/core/diagnostics/frontendDiagnostics'
import { useI18n } from '@/core/i18n/useI18n'

type BoundaryProps = {
  children: ReactNode
  title: string
  description: string
  reloadLabel: string
}

type BoundaryState = { failed: boolean }

class ErrorBoundary extends Component<BoundaryProps, BoundaryState> {
  state: BoundaryState = { failed: false }

  static getDerivedStateFromError(): BoundaryState {
    return { failed: true }
  }

  componentDidCatch(_error: unknown, _info: ErrorInfo) {
    reportFrontendDiagnostic('ui.error_boundary.caught', 'admin_app')
  }

  render() {
    if (!this.state.failed) return this.props.children
    return (
      <main className="flex min-h-screen items-center justify-center p-6">
        <section
          className="w-full max-w-lg rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-6 shadow-[var(--shadow)]"
          role="alert"
        >
          <h1 className="text-xl font-bold text-[var(--text)]">{this.props.title}</h1>
          <p className="mt-2 text-sm text-[var(--text-muted)]">{this.props.description}</p>
          <button
            type="button"
            className="mt-5 inline-flex h-10 items-center rounded-xl bg-[var(--primary)] px-4 font-semibold text-white"
            onClick={() => window.location.reload()}
          >
            {this.props.reloadLabel}
          </button>
        </section>
      </main>
    )
  }
}

export function AppErrorBoundary({ children }: { children: ReactNode }) {
  const { t } = useI18n()
  return (
    <ErrorBoundary
      title={t('app.error.title')}
      description={t('app.error.description')}
      reloadLabel={t('app.error.reload')}
    >
      {children}
    </ErrorBoundary>
  )
}
