import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClientProvider } from '@tanstack/react-query'
import { createPortalQueryClient } from '@/core/query/createPortalQueryClient'
import { RecipientQueue } from './RecipientQueue'
const api = vi.hoisted(() => ({ get: vi.fn(), identity: { userId: 'u', clientAccountId: 'a' } }))
vi.mock('@/core/api/apiClient', () => ({ apiClient: { get: api.get } }))
vi.mock('@/core/auth/useAuth', () => ({ useAuth: () => ({ user: api.identity }) }))
const counts = { pending: 1, review: 1, sent: 1, excluded: 1, withdrawn: 1 }
const chats = {
  chats: [
    { id: 1, name: 'Получатель', recipient: true, hidden: false, platform: 'telegram', counts },
    { id: 2, name: 'История', recipient: false, hidden: false, platform: null, counts },
    { id: 3, name: 'Скрыт', recipient: true, hidden: true, platform: null, counts },
  ],
  past_dates: [{ date: '2026-11-19', count: 2 }],
}
const item = {
  id: 11,
  term_id: 1,
  company: 'Компания',
  inn: null,
  date: '2026-11-20',
  source_chat: 'Источник',
  status: 'pending',
  reasons: [],
  terms: { category: 'Товар', rate_text: '10%', conditions: 'Условие' },
  offer_type: 'company',
  source_platform: 'telegram',
  source_path: '/secret/path',
  client_fields: { final_rate: '12' },
  markup: '2',
}
const tasks = {
  coverage: 'История неполна',
  tasks: [
    item,
    {
      ...item,
      id: 12,
      company: 'Проверка',
      status: 'review',
      reasons: ['recipient_company_invoice_review'],
      offer_type: 'invoice',
      invoice: { number: '42', subject: 'Материалы', amount: '100', currency: 'RUB' },
    },
    { ...item, id: 13, company: 'Собственное', status: 'excluded', reasons: ['recipient_source_today'] },
    { ...item, id: 14, company: 'Отправлено', status: 'sent' },
    {
      ...item,
      id: 15,
      company: 'Снято',
      status: 'withdrawn',
      withdrawal: { action: 'replace', reason: 'Исправлено', at: '2026-11-20', new_term_id: 4 },
    },
  ],
}
function mount() {
  return render(
    <QueryClientProvider client={createPortalQueryClient()}>
      <RecipientQueue initialDate="2026-11-20" />
    </QueryClientProvider>,
  )
}
beforeEach(() => {
  api.identity.userId = 'u'
  api.get.mockReset()
  api.get.mockImplementation((url: string) => Promise.resolve({ data: url.endsWith('/chats') ? chats : tasks }))
})
test('reads overview and server queue, all five statuses, reasons and type filter', async () => {
  mount()
  expect(await screen.findByText(/ожидают 1, на проверке 1/)).toBeInTheDocument()
  expect(screen.queryByText('Скрыт')).not.toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Получатель' }))
  expect(await screen.findByText('История неполна')).toBeInTheDocument()
  expect(api.get).toHaveBeenCalledWith(
    '/api/client/v1/trading/tasks',
    expect.objectContaining({ params: { date: '2026-11-20', chat_id: 1 } }),
  )
  await userEvent.click(screen.getByText(/Компания · ИНН/))
  expect(screen.getByText(/Назначение: Товар · Цена для передачи: 12/)).toBeInTheDocument()
  expect(document.body).not.toHaveTextContent('/secret/path')
  await userEvent.click(screen.getByRole('tab', { name: 'На проверке · 1' }))
  await userEvent.click(screen.getByText(/Проверка · ИНН/))
  expect(screen.getByText(/компания получателя: счёт требует проверки/)).toBeInTheDocument()
  expect(screen.getByText(/Счёт № 42/)).toBeInTheDocument()
  await userEvent.click(screen.getByRole('tab', { name: 'Исключённые · 1' }))
  await userEvent.click(screen.getByText(/Собственное · ИНН/))
  expect(screen.getByText(/получатель сам прислал предложение/)).toBeInTheDocument()
  await userEvent.click(screen.getByRole('tab', { name: 'Снятые · 1' }))
  await userEvent.click(screen.getByText(/Снято · ИНН/))
  expect(screen.getByText(/Заменено: Исправлено.*новая версия № 4/)).toBeInTheDocument()
  await userEvent.click(screen.getByRole('tab', { name: 'Отправленные · 1' }))
  expect(screen.getByText(/Отправлено · ИНН/)).toBeInTheDocument()
  await userEvent.selectOptions(screen.getByLabelText('Тип предложения в очереди'), 'invoice')
  expect(screen.getByText('В этой вкладке предложений нет.')).toBeInTheDocument()
  expect(screen.getByRole('tab', { name: 'Отправленные · 1' })).toBeInTheDocument()
})
test('inactive recipient remains history only and past date starts a new overview', async () => {
  mount()
  await userEvent.click(await screen.findByRole('button', { name: 'История' }))
  expect(await screen.findByText(/Роль получателя снята/)).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: '2026-11-19 · 2' }))
  await waitFor(() =>
    expect(api.get).toHaveBeenCalledWith(
      '/api/client/v1/trading/chats',
      expect.objectContaining({ params: { date: '2026-11-19' } }),
    ),
  )
  expect(screen.queryByText(/Очередь: История/)).not.toBeInTheDocument()
})
test('errors and retries preserve route boundaries', async () => {
  api.get.mockRejectedValueOnce({ status: 500 })
  mount()
  expect(await screen.findByText(/Не удалось загрузить чаты/)).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Повторить чаты' }))
  await screen.findByRole('button', { name: 'Получатель' })
  api.get.mockRejectedValueOnce({ status: 500 })
  await userEvent.click(screen.getByRole('button', { name: 'Получатель' }))
  expect(await screen.findByText(/Не удалось загрузить очередь/)).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Повторить очередь' }))
  expect(await screen.findByText('История неполна')).toBeInTheDocument()
})
test('old task response cannot replace the newly selected recipient', async () => {
  let finish!: (value: unknown) => void
  api.get.mockImplementation((url: string, options: { params: { chat_id?: number } }) =>
    url.endsWith('/chats')
      ? Promise.resolve({ data: chats })
      : options.params.chat_id === 1
        ? new Promise((resolve) => {
            finish = resolve
          })
        : Promise.resolve({ data: { coverage: 'Вторая очередь', tasks: [] } }),
  )
  mount()
  await userEvent.click(await screen.findByRole('button', { name: 'Получатель' }))
  await userEvent.click(screen.getByRole('button', { name: 'История' }))
  expect(await screen.findByText('Вторая очередь')).toBeInTheDocument()
  finish({ data: tasks })
  await waitFor(() => expect(screen.queryByText('История неполна')).not.toBeInTheDocument())
  expect(screen.getByText('Вторая очередь')).toBeInTheDocument()
})
test('unknown status is visible, not silently dropped', async () => {
  api.get.mockImplementation((url: string) =>
    Promise.resolve({
      data: url.endsWith('/chats')
        ? chats
        : { coverage: 'Покрытие', tasks: [{ ...item, status: 'future', reasons: ['new_reason'] }] },
    }),
  )
  mount()
  await userEvent.click(await screen.findByRole('button', { name: 'Получатель' }))
  const tab = await screen.findByRole('tab', { name: 'Неизвестный статус · 1' })
  await userEvent.click(tab)
  await userEvent.click(screen.getByText(/Компания · ИНН/))
  expect(screen.getByText(/new_reason/)).toBeInTheDocument()
  expect(within(screen.getByRole('tablist')).getByRole('tab', { name: 'Неизвестный статус · 1' })).toHaveAttribute(
    'aria-selected',
    'true',
  )
})

test('shows provenance without sensitive paths and handles comparison and review state', async () => {
  api.get.mockImplementation((url: string) =>
    Promise.resolve({
      data: url.endsWith('/chats')
        ? chats
        : {
            coverage: 'История неполна',
            tasks: [
              {
                ...item,
                field_provenance: {
                  rate: {
                    message_id: 7,
                    source_date: '2026-11-20',
                    attribution: 'указано оператором',
                    quote: 'Ставка 10%',
                    source_path: '/secret/provenance',
                  },
                },
                company_vat: { conflict: true },
                identity_confirmation: { kind: 'document_or_external', source: 'Реестр', at: 'сегодня' },
                comparison: { note: 'Условия сравнимы' },
                acknowledged_reasons: ['terms_review'],
              },
            ],
          },
    }),
  )
  mount()
  await userEvent.click(await screen.findByRole('button', { name: 'Получатель' }))
  await userEvent.click(await screen.findByText(/Компания · ИНН/))
  expect(screen.getByText(/Происхождение Ставка: сообщение 7/)).toHaveTextContent('указано оператором')
  expect(screen.getByText(/Происхождение Ставка: сообщение 7/)).toHaveTextContent('Ставка 10%')
  expect(screen.getByText(/НДС компании: есть расхождение/)).toBeInTheDocument()
  expect(screen.getByText(/Идентификация: документ или внешний источник/)).toBeInTheDocument()
  expect(screen.getByText(/Условия сравнимы/)).toBeInTheDocument()
  expect(screen.getByText(/Часть причин отмечена/)).toBeInTheDocument()
  expect(document.body).not.toHaveTextContent('/secret/provenance')
})
test('refresh and empty overview are explicit', async () => {
  api.get.mockResolvedValue({ data: { chats: [], past_dates: [] } })
  mount()
  expect(await screen.findByText('Активных чатов нет.')).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Обновить чаты' }))
  await waitFor(() => expect(api.get).toHaveBeenCalledTimes(2))
})
test('refreshes selected queue without changing recipient', async () => {
  mount()
  await userEvent.click(await screen.findByRole('button', { name: 'Получатель' }))
  await screen.findByText('История неполна')
  await userEvent.click(screen.getByRole('button', { name: 'Обновить очередь' }))
  await waitFor(() => expect(api.get.mock.calls.filter(([url]) => url.endsWith('/tasks'))).toHaveLength(2))
  expect(screen.getByText(/Очередь: Получатель/)).toBeInTheDocument()
})

test('explicitly cleared subject and delivery stay unknown, without fallback', async () => {
  api.get.mockImplementation((url: string) =>
    Promise.resolve({
      data: url.endsWith('/chats')
        ? chats
        : {
            coverage: 'Покрытие',
            tasks: [
              {
                ...item,
                client_fields: { subject: null, delivery: null },
                terms: { category: 'Старое', delivery: 'Завтра' },
              },
            ],
          },
    }),
  )
  mount()
  await userEvent.click(await screen.findByRole('button', { name: 'Получатель' }))
  await userEvent.click(await screen.findByText(/Компания · ИНН/))
  expect(
    screen.getByText(/Назначение: не указано · Цена для передачи: не указано · Выдача: не указано/),
  ).toBeInTheDocument()
})

test('expanded active task loads current card and withdrawn task never substitutes it', async () => {
  const current = {
    ...item,
    unknown: [],
    match: 'full',
    public_text: { revision: 7, text: 'Текст клиента', preview: 'Текст клиента', stale: true },
  }
  api.get.mockImplementation((url: string) =>
    Promise.resolve({
      data: url.endsWith('/chats') ? chats : url.endsWith('/search') ? { results: [current] } : tasks,
    }),
  )
  mount()
  await userEvent.click(await screen.findByRole('button', { name: 'Получатель' }))
  await userEvent.click(await screen.findByText(/Компания · ИНН/))
  expect(await screen.findByText(/Сохранённый текст может устареть/)).toBeInTheDocument()
  expect(api.get).toHaveBeenCalledWith(
    '/api/client/v1/trading/search',
    expect.objectContaining({ params: { date: '2026-11-20' } }),
  )
  const searchCount = api.get.mock.calls.filter(([url]) => url.endsWith('/search')).length
  await userEvent.click(screen.getByRole('tab', { name: 'Снятые · 1' }))
  await userEvent.click(screen.getByText(/Снято · ИНН/))
  expect(api.get.mock.calls.filter(([url]) => url.endsWith('/search'))).toHaveLength(searchCount)
})
test('failed card load offers retry and absent card is not invented', async () => {
  let count = 0
  api.get.mockImplementation((url: string) => {
    if (url.endsWith('/chats')) return Promise.resolve({ data: chats })
    if (url.endsWith('/tasks')) return Promise.resolve({ data: tasks })
    count++
    return count === 1 ? Promise.reject({ status: 500 }) : Promise.resolve({ data: { results: [] } })
  })
  mount()
  await userEvent.click(await screen.findByRole('button', { name: 'Получатель' }))
  await userEvent.click(await screen.findByText(/Компания · ИНН/))
  expect(await screen.findByText(/Не удалось загрузить карточку/)).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Повторить карточку' }))
  expect(await screen.findByText(/Актуальная активная карточка не найдена/)).toBeInTheDocument()
})

test('unknown offer type is not presented as company', async () => {
  api.get.mockImplementation((url: string) =>
    Promise.resolve({
      data: url.endsWith('/chats') ? chats : { coverage: 'Покрытие', tasks: [{ ...item, offer_type: 'future' }] },
    }),
  )
  mount()
  await userEvent.click(await screen.findByRole('button', { name: 'Получатель' }))
  expect(await screen.findByText(/Компания · ИНН не указано · Неизвестный тип/)).toBeInTheDocument()
})
test('the manage button opens the dialog with the create form on top', async () => {
  mount()
  await userEvent.click(await screen.findByRole('button', { name: 'Управление чатами' }))
  expect(await screen.findByRole('dialog', { name: 'Управление чатами' })).toBeInTheDocument()
  expect(screen.getByLabelText('Название нового чата')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Добавить новый чат' })).not.toBeInTheDocument()
})
