import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClientProvider } from '@tanstack/react-query'
import { createPortalQueryClient } from '@/core/query/createPortalQueryClient'
import { TradingPage } from './TradingPage'

const get = vi.hoisted(() => vi.fn())
vi.mock('@/core/api/apiClient', () => ({ apiClient: { get } }))
const card = { term_id: 1, company: 'Пример', inn: null, source_chat: 'Чат', date: '2026-11-20', offer_type: 'invoice', terms: { category: 'Запчасти', rate: '10', rate_unit: '%' }, client_fields: {}, final_rate: '12', markup: '2', vat_condition: {value: 'НДС 10%', status: 'explicit'}, company_vat: {value: null, conflict: true}, invoice: {number: '42', amount: '500', currency: 'RUB', discrepancies: ['Несовпадение суммы']}, public_text: {stale: true, preview: 'Проверяемый текст'}, source_path: '/secret/path', documents: [{share_url: 'secret-token'}], unknown: ['category'], match: 'possible' }
function mount() { return render(<QueryClientProvider client={createPortalQueryClient()}><TradingPage /></QueryClientProvider>) }
beforeEach(() => {
  get.mockReset()
  get.mockImplementation((url: string) => Promise.resolve({ data: url.includes('/sources') ? { sources: [{ id: 2, name: 'Чат', count: 1 }] } : { results: [card], coverage_warning: 'История неполная' } }))
})
test('sends date and filters, shows uncertainty and opens the returned card', async () => {
  mount()
  expect(await screen.findByText('История неполная')).toBeInTheDocument()
  expect(screen.getByText('Требует проверки: назначение не указано')).toBeInTheDocument()
  await userEvent.click(screen.getByText('Просмотреть карточку'))
  expect(screen.getByText('Запчасти')).toBeInTheDocument()
  expect(screen.getByText('12')).toBeInTheDocument()
  expect(screen.getByText('2')).toBeInTheDocument()
  expect(screen.getByText(/500 · валюта: RUB/)).toBeInTheDocument()
  expect(screen.getByText('Несовпадение суммы')).toBeInTheDocument()
  expect(screen.getByText(/Сохранённый текст может устареть/)).toBeInTheDocument()
  expect(screen.queryByText(/secret-token|secret\/path/)).not.toBeInTheDocument()
  expect(screen.getByRole('heading', { name: /Соответствие фильтрам не установлено/ })).toBeInTheDocument()
  await userEvent.clear(screen.getByLabelText('Дата'))
  await userEvent.type(screen.getByLabelText('Дата'), '2026-11-20')
  await userEvent.selectOptions(await screen.findByLabelText('Источник'), '2')
  await userEvent.type(screen.getByLabelText('Поиск'), 'Пример')
  await userEvent.selectOptions(screen.getByLabelText('Тип предложения'), 'invoice')
  await userEvent.click(screen.getByRole('button', { name: 'Найти' }))
  await waitFor(() => expect(get.mock.calls.some(([url]) => url.includes('/search?') && url.includes('date=2026-11-20') && url.includes('source_chat_id=2') && url.includes('offer_type=invoice') && url.includes('q='))).toBe(true))
})
test('shows an empty result and retains coverage warning', async () => {
  get.mockImplementation((url: string) => Promise.resolve({ data: url.includes('/sources') ? { sources: [] } : { results: [], coverage_warning: 'История неполная' } }))
  mount()
  expect(await screen.findByText('Ничего не найдено за выбранную дату.')).toBeInTheDocument()
  expect(screen.getByText('История неполная')).toBeInTheDocument()
})
test('shows a retryable search error', async () => {
  get.mockImplementation((url: string) => url.includes('/sources') ? Promise.resolve({ data: { sources: [] } }) : Promise.reject(new Error('offline')))
  mount()
  expect(await screen.findByText(/Не удалось загрузить предложения/)).toBeInTheDocument()
  get.mockImplementation((url: string) => Promise.resolve({ data: url.includes('/sources') ? { sources: [] } : { results: [], coverage_warning: 'История неполная' } }))
  await userEvent.click(screen.getByRole('button', { name: 'Повторить' }))
  expect(await screen.findByText('Ничего не найдено за выбранную дату.')).toBeInTheDocument()
})
