import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClientProvider } from '@tanstack/react-query'
import { createPortalQueryClient } from '@/core/query/createPortalQueryClient'
import { TradingPage } from './TradingPage'

const identity = vi.hoisted(() => ({ userId: 'user-a', clientAccountId: 'account-a' }))
vi.mock('@/core/auth/useAuth', () => ({ useAuth: () => ({ user: identity }) }))
const { get, post } = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }))
vi.mock('@/core/api/apiClient', () => ({ apiClient: { get, post } }))
const card = {
  term_id: 1,
  company: 'Пример',
  inn: null,
  source_chat: 'Чат',
  date: '2026-11-20',
  offer_type: 'invoice',
  terms: {
    category: 'Запчасти',
    rate: '10',
    rate_unit: '%',
    rate_text: '10% по исходнику',
    conditions: 'Без предоплаты',
    restrictions: 'Только Москва',
    rate_type: 'комиссия',
    rate_basis: 'от суммы',
    color: 'green',
    color_source: 'сообщение',
    color_date: '2026-11-20',
    vat: '10%',
    payment: 'перевод',
  },
  client_fields: { bik: '123456789', account: '12345678901234567890' },
  client_comment: { text: 'Уточнить сроки' },
  source_platform: 'telegram',
  final_rate: '12',
  markup: '2',
  vat_condition: { value: 'НДС 10%', status: 'explicit' },
  company_vat: { value: null, conflict: true },
  invoice: {
    number: '42',
    date: '2026-11-19',
    due_date: '2026-11-30',
    subject: 'Материалы',
    vat: 'НДС 10%',
    description: 'Счёт на материалы',
    amount: '500',
    currency: 'RUB',
    field_provenance: {
      amount: { document_id: 4, operator_text: 'Напечатанная сумма', share_url: 'secret-provenance' },
    },
    discrepancies: ['Несовпадение суммы'],
  },
  public_text: { stale: true, preview: 'Проверяемый текст' },
  source_path: '/secret/path',
  documents: [{ share_url: 'secret-token' }],
  unknown: ['category'],
  match: 'possible',
}
function mount() {
  return render(
    <QueryClientProvider client={createPortalQueryClient()}>
      <TradingPage />
    </QueryClientProvider>,
  )
}
afterEach(() => {
  vi.useRealTimers()
})
beforeEach(() => {
  // Fixtures use 2026-11-20 as "today"; pin only Date so timers and waitFor keep working.
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(new Date('2026-11-20T12:00:00'))
  identity.userId = 'user-a'
  identity.clientAccountId = 'account-a'
  get.mockReset()
  post.mockReset()
  sessionStorage.clear()
  get.mockImplementation((url: string) =>
    Promise.resolve({
      data: url.includes('/sources')
        ? { sources: [{ id: 2, name: 'Чат', count: 1 }] }
        : { results: [card], coverage_warning: 'История неполная' },
    }),
  )
})
test('sends date and filters, shows uncertainty and opens the returned card', async () => {
  mount()
  expect(await screen.findByText('История неполная')).toBeInTheDocument()
  expect(screen.getByText('Требует проверки: назначение не указано')).toBeInTheDocument()
  await userEvent.click(screen.getByText('Пример', { selector: 'strong' }).closest('summary')!)
  const cardDetails = screen.getByText('Просмотреть карточку').parentElement!
  await userEvent.click(screen.getByText('Просмотреть карточку'))
  expect(within(cardDetails).getByText('Запчасти')).toBeInTheDocument()
  expect(within(cardDetails).getByText('12 %')).toBeInTheDocument()
  expect(within(cardDetails).getByText('10% по исходнику')).toBeInTheDocument()
  expect(within(cardDetails).getByText('Без предоплаты')).toBeInTheDocument()
  expect(within(cardDetails).getByText('Только Москва')).toBeInTheDocument()
  expect(within(cardDetails).getByText('комиссия / от суммы')).toBeInTheDocument()
  expect(within(cardDetails).getByText(/зелёный · основание: сообщение/)).toBeInTheDocument()
  expect(within(cardDetails).getByText('Указано документов: 1')).toBeInTheDocument()
  expect(within(cardDetails).getByText('Счёт на материалы')).toBeInTheDocument()
  expect(within(cardDetails).getByText('10% / перевод')).toBeInTheDocument()
  expect(within(cardDetails).getByText('123456789')).toBeInTheDocument()
  expect(within(cardDetails).getByText('12345678901234567890')).toBeInTheDocument()
  expect(within(cardDetails).getByText('Уточнить сроки')).toBeInTheDocument()
  expect(within(cardDetails).getByText('Чат · Telegram')).toBeInTheDocument()
  expect(within(cardDetails).getByText('Сумма: документ 4, запись оператора: Напечатанная сумма')).toBeInTheDocument()
  expect(within(cardDetails).getByText('2')).toBeInTheDocument()
  expect(within(cardDetails).getByText(/500 · валюта: RUB/)).toBeInTheDocument()
  expect(within(cardDetails).getByText('Несовпадение суммы')).toBeInTheDocument()
  expect(within(cardDetails).getByText(/Сохранённый текст может устареть/)).toBeInTheDocument()
  expect(within(cardDetails).getByText('Заготовка текста — проверьте.')).toBeInTheDocument()
  expect(screen.queryByText(/secret-token|secret-provenance|secret\/path/)).not.toBeInTheDocument()
  expect(screen.getByRole('heading', { name: /Соответствие фильтрам не установлено/ })).toBeInTheDocument()
  await userEvent.clear(screen.getByLabelText('Дата'))
  await userEvent.type(screen.getByLabelText('Дата'), '2026-11-20')
  await userEvent.selectOptions(await screen.findByLabelText('Источник'), '2')
  await userEvent.type(screen.getByLabelText('Поиск'), 'Пример')
  await userEvent.selectOptions(screen.getByLabelText('Тип предложения'), 'invoice')
  await userEvent.click(screen.getByRole('button', { name: 'Найти' }))
  await waitFor(() =>
    expect(
      get.mock.calls.some(
        ([url]) =>
          url.includes('/search?') &&
          url.includes('date=2026-11-20') &&
          url.includes('source_chat_id=2') &&
          url.includes('offer_type=invoice') &&
          url.includes('q='),
      ),
    ).toBe(true),
  )
})
test('shows an empty result and retains coverage warning', async () => {
  get.mockImplementation((url: string) =>
    Promise.resolve({
      data: url.includes('/sources') ? { sources: [] } : { results: [], coverage_warning: 'История неполная' },
    }),
  )
  mount()
  expect(await screen.findByText('Ничего не найдено за выбранную дату.')).toBeInTheDocument()
  expect(screen.getByText('История неполная')).toBeInTheDocument()
})
test('shows a retryable search error', async () => {
  get.mockImplementation((url: string) =>
    url.includes('/sources') ? Promise.resolve({ data: { sources: [] } }) : Promise.reject(new Error('offline')),
  )
  mount()
  expect(await screen.findByText(/Не удалось загрузить предложения/)).toBeInTheDocument()
  get.mockImplementation((url: string) =>
    Promise.resolve({
      data: url.includes('/sources') ? { sources: [] } : { results: [], coverage_warning: 'История неполная' },
    }),
  )
  await userEvent.click(screen.getByRole('button', { name: 'Повторить' }))
  expect(await screen.findByText('Ничего не найдено за выбранную дату.')).toBeInTheDocument()
})
test('a delayed previous search cannot replace the current results', async () => {
  let resolveOld!: (value: unknown) => void
  get.mockImplementation((url: string) => {
    if (url.includes('/sources')) return Promise.resolve({ data: { sources: [] } })
    if (url.includes('q=old'))
      return new Promise((resolve) => {
        resolveOld = resolve
      })
    if (url.includes('q=new'))
      return Promise.resolve({
        data: { results: [{ ...card, company: 'Новый результат' }], coverage_warning: 'История неполная' },
      })
    return Promise.resolve({ data: { results: [], coverage_warning: 'История неполная' } })
  })
  mount()
  await screen.findByText('Ничего не найдено за выбранную дату.')
  const input = screen.getByLabelText('Поиск')
  await userEvent.type(input, 'old')
  await userEvent.click(screen.getByRole('button', { name: 'Найти' }))
  await waitFor(() => expect(resolveOld).toBeDefined())
  await userEvent.clear(input)
  await userEvent.type(input, 'new')
  await userEvent.click(screen.getByRole('button', { name: 'Найти' }))
  expect(await screen.findByText('Новый результат', { selector: 'strong' })).toBeInTheDocument()
  resolveOld({ data: { results: [{ ...card, company: 'Старый результат' }], coverage_warning: 'История неполная' } })
  await waitFor(() => expect(screen.queryByText('Старый результат', { selector: 'strong' })).not.toBeInTheDocument())
  expect(screen.getByText('Новый результат', { selector: 'strong' })).toBeInTheDocument()
})
test('separates review results and preserves explicit client fields', async () => {
  const manual = {
    ...card,
    company: 'Ручные условия',
    terms: { rate: '8', rate_unit: 'percent', notes: 'Дополнительные условия', color: 'red' },
    client_fields: { subject: 'Согласованное назначение', final_rate: '15', delivery: 'Завтра' },
    unknown: ['invoice_review'],
    match: 'possible',
    public_text: { stale: false },
  }
  const full = {
    ...card,
    term_id: 2,
    company: 'Без замечаний',
    offer_type: 'company',
    terms: { source_rate: '9' },
    client_fields: {},
    invoice: null,
    documents: [],
    unknown: [],
    match: 'full',
  }
  get.mockImplementation((url: string) =>
    Promise.resolve({
      data: url.includes('/sources')
        ? { sources: [] }
        : { results: [manual, full], coverage_warning: 'История неполная' },
    }),
  )
  mount()
  expect(await screen.findByRole('heading', { name: 'Предложения · 1' })).toBeInTheDocument()
  expect(screen.getByRole('heading', { name: 'Предложения с вопросами на проверке · 1' })).toBeInTheDocument()
  expect(screen.getByText('Требует проверки: счёт требует проверки')).toBeInTheDocument()
  await userEvent.click(screen.getByText('Ручные условия', { selector: 'strong' }).closest('summary')!)
  const details = screen.getAllByText('Просмотреть карточку')
  const manualDetails = details[1].parentElement!
  await userEvent.click(details[1])
  expect(within(manualDetails).getByText('Согласованное назначение')).toBeInTheDocument()
  expect(within(manualDetails).getByText('15 %')).toBeInTheDocument()
  expect(within(manualDetails).getByText('Завтра')).toBeInTheDocument()
  expect(within(manualDetails).getByText('Дополнительные условия')).toBeInTheDocument()
  expect(screen.getByText(/красный · основание/)).toBeInTheDocument()
})
test('allows retrying the source catalogue after failure', async () => {
  get.mockImplementation((url: string) =>
    url.includes('/sources')
      ? Promise.reject(new Error('offline'))
      : Promise.resolve({ data: { results: [], coverage_warning: 'История неполная' } }),
  )
  mount()
  expect(await screen.findByText(/Не удалось загрузить источники/)).toBeInTheDocument()
  get.mockImplementation((url: string) =>
    Promise.resolve({
      data: url.includes('/sources')
        ? { sources: [{ id: 2, name: 'Чат', count: 1 }] }
        : { results: [], coverage_warning: 'История неполная' },
    }),
  )
  await userEvent.click(screen.getByRole('button', { name: 'Повторить' }))
  expect(await screen.findByRole('option', { name: 'Чат · 1' })).toBeInTheDocument()
})
test('shows unspecified and conflicting fields without inventing values', async () => {
  const sparse = {
    ...card,
    terms: {
      conditions: { other: 'неструктурированное' },
      restrictions: ['одно', 'два'],
      original_rate: '7',
      rate_unit: 'percent',
    },
    client_fields: {},
    vat_condition: { status: 'conflict' },
    company_vat: { value: 'Без НДС', conflict: false },
    source_platform: null,
    invoice: { discrepancies: [], field_provenance: { other: { share_url: 'private' } } },
    public_text: null,
    documents: [],
    unknown: ['new_reason'],
    match: 'possible',
  }
  get.mockImplementation((url: string) =>
    Promise.resolve({
      data: url.includes('/sources') ? { sources: [] } : { results: [sparse], coverage_warning: 'История неполная' },
    }),
  )
  mount()
  await userEvent.click((await screen.findByText('Пример', { selector: 'strong' })).closest('summary')!)
  await userEvent.click(await screen.findByText('Просмотреть карточку'))
  expect(screen.getByText('Сложное условие — требуется проверка исходника')).toBeInTheDocument()
  expect(screen.getByText('одно; два')).toBeInTheDocument()
  expect(screen.getByText('7')).toBeInTheDocument()
  expect(screen.getByText('Есть расхождение')).toBeInTheDocument()
  expect(within(screen.getByText('Просмотреть карточку').parentElement!).getByText('Без НДС')).toBeInTheDocument()
  expect(screen.getByText(/требуется дополнительная проверка/)).toBeInTheDocument()
  expect(screen.queryByText(/private/)).not.toBeInTheDocument()
})

test('labels saved text and absent invoice provenance', async () => {
  const saved = {
    ...card,
    invoice: { number: '42' },
    public_text: { revision: 5, stale: false, preview: 'Сохранённый текст' },
  }
  get.mockImplementation((url: string) =>
    Promise.resolve({
      data: url.includes('/sources') ? { sources: [] } : { results: [saved], coverage_warning: 'История неполная' },
    }),
  )
  mount()
  await userEvent.click((await screen.findByText('Пример', { selector: 'strong' })).closest('summary')!)
  await userEvent.click(await screen.findByText('Просмотреть карточку'))
  expect(screen.getByText('Сохранённый текст')).toBeInTheDocument()
  expect(screen.queryByText('Заготовка текста — проверьте.')).not.toBeInTheDocument()
  expect(screen.getByText('Происхождение сведений счёта').nextElementSibling).toHaveTextContent('Не указано')
})
test('loads catalogues, validates comparable rates, sends all filters and resets them', async () => {
  get.mockImplementation((url: string) => {
    if (url.includes('/sources')) return Promise.resolve({ data: { sources: [] } })
    if (url.includes('/product-groups')) return Promise.resolve({ data: { groups: ['Стройматериалы'] } })
    if (url.includes('/vat-options')) return Promise.resolve({ data: { values: ['не указан', 'НДС 10%'] } })
    return Promise.resolve({ data: { results: [], coverage_warning: 'История неполная' } })
  })
  mount()
  await screen.findByRole('option', { name: 'Стройматериалы' })
  await userEvent.selectOptions(screen.getByLabelText('Товарная группа'), 'Стройматериалы')
  await screen.findByRole('option', { name: 'не указан' })
  await userEvent.selectOptions(screen.getByLabelText('Условия НДС предложения'), 'не указан')
  await userEvent.type(screen.getByLabelText('Срок не более, календарных дней'), '30')
  await userEvent.type(screen.getByLabelText('Исходная ставка не менее, %'), '5')
  await userEvent.type(screen.getByLabelText('Исходная ставка не более, %'), '15')
  const count = get.mock.calls.filter(([url]) => url.includes('/search?')).length
  await userEvent.click(screen.getByRole('button', { name: 'Найти' }))
  expect(screen.getByRole('alert')).toHaveTextContent('укажите тип и основание ставки')
  expect(get.mock.calls.filter(([url]) => url.includes('/search?'))).toHaveLength(count)
  await userEvent.type(screen.getByLabelText('Тип ставки'), 'комиссия')
  await userEvent.type(screen.getByLabelText('Основание ставки'), 'от суммы')
  await userEvent.click(screen.getByRole('button', { name: 'Найти' }))
  await waitFor(() => {
    const url = get.mock.calls.filter(([path]) => path.includes('/search?')).at(-1)![0] as string
    const params = new URLSearchParams(url.split('?')[1])
    expect(Object.fromEntries(params)).toMatchObject({
      group: 'Стройматериалы',
      vat_condition: 'не указан',
      max_duration: '30',
      min_rate: '5',
      max_rate: '15',
      rate_type: 'комиссия',
      rate_basis: 'от суммы',
    })
  })
  expect(await screen.findByText(/группа Стройматериалы; НДС не указан/)).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Сбросить фильтры' }))
  expect(screen.getByLabelText('Товарная группа')).toHaveValue('')
  expect(screen.getByLabelText('Исходная ставка не менее, %')).toHaveValue(null)
})
test('catalogue failures allow independent retry', async () => {
  get.mockImplementation((url: string) =>
    url.includes('/product-groups') || url.includes('/vat-options')
      ? Promise.reject(new Error('offline'))
      : Promise.resolve({
          data: url.includes('/sources') ? { sources: [] } : { results: [], coverage_warning: 'История неполная' },
        }),
  )
  mount()
  expect(await screen.findByText(/Не удалось загрузить товарные группы/)).toBeInTheDocument()
  expect(await screen.findByText(/Не удалось загрузить условия НДС/)).toBeInTheDocument()
  get.mockImplementation((url: string) =>
    Promise.resolve({
      data: url.includes('/product-groups')
        ? { groups: ['Группа'] }
        : url.includes('/vat-options')
          ? { values: ['не указан'] }
          : url.includes('/sources')
            ? { sources: [] }
            : { results: [], coverage_warning: 'История неполная' },
    }),
  )
  await userEvent.click(screen.getByRole('button', { name: 'Повторить группы' }))
  await userEvent.click(screen.getByRole('button', { name: 'Повторить НДС' }))
  expect(await screen.findByRole('option', { name: 'Группа' })).toBeInTheDocument()
  expect(await screen.findByRole('option', { name: 'не указан' })).toBeInTheDocument()
})
test('repeated search and reset request fresh results for previously visited filters', async () => {
  let searches = 0
  get.mockImplementation((url: string) => {
    if (url.includes('/sources')) return Promise.resolve({ data: { sources: [] } })
    if (url.includes('/product-groups')) return Promise.resolve({ data: { groups: [] } })
    if (url.includes('/vat-options')) return Promise.resolve({ data: { values: [] } })
    searches++
    return Promise.resolve({
      data: { results: [{ ...card, company: `Результат ${searches}` }], coverage_warning: 'История неполная' },
    })
  })
  mount()
  expect(await screen.findByText('Результат 1', { selector: 'strong' })).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Найти' }))
  expect(await screen.findByText('Результат 2', { selector: 'strong' })).toBeInTheDocument()
  await userEvent.type(screen.getByLabelText('Поиск'), 'пример')
  await userEvent.click(screen.getByRole('button', { name: 'Найти' }))
  expect(await screen.findByText('Результат 3', { selector: 'strong' })).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Сбросить фильтры' }))
  expect(await screen.findByText('Результат 4', { selector: 'strong' })).toBeInTheDocument()
  expect(searches).toBe(4)
})
test('reopening the page refreshes the initial search even with a shared cache', async () => {
  const client = createPortalQueryClient()
  let searches = 0
  get.mockImplementation((url: string) => {
    if (url.includes('/sources')) return Promise.resolve({ data: { sources: [] } })
    if (url.includes('/product-groups')) return Promise.resolve({ data: { groups: [] } })
    if (url.includes('/vat-options')) return Promise.resolve({ data: { values: [] } })
    searches++
    return Promise.resolve({
      data: { results: [{ ...card, company: `Открытие ${searches}` }], coverage_warning: 'История неполная' },
    })
  })
  const page = () => (
    <QueryClientProvider client={client}>
      <TradingPage />
    </QueryClientProvider>
  )
  const view = render(page())
  expect(await screen.findByText('Открытие 1', { selector: 'strong' })).toBeInTheDocument()
  view.unmount()
  render(page())
  expect(await screen.findByText('Открытие 2', { selector: 'strong' })).toBeInTheDocument()
  expect(searches).toBe(2)
})

test('creation displays the saved card and refreshes the selected date list', async () => {
  let searches = 0
  get.mockImplementation((url: string) => {
    if (url.includes('/chat-directory'))
      return Promise.resolve({ data: { chats: [{ id: 2, name: 'Чат', hidden: false }] } })
    if (url.includes('/sources')) return Promise.resolve({ data: { sources: [] } })
    if (url.includes('/product-groups')) return Promise.resolve({ data: { groups: [] } })
    if (url.includes('/vat-options')) return Promise.resolve({ data: { values: ['не указан'] } })
    searches++
    // The server holds the created offer once it exists (its notice stays only while the list shows it).
    const created = { ...card, offer_type: 'company', invoice: null }
    return Promise.resolve({ data: { results: searches >= 2 ? [created] : [], coverage_warning: 'История неполная' } })
  })
  post.mockResolvedValue({
    data: {
      item: { ...card, offer_type: 'company', invoice: null },
      term_id: card.term_id,
      invoice_id: null,
      duplicate: false,
    },
  })
  mount()
  await screen.findByText('Ничего не найдено за выбранную дату.')
  await userEvent.click(screen.getByRole('button', { name: 'Новое предложение' }))
  await screen.findByRole('option', { name: 'Чат' })
  await userEvent.selectOptions(screen.getAllByLabelText('Тип предложения')[0], 'company')
  await userEvent.selectOptions(screen.getByLabelText('Чат-источник'), '2')
  await userEvent.type(screen.getByLabelText('Название компании'), 'Пример')
  await userEvent.click(screen.getByRole('button', { name: 'Создать предложение' }))
  expect(await screen.findByText('Предложение создано: Пример')).toBeInTheDocument()
  await waitFor(() => expect(searches).toBe(2))
})

test('shows confirmed result after leaving before response and returning', async () => {
  let complete!: (value: unknown) => void
  get.mockImplementation((url: string) => {
    if (url.includes('/chat-directory'))
      return Promise.resolve({ data: { chats: [{ id: 2, name: 'Чат', hidden: false }] } })
    if (url.includes('/sources')) return Promise.resolve({ data: { sources: [] } })
    if (url.includes('/product-groups')) return Promise.resolve({ data: { groups: [] } })
    if (url.includes('/vat-options')) return Promise.resolve({ data: { values: ['не указан'] } })
    return Promise.resolve({ data: { results: [], coverage_warning: 'История неполная' } })
  })
  post.mockImplementation(
    () =>
      new Promise((resolve) => {
        complete = resolve
      }),
  )
  const view = mount()
  await userEvent.click(screen.getByRole('button', { name: 'Новое предложение' }))
  await screen.findByRole('option', { name: 'Чат' })
  await userEvent.selectOptions(screen.getAllByLabelText('Тип предложения')[0], 'company')
  await userEvent.selectOptions(screen.getByLabelText('Чат-источник'), '2')
  await userEvent.type(screen.getByLabelText('Название компании'), 'Пример')
  await userEvent.click(screen.getByRole('button', { name: 'Создать предложение' }))
  view.unmount()
  complete({
    data: {
      item: { ...card, offer_type: 'company', invoice: null },
      term_id: card.term_id,
      invoice_id: null,
      duplicate: false,
    },
  })
  await waitFor(() => expect(sessionStorage.getItem('trading-create-result-v2:account-a:user-a')).not.toBeNull())
  expect(sessionStorage.getItem('trading-create-pending-v2:account-a:user-a')).toBeNull()
  mount()
  expect(screen.getByText('Предложение создано: Пример')).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Закрыть результат' }))
  expect(sessionStorage.getItem('trading-create-result-v2:account-a:user-a')).toBeNull()
})

test('completion after remount updates the open page and closes the pending form', async () => {
  let complete!: (value: unknown) => void
  get.mockImplementation((url: string) => {
    if (url.includes('/chat-directory'))
      return Promise.resolve({ data: { chats: [{ id: 2, name: 'Чат', hidden: false }] } })
    if (url.includes('/sources')) return Promise.resolve({ data: { sources: [] } })
    if (url.includes('/product-groups')) return Promise.resolve({ data: { groups: [] } })
    if (url.includes('/vat-options')) return Promise.resolve({ data: { values: ['не указан'] } })
    return Promise.resolve({
      data: { results: [{ ...card, offer_type: 'company', invoice: null }], coverage_warning: 'История неполная' },
    })
  })
  post.mockImplementation(
    () =>
      new Promise((resolve) => {
        complete = resolve
      }),
  )
  const view = mount()
  await userEvent.click(screen.getByRole('button', { name: 'Новое предложение' }))
  await screen.findByRole('option', { name: 'Чат' })
  await userEvent.selectOptions(screen.getAllByLabelText('Тип предложения')[0], 'company')
  await userEvent.selectOptions(screen.getByLabelText('Чат-источник'), '2')
  await userEvent.type(screen.getByLabelText('Название компании'), 'Пример')
  await userEvent.click(screen.getByRole('button', { name: 'Создать предложение' }))
  view.unmount()
  mount()
  expect(screen.getByText(/Есть незавершённая попытка/)).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Новое предложение' }))
  expect(screen.getByRole('button', { name: 'Повторить создание' })).toBeInTheDocument()
  complete({
    data: {
      item: { ...card, offer_type: 'company', invoice: null },
      term_id: card.term_id,
      invoice_id: null,
      duplicate: false,
    },
  })
  expect(await screen.findByText('Предложение создано: Пример')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Повторить создание' })).not.toBeInTheDocument()
})

test('confirmed result is visible only to its owner', () => {
  sessionStorage.setItem('trading-create-result-v2:account-a:user-a', JSON.stringify(card))
  identity.userId = 'user-b'
  const view = mount()
  expect(screen.queryByText('Предложение создано: Пример')).not.toBeInTheDocument()
  view.unmount()
  identity.userId = 'user-a'
  mount()
  expect(screen.getByText('Предложение создано: Пример')).toBeInTheDocument()
})

test('opens source from search result without disturbing an editor draft', async () => {
  const editable = {
    ...card,
    offer_type: 'company',
    message_id: 7,
    version: 'v1',
    public_text: { revision: null },
    client_comment: { revision: null, text: '' },
    operator_review: { revision: null, accepted: false, stale: false },
  }
  get.mockImplementation((url: string) =>
    Promise.resolve({
      data: url.includes('/sources')
        ? { sources: [] }
        : url.includes('/product-groups')
          ? { groups: [] }
          : url.includes('/vat-options')
            ? { values: ['не указан'] }
            : url.includes('/messages/7')
              ? {
                  id: 7,
                  text: 'Сообщение источника',
                  date: '2026-11-20',
                  time: null,
                  author: null,
                  chat: 'Чат',
                  platform: null,
                }
              : { results: [editable], coverage_warning: 'История неполная' },
    }),
  )
  mount()
  await screen.findByText('Пример', { selector: 'strong' })
  await userEvent.click(screen.getByText('Пример', { selector: 'strong' }).closest('summary')!)
  await userEvent.type(screen.getByLabelText('Комментарий для клиента'), 'Черновик')
  await userEvent.click(screen.getByRole('button', { name: 'Открыть исходное сообщение' }))
  expect(await screen.findByText('Сообщение источника')).toBeInTheDocument()
  expect(screen.getByLabelText('Комментарий для клиента')).toHaveValue('Черновик')
})

test('in-flight withdrawal disables card editing and file selection', async () => {
  const item = {
    ...card,
    offer_type: 'company',
    invoice: null,
    version: 'v1',
    public_text: { revision: 1 },
    client_comment: { revision: 2 },
    operator_review: { revision: 3 },
    documents: [],
    company_documents: [],
  }
  get.mockImplementation((url: string) =>
    Promise.resolve({
      data: url.includes('/sources')
        ? { sources: [] }
        : url.includes('/product-groups')
          ? { groups: [] }
          : url.includes('/vat-options')
            ? { values: ['не указан'] }
            : { results: [item], coverage_warning: 'История неполная' },
    }),
  )
  post.mockImplementation(() => new Promise(() => {}))
  mount()
  await userEvent.click((await screen.findByText('Пример', { selector: 'strong' })).closest('summary')!)
  await userEvent.click(screen.getByRole('button', { name: 'Снять предложение' }))
  await userEvent.type(screen.getByLabelText('Причина'), 'Причина')
  await userEvent.click(screen.getByRole('button', { name: 'Подтвердить снятие' }))
  await waitFor(() => expect(post).toHaveBeenCalled())
  expect(screen.getByLabelText('Название компании')).toBeDisabled()
  expect(screen.getByLabelText('Файлы компании')).toBeDisabled()
})

test('selects a card in place without opening it and keeps bulk controls in sync', async () => {
  const selectable = {
    ...card,
    version: 'v1',
    public_text: { revision: 1, stale: false },
    client_comment: { revision: 1, text: '' },
  }
  get.mockImplementation((url: string) =>
    Promise.resolve({
      data: url.includes('/sources')
        ? { sources: [] }
        : { results: [selectable], coverage_warning: 'История неполная' },
    }),
  )
  mount()
  const checkbox = await screen.findByRole('checkbox', { name: 'Выбрать предложение Пример, вариант 1' })
  const offer = checkbox.closest('li')!
  expect(within(offer).getByText('Пример', { selector: 'strong' })).toBeInTheDocument()
  expect(offer.querySelector('details')).not.toHaveAttribute('open')
  await userEvent.click(checkbox)
  expect(checkbox).toBeChecked()
  expect(offer.querySelector('details')).not.toHaveAttribute('open')
  expect(screen.getByRole('button', { name: 'Выбрать получателя для предложений' })).toBeEnabled()
  await userEvent.click(screen.getByRole('button', { name: 'Снять выбор предложений' }))
  expect(checkbox).not.toBeChecked()
  await userEvent.click(screen.getByRole('button', { name: 'Выбрать все предложения' }))
  expect(checkbox).toBeChecked()
  const filters = screen.getByText('Дополнительные фильтры').closest('details')!
  expect(filters).not.toHaveAttribute('open')
  await userEvent.click(screen.getByText('Дополнительные фильтры'))
  expect(filters).toHaveAttribute('open')
})

test('a late search result does not discard a selected file and requires explicit refresh', async () => {
  let finish!: (value: unknown) => void
  let searches = 0
  const fileCard = { ...card, offer_type: 'company', version: 'v1', invoice: null, documents: [] }
  const client = createPortalQueryClient()
  get.mockImplementation((url: string) => {
    if (url.includes('/sources')) return Promise.resolve({ data: { sources: [] } })
    if (url.includes('/search?')) {
      searches++
      return searches === 1
        ? Promise.resolve({ data: { results: [fileCard], coverage_warning: 'История неполная' } })
        : new Promise((resolve) => {
            finish = resolve
          })
    }
    return Promise.resolve({ data: url.includes('/product-groups') ? { groups: [] } : { values: [] } })
  })
  render(
    <QueryClientProvider client={client}>
      <TradingPage />
    </QueryClientProvider>,
  )
  await userEvent.click((await screen.findByText('Пример', { selector: 'strong' })).closest('summary')!)
  void client.refetchQueries({ queryKey: ['trading-search'] })
  await waitFor(() => expect(searches).toBe(2))
  const input = screen.getByLabelText('Файлы компании') as HTMLInputElement
  const file = new File(['x'], 'важный.txt')
  await userEvent.upload(input, file)
  finish({ data: { results: [], coverage_warning: 'Обновлено' } })
  expect(await screen.findByText(/они могли измениться/)).toBeInTheDocument()
  expect(input.files?.[0]).toBe(file)
  expect(screen.getByRole('button', { name: 'Загрузить файлы' })).toBeDisabled()
  await userEvent.click(screen.getByRole('button', { name: 'Повторить' }))
  expect(screen.getByText(/перед обновлением предложений/)).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Сбросить выбранные файлы' }))
  expect(screen.getByText('Выбор файлов сброшен.')).toBeInTheDocument()
})

test('closing creation retains the draft and requires an explicit type on a fresh form', async () => {
  get.mockImplementation((url: string) =>
    Promise.resolve({
      data: url.includes('chat-directory')
        ? { chats: [{ id: 2, name: 'Источник', hidden: false }] }
        : url.includes('/sources')
          ? { sources: [] }
          : url.includes('/product-groups')
            ? { groups: [] }
            : url.includes('/vat-options')
              ? { values: ['не указан'] }
              : { results: [], coverage_warning: 'История неполная' },
    }),
  )
  mount()
  await userEvent.click(screen.getByRole('button', { name: 'Новое предложение' }))
  const form = screen.getByRole('heading', { name: 'Новое предложение' }).closest('section')!
  expect(within(form).getByLabelText('Тип предложения')).toHaveValue('')
  expect(within(form).getByLabelText('Тип предложения')).toBeRequired()
  await userEvent.type(within(form).getByLabelText('Название компании'), 'Сохранить ввод')
  await userEvent.selectOptions(within(form).getByLabelText('Тип предложения'), 'company')
  await userEvent.click(within(form).getByRole('button', { name: 'Закрыть форму создания' }))
  await userEvent.click(screen.getByRole('button', { name: 'Новое предложение' }))
  const reopened = screen.getByRole('heading', { name: 'Новое предложение' }).closest('section')!
  expect(within(reopened).getByLabelText('Название компании')).toHaveValue('Сохранить ввод')
  expect(within(reopened).getByLabelText('Тип предложения')).toHaveValue('company')
  expect(post).not.toHaveBeenCalled()
})

test('source toolbar refreshes search and sources but refuses while a card draft exists', async () => {
  mount()
  await screen.findByText('Пример', { selector: 'strong' })
  const sources = () => get.mock.calls.filter(([url]) => url.includes('/sources')).length
  const searches = () => get.mock.calls.filter(([url]) => url.includes('/search?')).length
  const beforeSources = sources()
  const beforeSearches = searches()
  await userEvent.click(screen.getByRole('button', { name: 'Обновить предложения' }))
  await waitFor(() => expect(sources()).toBeGreaterThan(beforeSources))
  await waitFor(() => expect(searches()).toBeGreaterThan(beforeSearches))
  const afterSources = sources()
  const afterSearches = searches()
  const date = (screen.getByLabelText('Дата') as HTMLInputElement).value
  sessionStorage.setItem(`trading-card-draft-v1:account-a:user-a:${date}:1`, '{}')
  await userEvent.click(screen.getByRole('button', { name: 'Обновить предложения' }))
  expect(screen.getByText(/черновиками карточек перед обновлением/)).toBeInTheDocument()
  expect(sources()).toBe(afterSources)
  expect(searches()).toBe(afterSearches)
})

test('refresh allows clean card and public text drafts but blocks damaged or changed snapshots', async () => {
  const current = { ...card, version: 'v1', public_text: { text: 'Текущий текст', revision: 3, stale: false } }
  get.mockImplementation((url: string) =>
    Promise.resolve({
      data: url.includes('/sources')
        ? { sources: [] }
        : url.includes('/product-groups')
          ? { groups: [] }
          : url.includes('/vat-options')
            ? { values: [] }
            : { results: [current], coverage_warning: 'История неполная' },
    }),
  )
  mount()
  await screen.findByText('Пример', { selector: 'strong' })
  const date = (screen.getByLabelText('Дата') as HTMLInputElement).value
  const cardKey = `trading-card-draft-v1:account-a:user-a:${date}:1`
  const textKey = `trading-public-text-v1:account-a:user-a:${date}:1`
  sessionStorage.setItem(
    cardKey,
    JSON.stringify({
      fields: {},
      base: { version: 'v1', public_revision: 3, comment_revision: null, review_revision: null },
      blocked: false,
    }),
  )
  sessionStorage.setItem(textKey, JSON.stringify({ text: 'Текущий текст', version: 'v1', revision: 3, blocked: false }))
  const count = () => get.mock.calls.filter(([url]) => url.includes('/search?')).length
  const before = count()
  await userEvent.click(screen.getByRole('button', { name: 'Обновить предложения' }))
  await waitFor(() => expect(count()).toBeGreaterThan(before))
  sessionStorage.setItem(textKey, JSON.stringify({ text: 'Несохранённый', version: 'v1', revision: 3, blocked: false }))
  const after = count()
  await userEvent.click(screen.getByRole('button', { name: 'Обновить предложения' }))
  expect(screen.getByText(/черновиками карточек перед обновлением/)).toBeInTheDocument()
  expect(count()).toBe(after)
  sessionStorage.removeItem(textKey)
  sessionStorage.setItem(cardKey, '{')
  await userEvent.click(screen.getByRole('button', { name: 'Обновить предложения' }))
  expect(count()).toBe(after)
})

test('refresh applies the chosen date and current filters to both sources and search', async () => {
  mount()
  await screen.findByText('Пример', { selector: 'strong' })
  const date = screen.getByLabelText('Дата')
  await userEvent.clear(date)
  await userEvent.type(date, '2026-11-21')
  await userEvent.type(screen.getByLabelText('Поиск'), 'Новый')
  await userEvent.click(screen.getByRole('button', { name: 'Обновить предложения' }))
  await waitFor(() =>
    expect(
      get.mock.calls.some(([url]) => url.includes('/search?') && url.includes('date=2026-11-21') && url.includes('q=')),
    ).toBe(true),
  )
  expect(
    get.mock.calls.some(
      ([url, config]) => url === '/api/client/v1/trading/sources' && config?.params?.date === '2026-11-21',
    ),
  ).toBe(true)
})

test('refresh accepts a real editor field returned to its original value', async () => {
  const editable = {
    ...card,
    offer_type: 'company',
    invoice: null,
    version: 'v1',
    public_text: { revision: null, text: '', stale: false, preview: '', warnings: [] },
    client_comment: { revision: null, text: '' },
    operator_review: { revision: null, accepted: false, stale: false },
    client_fields: { subject: 'Оригинал' },
    documents: [],
    company_documents: [],
  }
  get.mockImplementation((url: string) =>
    Promise.resolve({
      data: url.includes('/sources')
        ? { sources: [] }
        : url.includes('/product-groups')
          ? { groups: [] }
          : url.includes('/vat-options')
            ? { values: ['не указан'] }
            : { results: [editable], coverage_warning: 'История неполная' },
    }),
  )
  mount()
  await userEvent.click((await screen.findByText('Пример', { selector: 'strong' })).closest('summary')!)
  const field = screen.getAllByLabelText('Назначение').at(-1)!
  await userEvent.type(field, ' изменение')
  await userEvent.clear(field)
  await userEvent.type(field, 'Оригинал')
  const before = get.mock.calls.filter(([url]) => url.includes('/search?')).length
  await userEvent.click(screen.getByRole('button', { name: 'Обновить предложения' }))
  await waitFor(() => expect(get.mock.calls.filter(([url]) => url.includes('/search?')).length).toBeGreaterThan(before))
  expect(screen.queryByText(/черновиками карточек перед обновлением/)).not.toBeInTheDocument()
})

test('refresh compares restored field values against client values and source fallbacks', async () => {
  const editable = {
    ...card,
    offer_type: 'company',
    invoice: null,
    version: 'v1',
    terms: { category: 'Материалы', price: '12', delivery: 'Завтра' },
    final_rate: null,
    client_fields: { bik: null },
    documents: [],
    company_documents: [],
  }
  get.mockImplementation((url: string) =>
    Promise.resolve({
      data: url.includes('/sources')
        ? { sources: [] }
        : url.includes('/product-groups')
          ? { groups: [] }
          : url.includes('/vat-options')
            ? { values: [] }
            : { results: [editable], coverage_warning: 'История неполная' },
    }),
  )
  mount()
  await screen.findByText('Пример', { selector: 'strong' })
  const date = (screen.getByLabelText('Дата') as HTMLInputElement).value
  const key = `trading-card-draft-v1:account-a:user-a:${date}:1`
  const base = { version: 'v1', public_revision: null, comment_revision: null, review_revision: null }
  const count = () => get.mock.calls.filter(([url]) => url.includes('/search?')).length
  sessionStorage.setItem(
    key,
    JSON.stringify({
      fields: { subject: 'Материалы', final_rate: '12', delivery: 'Завтра', bik: '', account: '' },
      base,
      blocked: false,
    }),
  )
  const before = count()
  await userEvent.click(screen.getByRole('button', { name: 'Обновить предложения' }))
  await waitFor(() => expect(count()).toBeGreaterThan(before))
  const after = count()
  sessionStorage.setItem(key, JSON.stringify({ fields: { bik: '123' }, base, blocked: false }))
  await userEvent.click(screen.getByRole('button', { name: 'Обновить предложения' }))
  expect(screen.getByText(/черновиками карточек перед обновлением/)).toBeInTheDocument()
  expect(count()).toBe(after)
  sessionStorage.setItem(
    key,
    JSON.stringify({ fields: { subject: 'Материалы' }, base: { ...base, version: 'old' }, blocked: false }),
  )
  await userEvent.click(screen.getByRole('button', { name: 'Обновить предложения' }))
  expect(count()).toBe(after)
})

test.each([
  [
    { purpose: 'Цель', recipient_rate: 7, delivery_time: 'Позже' },
    null,
    { subject: 'Цель', final_rate: '7', delivery: 'Позже' },
  ],
  [
    { purposes: 'Другая цель', final_rate: '8', duration_text: 'Срок' },
    null,
    { subject: 'Другая цель', final_rate: '8', delivery: 'Срок' },
  ],
  [{ assignment: 'Работы', price: '9', duration: 2 }, null, { subject: 'Работы', final_rate: '9', delivery: '2' }],
  [{}, { subject: 'Оплата' }, { subject: 'Оплата', final_rate: '', delivery: '' }],
])('refresh recognizes equivalent source fallback values %#', async (terms, invoice, fields) => {
  const item = {
    ...card,
    offer_type: invoice ? 'invoice' : 'company',
    terms,
    invoice,
    version: 'v1',
    final_rate: null,
    client_fields: {},
    documents: [],
    company_documents: [],
  }
  get.mockImplementation((url: string) =>
    Promise.resolve({
      data: url.includes('/sources')
        ? { sources: [] }
        : url.includes('/product-groups')
          ? { groups: [] }
          : url.includes('/vat-options')
            ? { values: [] }
            : { results: [item], coverage_warning: 'История неполная' },
    }),
  )
  mount()
  await screen.findByText('Пример', { selector: 'strong' })
  const date = (screen.getByLabelText('Дата') as HTMLInputElement).value
  sessionStorage.setItem(
    `trading-card-draft-v1:account-a:user-a:${date}:1`,
    JSON.stringify({
      fields,
      base: { version: 'v1', public_revision: null, comment_revision: null, review_revision: null },
      blocked: false,
    }),
  )
  const before = get.mock.calls.filter(([url]) => url.includes('/search?')).length
  await userEvent.click(screen.getByRole('button', { name: 'Обновить предложения' }))
  await waitFor(() => expect(get.mock.calls.filter(([url]) => url.includes('/search?')).length).toBeGreaterThan(before))
})
