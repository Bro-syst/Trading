import { render as rtlRender, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { CardEditor } from './CardEditor'
import { QueryClientProvider } from '@tanstack/react-query'
import { createPortalQueryClient } from '@/core/query/createPortalQueryClient'
import type { ReactElement } from 'react'
const render = (ui: ReactElement) =>
  rtlRender(<QueryClientProvider client={createPortalQueryClient()}>{ui}</QueryClientProvider>)
const { get, post } = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }))
vi.mock('@/core/api/apiClient', () => ({ apiClient: { get, post } }))
const identity = vi.hoisted(() => ({ clientAccountId: 'a', userId: 'u' }))
vi.mock('@/core/auth/useAuth', () => ({ useAuth: () => ({ user: identity }) }))
const card = {
  term_id: 1,
  company: 'Компания',
  inn: null,
  source_chat: 'Чат',
  date: '2026-11-20',
  offer_type: 'company',
  terms: {},
  client_fields: { subject: 'Прежнее', final_rate: '10', delivery: 'Через день' },
  unknown: [],
  match: 'full',
  version: 'v1',
  public_text: { revision: 5 },
  client_comment: { revision: 6 },
  operator_review: { revision: null },
}
const current = {
  ...card,
  version: 'v2',
  client_fields: { ...card.client_fields, subject: 'Другое' },
  terms: { conditions: 'Актуальные условия' },
  unknown: ['source_missing_or_changed', 'future_reason'],
  public_text: { revision: 7, stale: true, preview: 'Актуальный текст' },
}
beforeEach(() => {
  identity.userId = 'u'
  identity.clientAccountId = 'a'
  sessionStorage.clear()
  get.mockReset()
  post.mockReset()
  get.mockImplementation((url: string) =>
    Promise.resolve({
      data: url.includes('vat-options')
        ? { values: ['не указан', 'НДС 10%'] }
        : url.includes('product-groups')
          ? { groups: [] }
          : { results: [] },
    }),
  )
})
test('sends only changed fields with exact card revisions and returns success', async () => {
  const onSaved = vi.fn()
  post.mockResolvedValue({ data: { item: current } })
  render(<CardEditor card={card} onSaved={onSaved} />)
  await userEvent.clear(screen.getByLabelText('Назначение'))
  await userEvent.type(screen.getByLabelText('Назначение'), 'Новое')
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить поля' }))
  await waitFor(() => expect(onSaved).toHaveBeenCalled())
  expect(post).toHaveBeenCalledWith(
    '/api/client/v1/trading/terms/1/card',
    {
      date: card.date,
      version: 'v1',
      public_revision: 5,
      comment_revision: 6,
      review_revision: null,
      changes: { client_fields: { subject: 'Новое' } },
    },
    { skipAuthRefresh: true },
  )
})
test('the request type is the first field, defaults to receive payment and is sent alone when changed', async () => {
  const onSaved = vi.fn()
  post.mockResolvedValue({ data: { item: { ...current, request_type: 'send_payment' } } })
  render(<CardEditor card={card} onSaved={onSaved} />)
  const select = screen.getByLabelText('Тип запроса')
  expect(select).toHaveValue('receive_payment')
  expect(select.closest('form')!.querySelector('select, input')).toBe(select)
  expect(screen.getByRole('button', { name: 'Сохранить поля' })).toBeDisabled()
  await userEvent.selectOptions(select, 'send_payment')
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить поля' }))
  await waitFor(() => expect(onSaved).toHaveBeenCalled())
  expect(post).toHaveBeenCalledWith(
    '/api/client/v1/trading/terms/1/card',
    {
      date: card.date,
      version: 'v1',
      public_revision: 5,
      comment_revision: 6,
      review_revision: null,
      changes: { request_type: 'send_payment' },
    },
    { skipAuthRefresh: true },
  )
})
test('choosing the saved request type again leaves nothing to save', async () => {
  render(<CardEditor card={{ ...card, request_type: 'send_payment' }} onSaved={vi.fn()} />)
  const select = screen.getByLabelText('Тип запроса')
  expect(select).toHaveValue('send_payment')
  await userEvent.selectOptions(select, 'receive_payment')
  expect(screen.getByRole('button', { name: 'Сохранить поля' })).toBeEnabled()
  await userEvent.selectOptions(select, 'send_payment')
  expect(screen.getByRole('button', { name: 'Сохранить поля' })).toBeDisabled()
})
test.each([{ status: 409 }, { kind: 'network' }, { status: 500 }])(
  'blocks repeat until fresh unfiltered card and explicit comparison: %o',
  async (error) => {
    post.mockRejectedValueOnce(error).mockResolvedValueOnce({ data: { item: current } })
    get.mockResolvedValue({ data: { results: [current] } })
    const onSaved = vi.fn()
    render(<CardEditor card={card} onSaved={onSaved} />)
    await userEvent.clear(screen.getByLabelText('Назначение'))
    await userEvent.type(screen.getByLabelText('Назначение'), 'Новое')
    await userEvent.click(screen.getByRole('button', { name: 'Сохранить поля' }))
    await waitFor(() => expect(screen.getByRole('button', { name: 'Сохранить поля' })).toBeDisabled())
    expect(screen.getByLabelText('Назначение')).toHaveValue('Новое')
    await userEvent.click(screen.getByRole('button', { name: 'Обновить карточку для сверки' }))
    expect((await screen.findAllByText('Другое')).length).toBeGreaterThan(0)
    expect(screen.getByText('Актуальные условия')).toBeInTheDocument()
    expect(
      screen.getByText(/исходное сообщение отсутствует или изменено, требуется дополнительная проверка/),
    ).toBeInTheDocument()
    expect(screen.getByText('Актуальный текст')).toBeInTheDocument()
    expect(screen.getByText(/Сохранённый текст может устареть/)).toBeInTheDocument()
    expect(get).toHaveBeenCalledWith('/api/client/v1/trading/search', { params: { date: card.date } })
    expect(post).toHaveBeenCalledTimes(1)
    await userEvent.click(screen.getByRole('button', { name: 'Сверил данные и продолжить' }))
    expect(screen.getByLabelText('Назначение')).toHaveValue('Новое')
    await userEvent.click(screen.getByRole('button', { name: 'Сохранить поля' }))
    await waitFor(() => expect(onSaved).toHaveBeenCalled())
    expect(post.mock.calls[1][1]).toMatchObject({
      version: 'v2',
      public_revision: 7,
      changes: { client_fields: { subject: 'Новое' } },
    })
  },
)
test('retains locked draft across reload and does not re-enable when card is withdrawn', async () => {
  post.mockRejectedValue({ kind: 'network' })
  get.mockResolvedValue({ data: { results: [] } })
  const view = render(<CardEditor card={card} onSaved={vi.fn()} />)
  await userEvent.clear(screen.getByLabelText('Назначение'))
  await userEvent.type(screen.getByLabelText('Назначение'), 'Новое')
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить поля' }))
  await screen.findByText(/Сохранение не подтверждено/)
  view.unmount()
  render(<CardEditor card={card} onSaved={vi.fn()} />)
  expect(screen.getByLabelText('Назначение')).toHaveValue('Новое')
  expect(screen.getByRole('button', { name: 'Сохранить поля' })).toBeDisabled()
  await userEvent.click(screen.getByRole('button', { name: 'Обновить карточку для сверки' }))
  expect(await screen.findByText(/Предложение недоступно/)).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Сверил данные и продолжить' })).not.toBeInTheDocument()
})
test('clear is sent as null and duplicate clicks produce one request', async () => {
  let complete!: (value: unknown) => void
  post.mockImplementation(
    () =>
      new Promise((resolve) => {
        complete = resolve
      }),
  )
  const done = vi.fn()
  render(<CardEditor card={card} onSaved={done} />)
  await userEvent.clear(screen.getByLabelText('Назначение'))
  await userEvent.dblClick(screen.getByRole('button', { name: 'Сохранить поля' }))
  expect(post).toHaveBeenCalledTimes(1)
  expect(post.mock.calls[0][1].changes.client_fields).toEqual({ subject: null })
  complete({ data: { item: current } })
  await waitFor(() => expect(done).toHaveBeenCalled())
})

test('after unmount during save, a successful response leaves the draft locked for reconciliation', async () => {
  let complete!: (value: unknown) => void
  post.mockImplementation(
    () =>
      new Promise((resolve) => {
        complete = resolve
      }),
  )
  const onSaved = vi.fn()
  const view = render(<CardEditor card={card} onSaved={onSaved} />)
  await userEvent.clear(screen.getByLabelText('Назначение'))
  await userEvent.type(screen.getByLabelText('Назначение'), 'Новое')
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить поля' }))
  view.unmount()
  complete({ data: { item: current } })
  await waitFor(() =>
    expect(sessionStorage.getItem('trading-card-draft-v1:a:u:2026-11-20:1')).toContain('"blocked":true'),
  )
  expect(onSaved).not.toHaveBeenCalled()
  render(<CardEditor card={current} onSaved={onSaved} />)
  expect(screen.getByRole('button', { name: 'Сохранить поля' })).toBeDisabled()
  expect(screen.getByLabelText('Назначение')).toHaveValue('Новое')
})
test('uses original conditions as display fallbacks without creating changes', async () => {
  const original = {
    ...card,
    client_fields: {},
    terms: { category: 'Товары', duration_text: 'Завтра' },
    final_rate: '11',
  }
  render(<CardEditor card={original} onSaved={vi.fn()} />)
  expect(screen.getByLabelText('Назначение')).toHaveValue('Товары')
  expect(screen.getByLabelText('Цена для передачи, %')).toHaveValue('11')
  expect(screen.getByRole('option', { name: 'Текущее значение: Завтра' })).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Сохранить поля' })).toBeDisabled()
})

test('does not expose editing for invoices or incomplete revision data', () => {
  const first = render(<CardEditor card={{ ...card, offer_type: 'invoice' }} onSaved={vi.fn()} />)
  expect(screen.queryByRole('button', { name: 'Сохранить поля' })).not.toBeInTheDocument()
  first.unmount()
  render(<CardEditor card={{ ...card, public_text: null }} onSaved={vi.fn()} />)
  expect(screen.queryByRole('button', { name: 'Сохранить поля' })).not.toBeInTheDocument()
})
test('validates numbers and permits clearing or changing delivery and bank details', async () => {
  post.mockResolvedValue({ data: { item: current } })
  const done = vi.fn()
  render(<CardEditor card={card} onSaved={done} />)
  await userEvent.type(screen.getByLabelText('Цена для передачи, %'), 'x')
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить поля' }))
  expect(screen.getByText(/Проверьте цену/)).toBeInTheDocument()
  expect(post).not.toHaveBeenCalled()
  await userEvent.clear(screen.getByLabelText('Цена для передачи, %'))
  await userEvent.type(screen.getByLabelText('Цена для передачи, %'), '12,5')
  await userEvent.type(screen.getByLabelText('БИК'), '123456789')
  await userEvent.type(screen.getByLabelText('Расчётный счёт'), '12345678901234567890')
  await userEvent.selectOptions(screen.getByLabelText('Выдача'), '')
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить поля' }))
  await waitFor(() => expect(done).toHaveBeenCalled())
  expect(post.mock.calls[0][1].changes.client_fields).toEqual({
    final_rate: '12,5',
    bik: '123456789',
    account: '12345678901234567890',
    delivery: null,
  })
})
test('keeps the edit locked after malformed success and refresh failure', async () => {
  post.mockResolvedValue({ data: { item: {} } })
  get.mockRejectedValue(new Error('offline'))
  render(<CardEditor card={card} onSaved={vi.fn()} />)
  await userEvent.clear(screen.getByLabelText('Назначение'))
  await userEvent.type(screen.getByLabelText('Назначение'), 'Новое')
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить поля' }))
  expect(await screen.findByText(/Сохранение не подтверждено/)).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Обновить карточку для сверки' }))
  expect(await screen.findByText(/Не удалось обновить карточку/)).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Сохранить поля' })).toBeDisabled()
})

test('a failed refresh invalidates a previously loaded comparison', async () => {
  post.mockRejectedValue({ status: 409 })
  let searches = 0
  get.mockImplementation((url: string) =>
    url.includes('vat-options')
      ? Promise.resolve({ data: { values: ['не указан', 'НДС 10%'] } })
      : url.includes('product-groups')
        ? Promise.resolve({ data: { groups: [] } })
        : ++searches === 1
          ? Promise.resolve({ data: { results: [current] } })
          : Promise.reject(new Error('offline')),
  )
  render(<CardEditor card={card} onSaved={vi.fn()} />)
  await userEvent.type(screen.getByLabelText('Назначение'), 'X')
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить поля' }))
  await screen.findByText(/Сохранение отклонено или данные изменились/)
  await userEvent.click(screen.getByRole('button', { name: 'Обновить карточку для сверки' }))
  expect(await screen.findByRole('button', { name: 'Сверил данные и продолжить' })).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Обновить карточку для сверки' }))
  expect(await screen.findByText(/Не удалось обновить карточку/)).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Сверил данные и продолжить' })).not.toBeInTheDocument()
})
test('draft and blocked operation are isolated by user', async () => {
  post.mockRejectedValue({ kind: 'network' })
  const view = render(<CardEditor card={card} onSaved={vi.fn()} />)
  await userEvent.type(screen.getByLabelText('Назначение'), 'X')
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить поля' }))
  await screen.findByText(/Сохранение не подтверждено/)
  view.unmount()
  identity.userId = 'other'
  const other = render(<CardEditor card={card} onSaved={vi.fn()} />)
  expect(screen.getByLabelText('Назначение')).toHaveValue('Прежнее')
  expect(screen.queryByText(/Требуется сверка/)).not.toBeInTheDocument()
  other.unmount()
  identity.userId = 'u'
  render(<CardEditor card={card} onSaved={vi.fn()} />)
  expect(screen.getByLabelText('Назначение')).toHaveValue('ПрежнееX')
  expect(screen.getByText(/Требуется сверка/)).toBeInTheDocument()
})

test('saves fields, comment and review atomically with revisions and untrimmed text', async () => {
  const done = vi.fn()
  post.mockResolvedValue({ data: { item: current } })
  render(<CardEditor card={card} onSaved={done} />)
  await userEvent.clear(screen.getByLabelText('Назначение'))
  await userEvent.type(screen.getByLabelText('Назначение'), 'Новые детали')
  await userEvent.type(screen.getByLabelText('Комментарий для клиента'), '  уточнить сроки  ')
  await userEvent.click(screen.getByRole('checkbox', { name: 'Проверено' }))
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить поля' }))
  await waitFor(() => expect(done).toHaveBeenCalled())
  expect(post.mock.calls[0][1]).toMatchObject({
    version: 'v1',
    public_revision: 5,
    comment_revision: 6,
    review_revision: null,
    changes: { client_fields: { subject: 'Новые детали' }, client_comment: '  уточнить сроки  ', review: true },
  })
})
test('clears a comment and revokes a stale review explicitly, restoring both after reload', async () => {
  const stale = {
    ...card,
    client_comment: { revision: 6, text: 'Старый комментарий' },
    operator_review: { revision: 8, accepted: false, stale: true },
  }
  post.mockRejectedValue({ status: 409 })
  const view = render(<CardEditor card={stale} onSaved={vi.fn()} />)
  expect(screen.getByText(/Проверка устарела после изменения данных/)).toBeInTheDocument()
  await userEvent.clear(screen.getByLabelText('Комментарий для клиента'))
  await userEvent.click(screen.getByRole('button', { name: 'Отменить прежнюю отметку' }))
  view.unmount()
  render(<CardEditor card={stale} onSaved={vi.fn()} />)
  expect(screen.getByLabelText('Комментарий для клиента')).toHaveValue('')
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить поля' }))
  await screen.findByText(/Сохранение отклонено или данные изменились/)
  expect(post.mock.calls[0][1].changes).toEqual({ client_comment: '', review: false })
  expect(screen.getByLabelText('Комментарий для клиента')).toBeDisabled()
})
test('refresh shows latest review and comment while preserving conflicting input', async () => {
  const previous = {
    ...card,
    client_comment: { revision: 6, text: 'Старый' },
    operator_review: { revision: 2, accepted: true, stale: false },
  }
  const fresh = {
    ...current,
    client_comment: { revision: 9, text: 'Серверный комментарий' },
    operator_review: { revision: 10, accepted: false, stale: true },
  }
  post.mockRejectedValue({ status: 409 })
  get.mockResolvedValue({ data: { results: [fresh] } })
  render(<CardEditor card={previous} onSaved={vi.fn()} />)
  await userEvent.clear(screen.getByLabelText('Комментарий для клиента'))
  await userEvent.type(screen.getByLabelText('Комментарий для клиента'), 'Мой комментарий')
  await userEvent.click(screen.getByRole('checkbox', { name: 'Проверено' }))
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить поля' }))
  await screen.findByText(/Сохранение отклонено или данные изменились/)
  await userEvent.click(screen.getByRole('button', { name: 'Обновить карточку для сверки' }))
  expect(await screen.findByText('Серверный комментарий')).toBeInTheDocument()
  expect(screen.getByText('Проверка устарела.')).toBeInTheDocument()
  expect(screen.getByLabelText('Комментарий для клиента')).toHaveValue('Мой комментарий')
  expect(screen.getByRole('checkbox', { name: 'Проверено' })).not.toBeChecked()
})

test('saves rate, markup and VAT atomically without losing manual price override', async () => {
  const priced = {
    ...card,
    terms: { rate: '10', vat: 'НДС 10%' },
    markup: '1',
    vat_condition: { value: 'НДС 10%', status: 'inferred' },
  }
  const done = vi.fn()
  post.mockResolvedValue({ data: { item: current } })
  render(<CardEditor card={priced} onSaved={done} />)
  expect(await screen.findByRole('option', { name: /Текущее значение: НДС 10% · определено/ })).toBeInTheDocument()
  await userEvent.clear(screen.getByLabelText('Исходная ставка, %'))
  await userEvent.type(screen.getByLabelText('Исходная ставка, %'), '12,5')
  await userEvent.clear(screen.getByLabelText('Наценка, п.п.'))
  await userEvent.type(screen.getByLabelText('Наценка, п.п.'), '-2')
  await userEvent.selectOptions(screen.getByLabelText('НДС предложения'), 'не указан')
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить поля' }))
  await waitFor(() => expect(done).toHaveBeenCalled())
  expect(post.mock.calls[0][1]).toMatchObject({
    version: 'v1',
    changes: { source_rate: '12,5', markup: '-2', vat_condition: 'не указан' },
  })
  expect(post.mock.calls[0][1].changes.client_fields).toBeUndefined()
})
test('supports explicit zero markup and clearing a rate, but disallows markup without rate', async () => {
  const priced = { ...card, terms: { rate: '10' }, markup: '1', vat_condition: { value: null, status: 'unknown' } }
  const done = vi.fn()
  post.mockResolvedValue({ data: { item: current } })
  const view = render(<CardEditor card={priced} onSaved={done} />)
  await userEvent.clear(screen.getByLabelText('Наценка, п.п.'))
  await userEvent.type(screen.getByLabelText('Наценка, п.п.'), '0')
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить поля' }))
  await waitFor(() => expect(done).toHaveBeenCalled())
  expect(post.mock.calls[0][1].changes.markup).toBe('0')
  view.unmount()
  sessionStorage.clear()
  post.mockClear()
  render(<CardEditor card={priced} onSaved={done} />)
  await userEvent.clear(screen.getByLabelText('Исходная ставка, %'))
  expect(screen.getByLabelText('Наценка, п.п.')).toBeDisabled()
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить поля' }))
  await waitFor(() => expect(post).toHaveBeenCalled())
  expect(post.mock.calls[0][1].changes).toEqual({ source_rate: null })
})
test('server rejection preserves rate and VAT draft for explicit comparison', async () => {
  const priced = { ...card, terms: { rate: '10' }, vat_condition: { value: 'НДС 10%', status: 'explicit' } }
  post.mockRejectedValue({ status: 409 })
  get.mockImplementation((url: string) =>
    Promise.resolve({
      data: url.includes('vat-options') ? { values: ['не указан', 'НДС 10%'] } : { results: [priced] },
    }),
  )
  render(<CardEditor card={priced} onSaved={vi.fn()} />)
  await within(screen.getByLabelText('НДС предложения')).findByRole('option', { name: 'не указан' })
  await userEvent.clear(screen.getByLabelText('Исходная ставка, %'))
  await userEvent.type(screen.getByLabelText('Исходная ставка, %'), '11')
  await userEvent.selectOptions(screen.getByLabelText('НДС предложения'), 'не указан')
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить поля' }))
  expect(await screen.findByText(/Сохранение отклонено или данные изменились/)).toBeInTheDocument()
  expect(screen.getByLabelText('Исходная ставка, %')).toHaveValue('11')
  expect(screen.getByLabelText('НДС предложения')).toHaveValue('не указан')
  expect(screen.getByRole('button', { name: 'Сохранить поля' })).toBeDisabled()
})
test('does not classify unchanged VAT and validates rate before a write', async () => {
  const priced = { ...card, terms: { rate: '10' }, vat_condition: { value: 'НДС 10%', status: 'explicit' } }
  render(<CardEditor card={priced} onSaved={vi.fn()} />)
  await within(screen.getByLabelText('НДС предложения')).findByRole('option', { name: 'НДС 10%' })
  await userEvent.selectOptions(screen.getByLabelText('НДС предложения'), 'НДС 10%')
  expect(screen.getByRole('button', { name: 'Сохранить поля' })).toBeDisabled()
  await userEvent.clear(screen.getByLabelText('Исходная ставка, %'))
  await userEvent.type(screen.getByLabelText('Исходная ставка, %'), '-1')
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить поля' }))
  expect(screen.getByText(/Исходная ставка должна быть/)).toBeInTheDocument()
  expect(post).not.toHaveBeenCalled()
})

test('catalogue failure keeps unrelated edits available and retry restores VAT choices', async () => {
  get.mockRejectedValueOnce(new Error('offline'))
  render(<CardEditor card={card} onSaved={vi.fn()} />)
  expect(await screen.findByText(/Не удалось загрузить условия НДС/)).toBeInTheDocument()
  expect(screen.getByLabelText('НДС предложения')).toBeDisabled()
  await userEvent.type(screen.getByLabelText('Назначение'), 'X')
  expect(screen.getByRole('button', { name: 'Сохранить поля' })).toBeEnabled()
  get.mockResolvedValueOnce({ data: { values: ['не указан', 'НДС 10%'] } })
  await userEvent.click(screen.getByRole('button', { name: 'Повторить НДС' }))
  expect(
    await within(screen.getByLabelText('НДС предложения')).findByRole('option', { name: 'НДС 10%' }),
  ).toBeInTheDocument()
})
test('clearing rate after changing markup is rejected before sending', async () => {
  render(<CardEditor card={{ ...card, terms: { rate: '10' }, markup: '1' }} onSaved={vi.fn()} />)
  await userEvent.clear(screen.getByLabelText('Наценка, п.п.'))
  await userEvent.type(screen.getByLabelText('Наценка, п.п.'), '0')
  await userEvent.clear(screen.getByLabelText('Исходная ставка, %'))
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить поля' }))
  expect(screen.getByText('Для наценки укажите число и исходную ставку.')).toBeInTheDocument()
  expect(post).not.toHaveBeenCalled()
})

test('warns when adding a rate may apply previously saved markup', async () => {
  render(<CardEditor card={{ ...card, terms: {}, markup: '2' }} onSaved={vi.fn()} />)
  await userEvent.type(screen.getByLabelText('Исходная ставка, %'), '10')
  expect(screen.getByText(/ранее сохранённая наценка может примениться/)).toBeInTheDocument()
  expect(screen.getByLabelText('Наценка, п.п.')).toHaveValue('2')
})
test('marks unspecified markup and allows explicit confirmation of inferred VAT', async () => {
  const inferred = {
    ...card,
    terms: { rate: '10' },
    markup: null,
    vat_condition: { value: 'НДС 10%', status: 'inferred' },
  }
  post.mockResolvedValue({ data: { item: current } })
  render(<CardEditor card={inferred} onSaved={vi.fn()} />)
  await within(screen.getByLabelText('НДС предложения')).findByRole('option', { name: 'НДС 10%' })
  await userEvent.selectOptions(screen.getByLabelText('НДС предложения'), 'НДС 10%')
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить поля' }))
  await waitFor(() => expect(post).toHaveBeenCalled())
  expect(post.mock.calls[0][1].changes).toEqual({ vat_condition: 'НДС 10%' })
})
