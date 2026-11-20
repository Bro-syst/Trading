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
    reportFrontendDiagnostic('ui.error_boundary.caught', 'client_app')
  }

  render() {
    if (!this.state.failed) return this.props.children
    return (
      <main className="public-shell">
        <section className="card public-card" role="alert">
          <h1>{this.props.title}</h1>
          <p>{this.props.description}</p>
          <button type="button" onClick={() => window.location.reload()}>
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
      title={t('app_error_title')}
      description={t('app_error_description')}
      reloadLabel={t('app_error_reload')}
    >
      {children}
    </ErrorBoundary>
  )
}
