import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { I18nProvider } from './I18nProvider'
import { useI18n } from './useI18n'

function Probe() {
  const { locale, setLocale, t } = useI18n()
  return (
    <button type="button" onClick={() => setLocale(locale === 'en' ? 'ru' : 'en')}>
      {t('settings')}
    </button>
  )
}

function InterpolationProbe() {
  const { t } = useI18n()
  return <p>{t('password_sessions_revoked', { count: 3 })}</p>
}

beforeEach(() => {
  localStorage.clear()
})

test('switches local messages and persists only the client locale preference', async () => {
  render(
    <I18nProvider>
      <Probe />
    </I18nProvider>,
  )
  await userEvent.click(screen.getByRole('button', { name: 'Settings' }))
  expect(screen.getByRole('button', { name: 'Настройки' })).toBeInTheDocument()
  expect(localStorage.getItem('otc_client_portal:locale')).toBe('ru')
})

test('fails explicitly outside the locale provider', () => {
  const error = vi.spyOn(console, 'error').mockImplementation(() => undefined)
  expect(() => render(<Probe />)).toThrow('useI18n must be used inside I18nProvider')
  error.mockRestore()
})

test('interpolates typed catalog values without requiring modern String.replaceAll support', () => {
  render(
    <I18nProvider>
      <InterpolationProbe />
    </I18nProvider>,
  )
  expect(screen.getByText('3 sessions were revoked.')).toBeInTheDocument()
})
