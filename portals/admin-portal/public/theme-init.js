// Applies the saved (or system) theme before the first paint to avoid a light flash.
// Loaded as an external file because production CSP only allows script-src 'self'.
// Keep the storage key and logic in sync with src/core/theme/ThemeProvider.tsx.
;(function () {
  var mode = null
  try {
    mode = window.localStorage.getItem('otc_admin_portal:theme_mode_v1')
  } catch (e) {}
  if (mode !== 'light' && mode !== 'dark') {
    mode = window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'
  }
  if (mode === 'dark') document.documentElement.classList.add('dark')
})()
