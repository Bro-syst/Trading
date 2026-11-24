import type { ComponentProps } from 'react'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClientProvider } from '@tanstack/react-query'
import { createPortalQueryClient } from '@/core/query/createPortalQueryClient'
import { OfferCard } from './OfferCard'
const get = vi.hoisted(() => vi.fn())
vi.mock('@/core/api/apiClient', () => ({ apiClient: { get } }))
vi.mock('@/core/auth/useAuth', () => ({ useAuth: () => ({ user: { userId: 'u', clientAccountId: 'a' } }) }))
const card = {
  term_id: 4,
  company: 'Пример',
  inn: '1234567890',
  inn_status: 'unverified',
  source_chat: 'Источник',
  source_platform: 'telegram',
  date: '2026-11-20',
  offer_type: 'company',
  terms: { category: 'Оборудование', color: 'green', rate_unit: 'percent' },
  client_fields: { subject: 'Детали', final_rate: '12', delivery: 'Через день' },
  markup: '2',
  vat_condition: { value: 'НДС 10%', status: 'explicit' },
  public_text: { revision: 1, stale: false, preview: 'Текст для получателя' },
  client_comment: { revision: null, text: '' },
  operator_review: { revision: null, accepted: false, stale: false },
  unknown: ['identity_review'],
  match: 'possible',
  version: 'v1',
  message_id: 7,
  documents: [],
  company_documents: [],
}
function mount(data: ComponentProps<typeof OfferCard>['card'] = card) {
  return render(
    <QueryClientProvider client={createPortalQueryClient()}>
      <ul>
        <OfferCard card={data} onSaved={vi.fn()} onUpdated={vi.fn()} />
      </ul>
    </QueryClientProvider>,
  )
}
beforeEach(() => {
  sessionStorage.clear()
  get.mockReset()
  get.mockResolvedValue({ data: { values: ['не указан', 'НДС 10%'] } })
})
test('shows compact facts and reveals all existing actions using keyboard', async () => {
  mount()
  const summary = screen.getByText('Пример', { selector: 'strong' }).closest('summary')!
  const disclosure = summary.closest('details')!
  expect(disclosure).not.toHaveAttribute('open')
  expect(within(summary).getByText(/Источник · Telegram/)).toBeInTheDocument()
  expect(within(summary).getByText('Детали')).toBeInTheDocument()
  expect(within(summary).getByText('12 %')).toBeInTheDocument()
  expect(within(summary).queryByText(/ИНН указан; внешняя проверка не зафиксирована/)).not.toBeInTheDocument()
  expect(within(summary).queryByText(/Требует проверки/)).not.toBeInTheDocument()
  expect(within(summary).getByText(/Текст для получателя/)).toBeInTheDocument()
  summary.focus()
  await userEvent.keyboard('{Enter}')
  expect(disclosure).toHaveAttribute('open')
  expect(screen.getByText('Просмотреть карточку')).toBeVisible()
  expect(screen.getByRole('button', { name: 'Открыть исходное сообщение' })).toBeVisible()
  expect(screen.getByRole('button', { name: 'Загрузить файлы' })).toBeVisible()
  expect(screen.getByLabelText('Комментарий для клиента')).toBeVisible()
})
test('shows the request type in the compact card: receive payment by default, send payment when set', () => {
  const first = mount()
  const summary = screen.getByText('Пример', { selector: 'strong' }).closest('summary')!
  expect(within(summary).getByTitle('Тип запроса')).toHaveTextContent('Получить оплату')
  first.unmount()
  mount({ ...card, request_type: 'send_payment' })
  const next = screen.getByText('Пример', { selector: 'strong' }).closest('summary')!
  expect(within(next).getByTitle('Тип запроса')).toHaveTextContent('Отправить оплату')
  expect(within(next).queryByText(/Получить оплату/)).not.toBeInTheDocument()
  // the mark is internal: it is not a part of the text that is sent
  expect(within(next).getByText(/Текст для получателя/)).not.toHaveTextContent(/оплату/)
})
test('keeps an unsaved draft when the card is collapsed and reopened', async () => {
  mount()
  const summary = screen.getByText('Пример', { selector: 'strong' }).closest('summary')!
  await userEvent.click(summary)
  await userEvent.type(screen.getByLabelText('Комментарий для клиента'), 'Черновик')
  await userEvent.click(summary)
  expect(summary.closest('details')).not.toHaveAttribute('open')
  await userEvent.click(summary)
  expect(screen.getByLabelText('Комментарий для клиента')).toHaveValue('Черновик')
  expect(screen.getByRole('button', { name: 'Сохранить поля' })).toBeEnabled()
})
test('keeps unknown and stale values explicit in the compact view', () => {
  mount({
    ...card,
    inn: null,
    inn_status: 'missing',
    source_platform: 'other',
    terms: {},
    client_fields: {},
    markup: null,
    vat_condition: { value: null, status: 'conflict' },
    public_text: { revision: null, stale: true, preview: 'Устаревшие условия' },
    unknown: ['other'],
    match: 'possible',
  })
  const summary = screen.getByText('Пример', { selector: 'strong' }).closest('summary')!
  expect(within(summary).getByText(/мессенджер не указан/)).toBeInTheDocument()
  expect(within(summary).getAllByText(/не согласована/)).toHaveLength(2)
  expect(within(summary).getByText(/есть расхождение/)).toBeInTheDocument()
  expect(within(summary).getByText(/Текст устарел/)).toBeInTheDocument()
})

test('does not present source price as agreed when final_rate is unknown', () => {
  mount({ ...card, terms: { price: '10' }, client_fields: {}, final_rate: null, markup: null })
  const summary = screen.getByText('Пример', { selector: 'strong' }).closest('summary')!
  expect(within(summary).getAllByText('не согласована')).toHaveLength(2)
  expect(within(summary).queryByText('10')).not.toBeInTheDocument()
})
test('marks a stored markup as previous when the final price is manual', () => {
  mount()
  expect(screen.getByText('Пример', { selector: 'strong' }).closest('summary')!).toHaveTextContent(
    'Прежняя наценка: 2 п.п.',
  )
})

test('Space toggles the accessible summary and its facts remain in its text', async () => {
  mount()
  const summary = screen.getByText('Пример', { selector: 'strong' }).closest('summary')!
  expect(summary).not.toHaveAttribute('aria-label')
  expect(summary).toHaveTextContent('Источник · Telegram')
  expect(summary).toHaveTextContent('Цена: 12 %')
  summary.focus()
  await userEvent.keyboard(' ')
  expect(summary.closest('details')).toHaveAttribute('open')
  await userEvent.keyboard(' ')
  expect(summary.closest('details')).not.toHaveAttribute('open')
})
test('summarizes invoice number, subject and amount with currency', () => {
  mount({
    ...card,
    offer_type: 'invoice',
    invoice: { number: '42', subject: 'Материалы', amount: '500', currency: 'RUB' },
  })
  expect(screen.getByText('Пример', { selector: 'strong' }).closest('summary')).toHaveTextContent(
    'Счёт № 42 · Предмет: Материалы · Сумма: 500 RUB',
  )
})

test.each([
  { company_vat: { value: 'Без НДС', conflict: false }, expected: 'НДС компании: Без НДС' },
  { company_vat: { value: null, conflict: true }, expected: 'НДС компании: есть расхождение' },
  { company_vat: { value: null, conflict: false }, expected: 'НДС компании: не указан' },
])('shows company VAT independently from offer VAT with no client text', ({ company_vat, expected }) => {
  mount({ ...card, company_vat, public_text: null })
  const summary = screen.getByText('Пример', { selector: 'strong' }).closest('summary')!
  expect(summary).toHaveTextContent(expected)
  expect(summary).toHaveTextContent('НДС предложения: НДС 10%')
})

test('summary removes only exact duplicate facts and keeps saved text intact', async () => {
  const preview =
    'Пример — ИНН 1234567890\nСветофор: 🟢 зелёный\nЦена: 12%\nНДС: 10%\nВыдача: Через день\nОсобое условие\nКомментарий: Проверить\nвторую строку'
  mount({
    ...card,
    company_vat: { value: 'НДС 10%', conflict: false },
    public_text: { revision: 1, stale: false, preview },
    client_comment: { revision: 1, text: 'Проверить\nвторую строку' },
  })
  const summary = screen.getByText('Пример', { selector: 'strong' }).closest('summary')!
  const text = summary.textContent!
  expect(text).toContain('Особое условие')
  expect(text.match(/Комментарий:/g)).toHaveLength(1)
  expect(text).not.toContain('Светофор: 🟢 зелёный')
  expect(text).not.toContain('Цена: 12%')
  expect(text).not.toContain('НДС: 10%')
  expect(text).not.toContain('Комментарий в тексте отличается')
  await userEvent.click(summary)
  await userEvent.click(screen.getByText('Просмотреть карточку'))
  expect([...document.querySelectorAll('dd.trading-text')].some((node) => node.textContent === preview)).toBe(true)
})
test('summary preserves conflicting and custom text with explicit warnings', () => {
  const preview = 'Иная шапка\nСветофор: 🔴 красный\nЦена: 11%\nНДС: 20%\nВыдача: Сегодня\nКомментарий: Старый текст'
  mount({
    ...card,
    company_vat: { value: 'НДС 10%', conflict: true },
    public_text: { revision: null, stale: true, preview },
    client_comment: { revision: 2, text: 'Новый текст' },
  })
  const summary = screen.getByText('Пример', { selector: 'strong' }).closest('summary')!
  expect(summary).toHaveTextContent('Текст устарел')
  expect(summary).toHaveTextContent('Иная шапка')
  expect(summary).toHaveTextContent('Светофор: 🔴 красный')
  expect(summary).toHaveTextContent('Цена: 11%')
  expect(summary).toHaveTextContent('НДС: 20%')
  expect(summary).toHaveTextContent('Светофор в тексте отличается')
  expect(summary).toHaveTextContent('Комментарий в тексте отличается')
  expect(summary).toHaveTextContent('Комментарий: Новый текст')
})
