import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { Documents } from './Documents'
vi.mock('@/core/api/apiClient', () => ({ apiClient: { get: vi.fn() } }))
const files = [
  { id: 1, name: 'Первый.pdf', intact: true, status: 'unverified', classification: 'company' },
  { id: 2, name: 'Второй.pdf', intact: true, status: 'verified', classification: 'invoice' },
]
function open(name: string) {
  return screen.getByText(`Информация о файле ${name}`).closest('details')!
}
test('Escape closes open file information while other keys and inside clicks keep it open', async () => {
  render(<Documents documents={files} companyDocuments={[]} />)
  const summary = screen.getByText('Информация о файле Первый.pdf')
  await userEvent.click(summary)
  expect(open('Первый.pdf')).toHaveAttribute('open')
  summary.focus()
  expect(summary).toHaveFocus()
  await userEvent.keyboard('a')
  expect(open('Первый.pdf')).toHaveAttribute('open')
  await userEvent.click(within(open('Первый.pdf')).getByText(/Основание проверки/))
  expect(open('Первый.pdf')).toHaveAttribute('open')
  await userEvent.keyboard('{Escape}')
  expect(open('Первый.pdf')).not.toHaveAttribute('open')
})
test('outside click and switching file close the previous details, including after remount', async () => {
  const view = render(
    <>
      <button type="button">Вне файла</button>
      <Documents documents={files} companyDocuments={[]} />
    </>,
  )
  await userEvent.click(screen.getByText('Информация о файле Первый.pdf'))
  expect(open('Первый.pdf')).toHaveAttribute('open')
  await userEvent.click(screen.getByText('Информация о файле Второй.pdf'))
  expect(open('Первый.pdf')).not.toHaveAttribute('open')
  expect(open('Второй.pdf')).toHaveAttribute('open')
  await userEvent.click(screen.getByRole('button', { name: 'Вне файла' }))
  expect(open('Второй.pdf')).not.toHaveAttribute('open')
  view.unmount()
  render(
    <>
      <button type="button">Вне файла</button>
      <Documents documents={files} companyDocuments={[]} />
    </>,
  )
  await userEvent.click(screen.getByText('Информация о файле Первый.pdf'))
  await userEvent.click(screen.getByRole('button', { name: 'Вне файла' }))
  expect(open('Первый.pdf')).not.toHaveAttribute('open')
})
