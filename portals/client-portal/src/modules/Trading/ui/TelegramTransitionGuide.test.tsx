import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { I18nContext } from '@/core/i18n/i18nContext'
import { TelegramTransitionGuide } from './TelegramTransitionGuide'
test('English procedure explains independent receive and delivery restrictions without taking actions', async () => {
  render(
    <I18nContext.Provider value={{ locale: 'en', setLocale: vi.fn(), t: (key) => key }}>
      <TelegramTransitionGuide />
    </I18nContext.Provider>,
  )
  const summary = screen.getByText('Sequential replacement and restore')
  summary.focus()
  expect(summary).toHaveFocus()
  await userEvent.keyboard('{Enter}')
  expect(screen.getByText(/The new receiver remains paused until shutdown is proven/)).toBeInTheDocument()
  expect(screen.getByText(/incomplete independent log do not prove/)).toBeInTheDocument()
  expect(screen.getByText(/Unknown scope remains paused/)).toBeInTheDocument()
  expect(screen.queryByRole('button')).not.toBeInTheDocument()
})
