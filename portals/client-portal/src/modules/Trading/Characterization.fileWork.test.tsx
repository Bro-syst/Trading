// Characterization (step 0 of the Trading refactor): while a native file selection or an upload exists
// (hasAnyDocumentWork), the page and the recipient queue refuse to switch section, date, filters, queue,
// tab or chat. The selected File object must survive. Real DocumentUpload is used (no mocking of the guard).
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { createPortalQueryClient } from '@/core/query/createPortalQueryClient'
import { TradingPage } from './pages/TradingPage'
import { RecipientQueue } from './ui/RecipientQueue'
import { hasAnyDocumentWork } from './ui/DocumentUpload'
import { TradingProtectedLayout } from '@/app/TradingProtectedLayout'

const api = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }))
vi.mock('@/core/api/apiClient', () => ({ apiClient: api }))
vi.mock('@/core/i18n/useI18n', () => ({ useI18n: () => ({ t: (key: string) => key }) }))
vi.mock('@/shared/ThemeSelect', () => ({ ThemeSelect: () => null }))
vi.mock('@/core/auth/useAuth', () => ({ useAuth: () => ({ user: { clientAccountId: 'a', userId: 'u' } }) }))

const date = '2026-11-20'
const card = {
  term_id: 1,
  company: 'Компания',
  inn: null,
  source_chat: 'Источник',
  date,
  offer_type: 'company',
  terms: {},
  client_fields: {},
  unknown: [],
  match: 'full',
  version: 'v1',
  invoice: null,
  public_text: { revision: null, stale: false },
  client_comment: { revision: null, text: '' },
  operator_review: { revision: null, accepted: false },
  documents: [],
  company_documents: [],
}
const task = {
  id: 11,
  term_id: 1,
  company: 'Компания',
  inn: null,
  source_chat: 'Источник',
  date,
  offer_type: 'company',
  terms: {},
  status: 'pending',
  reasons: [],
  version: 'task-v1',
}
const counts = { pending: 1, review: 0, sent: 0, excluded: 0, withdrawn: 0 }
const overview = {
  chats: [{ id: 7, name: 'Получатель', recipient: true, hidden: false, platform: 'telegram', counts }],
  past_dates: [],
}
const file = new File(['x'], 'важный.txt')
const sectionMessage = 'Завершите работу с выбранными файлами перед сменой раздела.'
const queueMessage = 'Завершите работу с выбранными файлами перед сменой очереди или вкладки.'

const count = (suffix: string) => api.get.mock.calls.filter(([url]) => String(url).includes(suffix)).length
const answer = (url: string) =>
  Promise.resolve({
    data: url.includes('/sources')
      ? { sources: [] }
      : url.includes('/product-groups')
        ? { groups: [] }
        : url.includes('/vat-options')
          ? { values: ['не указан'] }
          : url.endsWith('/chats')
            ? overview
            : url.endsWith('/tasks')
              ? { tasks: [task], coverage: 'История неполна' }
              : { results: [card], coverage_warning: 'История неполная' },
  })
const mountPage = () =>
  render(
    <QueryClientProvider client={createPortalQueryClient()}>
      <TradingPage />
    </QueryClientProvider>,
  )
afterEach(() => {
  vi.useRealTimers()
})
beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(new Date('2026-11-20T12:00:00'))
  sessionStorage.clear()
  api.get.mockReset()
  api.post.mockReset()
  api.get.mockImplementation(answer)
})

test('page: selected files block section, date, search, filters and refresh until they are discarded', async () => {
  mountPage()
  await userEvent.click((await screen.findByText('Компания', { selector: 'strong' })).closest('summary')!)
  const input = screen.getByLabelText('Файлы компании') as HTMLInputElement
  await userEvent.upload(input, file)
  expect(hasAnyDocumentWork('a:u')).toBe(true)
  const searches = count('/search')

  await userEvent.click(screen.getByRole('button', { name: 'Чаты-получатели' }))
  expect(screen.getByText(sectionMessage)).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Предложения по источникам' })).toHaveAttribute('aria-current', 'page')
  expect(screen.getByRole('button', { name: 'Чаты-получатели' })).not.toHaveAttribute('aria-current')
  await userEvent.click(screen.getByRole('button', { name: 'История' }))
  expect(screen.getByText(sectionMessage)).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Проверка файлов' }))
  expect(screen.getByText(sectionMessage)).toBeInTheDocument()
  expect(screen.getByText(sectionMessage)).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Предложения по источникам' })).toHaveAttribute('aria-current', 'page')

  await userEvent.click(screen.getByRole('button', { name: 'Обновить предложения' }))
  expect(screen.getByText('Завершите работу с выбранными файлами перед обновлением предложений.')).toBeInTheDocument()

  const day = screen.getByLabelText('Дата') as HTMLInputElement
  fireEvent.change(day, { target: { value: '2026-11-19' } })
  expect(screen.getByText('Завершите работу с выбранными файлами перед изменением выбора.')).toBeInTheDocument()
  expect(day).toHaveValue(date)
  await userEvent.type(screen.getByLabelText('Поиск'), 'abc')
  expect(screen.getByLabelText('Поиск')).toHaveValue('')
  await userEvent.click(screen.getByRole('button', { name: 'Найти' }))
  await userEvent.click(screen.getByRole('button', { name: 'Сбросить фильтры' }))
  expect(screen.getByText('Завершите работу с выбранными файлами перед изменением выбора.')).toBeInTheDocument()
  expect(count('/search')).toBe(searches)
  expect(input.files?.[0]).toBe(file)

  await userEvent.click(screen.getByRole('button', { name: 'Сбросить выбранные файлы' }))
  expect(hasAnyDocumentWork('a:u')).toBe(false)
  await userEvent.click(screen.getByRole('button', { name: 'Чаты-получатели' }))
  expect(screen.getByRole('button', { name: 'Чаты-получатели' })).toHaveAttribute('aria-current', 'page')
  expect(screen.queryByText(sectionMessage)).not.toBeInTheDocument()
})

test('page: selecting the section that is already open is not blocked and clears the message', async () => {
  mountPage()
  await userEvent.click((await screen.findByText('Компания', { selector: 'strong' })).closest('summary')!)
  await userEvent.upload(screen.getByLabelText('Файлы компании'), file)
  await userEvent.click(screen.getByRole('button', { name: 'История' }))
  expect(screen.getByText(sectionMessage)).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Предложения по источникам' }))
  expect(screen.queryByText(sectionMessage)).not.toBeInTheDocument()
  expect(hasAnyDocumentWork('a:u')).toBe(true)
})

test('queue: selected files block chat, date, tab, type and queue switching and keep the file', async () => {
  render(
    <QueryClientProvider client={createPortalQueryClient()}>
      <RecipientQueue initialDate={date} onWithdraw={vi.fn()} />
    </QueryClientProvider>,
  )
  await userEvent.click(await screen.findByRole('button', { name: 'Получатель' }))
  await userEvent.click(await screen.findByText(/Компания · ИНН/))
  await userEvent.click((await screen.findByText('Компания', { selector: 'strong' })).closest('summary')!)
  const input = (await screen.findByLabelText('Файлы компании')) as HTMLInputElement
  await userEvent.upload(input, file)
  const chats = count('/chats')
  const tasks = count('/tasks')

  await userEvent.click(screen.getByRole('button', { name: 'Обновить чаты' }))
  expect(screen.getByText(queueMessage)).toBeInTheDocument()
  fireEvent.change(screen.getByLabelText('Дата очереди'), { target: { value: '2026-11-19' } })
  expect(screen.getByLabelText('Дата очереди')).toHaveValue(date)
  await userEvent.click(screen.getByRole('tab', { name: /Снятые/ }))
  expect(screen.getByRole('tab', { name: /Снятые/ })).toHaveAttribute('aria-selected', 'false')
  await userEvent.selectOptions(screen.getByLabelText('Тип предложения в очереди'), 'invoice')
  expect(screen.getByLabelText('Тип предложения в очереди')).toHaveValue('all')
  await userEvent.click(screen.getByRole('button', { name: 'Управление чатами' }))
  expect(screen.queryByRole('heading', { name: 'Управление чатами', level: 3 })).not.toBeInTheDocument()
  expect(count('/chats')).toBe(chats)
  expect(count('/tasks')).toBe(tasks)

  await userEvent.click(screen.getByRole('button', { name: 'Обновить очередь' }))
  expect(screen.getByText('Завершите работу с выбранными файлами, затем обновите очередь.')).toBeInTheDocument()
  expect(count('/tasks')).toBe(tasks)
  expect(input.files?.[0]).toBe(file)

  await userEvent.click(screen.getByRole('button', { name: 'Сбросить выбранные файлы' }))
  await userEvent.click(screen.getByRole('button', { name: 'Обновить чаты' }))
  await waitFor(() => expect(count('/chats')).toBeGreaterThan(chats))
  expect(screen.queryByText(queueMessage)).not.toBeInTheDocument()
})

test('deal links preserve selected files and navigate within the router after reset', async () => {
  render(
    <QueryClientProvider client={createPortalQueryClient()}>
      <MemoryRouter initialEntries={['/trading']}>
        <Routes>
          <Route path="/trading" element={<TradingPage />} />
          <Route path="/deals/new" element={<p>Форма сделки</p>} />
          <Route path="/deals" element={<p>Список сделок</p>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  await userEvent.click((await screen.findByText('Компания', { selector: 'strong' })).closest('summary')!)
  const input = screen.getByLabelText('Файлы компании') as HTMLInputElement
  await userEvent.upload(input, file)
  await userEvent.click(screen.getByRole('link', { name: 'Создать сделку' }))
  await userEvent.click(screen.getByRole('link', { name: 'Сделки по предложению' }))
  expect(screen.getByText(/Завершите работу с выбранными файлами перед переходом к сделкам/)).toBeInTheDocument()
  expect(input.files?.[0]).toBe(file)
  await userEvent.click(screen.getByRole('button', { name: 'Сбросить выбранные файлы' }))
  await userEvent.click(screen.getByRole('link', { name: 'Создать сделку' }))
  expect(screen.getByText('Форма сделки')).toBeInTheDocument()
})

test('deals menu preserves selected file until it is reset', async () => {
  render(
    <QueryClientProvider client={createPortalQueryClient()}>
      <MemoryRouter initialEntries={['/trading']}>
        <Routes>
          <Route element={<TradingProtectedLayout />}>
            <Route path="/trading" element={<TradingPage />} />
            <Route path="/deals" element={<p>Список сделок</p>} />
          </Route>
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  await userEvent.click((await screen.findByText('Компания', { selector: 'strong' })).closest('summary')!)
  const input = screen.getByLabelText('Файлы компании') as HTMLInputElement
  await userEvent.upload(input, file)
  await userEvent.click(screen.getByRole('link', { name: 'nav_deals' }))
  expect(screen.getByText(/Завершите работу с выбранными файлами перед переходом к сделкам/)).toBeInTheDocument()
  expect(input.files?.[0]).toBe(file)
  await userEvent.click(screen.getByRole('button', { name: 'Сбросить выбранные файлы' }))
  await userEvent.click(screen.getByRole('link', { name: 'nav_deals' }))
  expect(screen.getByText('Список сделок')).toBeInTheDocument()
})
