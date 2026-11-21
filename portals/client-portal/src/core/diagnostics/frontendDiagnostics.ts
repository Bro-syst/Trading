export type FrontendDiagnosticEvent = 'ui.error_boundary.caught'
export type FrontendDiagnosticSurface = 'client_app'

export function reportFrontendDiagnostic(event: FrontendDiagnosticEvent, surface: FrontendDiagnosticSurface) {
  console.error(
    JSON.stringify({
      event,
      level: 'error',
      surface,
    }),
  )
}
