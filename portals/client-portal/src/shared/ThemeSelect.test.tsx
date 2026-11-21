import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { I18nProvider } from '@/core/i18n/I18nProvider'
import { preferences } from '@/core/preferences'
import { ThemeSelect } from '@/shared/ThemeSelect'

test('theme selector stores the choice and applies the resolved theme', async () => {
  render(
    <I18nProvider>
      <ThemeSelect />
    </I18nProvider>,
  )
  const select = screen.getByLabelText('Color theme')
  expect(select).toHaveValue('system')
  await userEvent.selectOptions(select, 'dark')
  expect(preferences.getThemeChoice()).toBe('dark')
  expect(document.documentElement.dataset.theme).toBe('dark')
  await userEvent.selectOptions(select, 'light')
  expect(document.documentElement.dataset.theme).toBe('light')
})
