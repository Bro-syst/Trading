import { render, screen } from '@testing-library/react'
import { I18nProvider } from '@/core/i18n/I18nProvider'
import { AppErrorBoundary } from './AppErrorBoundary'

const diagnostic = vi.hoisted(() => vi.fn())
vi.mock('@/core/diagnostics/frontendDiagnostics', () => ({
  reportFrontendDiagnostic: (...args: unknown[]) => diagnostic(...args),
}))

function FailedSurface(): never {
  throw new Error('controlled render failure')
}

test('client application boundary renders a localized safe fallback and bounded diagnostic', () => {
  const reactError = vi.spyOn(console, 'error').mockImplementation(() => undefined)
  render(
    <I18nProvider>
      <AppErrorBoundary>
        <FailedSurface />
      </AppErrorBoundary>
    </I18nProvider>,
  )

  expect(screen.getByRole('alert')).toHaveTextContent('Client Portal could not continue')
  expect(screen.getByRole('button', { name: 'Reload portal' })).toBeInTheDocument()
  expect(diagnostic).toHaveBeenCalledWith('ui.error_boundary.caught', 'client_app')
  expect(diagnostic.mock.calls.flat().some((value) => value instanceof Error)).toBe(false)
  reactError.mockRestore()
})
