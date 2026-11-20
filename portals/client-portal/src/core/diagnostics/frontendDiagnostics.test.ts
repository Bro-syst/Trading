import { describe, expect, it, vi } from 'vitest'
import { reportFrontendDiagnostic } from './frontendDiagnostics'

describe('client frontend diagnostics', () => {
  it('emits only the fixed bounded event schema', () => {
    const error = vi.spyOn(console, 'error').mockImplementation(() => undefined)
    reportFrontendDiagnostic('ui.error_boundary.caught', 'client_app')

    expect(error).toHaveBeenCalledWith(
      '{"event":"ui.error_boundary.caught","level":"error","surface":"client_app"}',
    )
    expect(JSON.stringify(error.mock.calls)).not.toMatch(/message|stack|cause|url|email|token/i)
    error.mockRestore()
  })
})
