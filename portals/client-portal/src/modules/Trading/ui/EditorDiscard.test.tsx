import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClientProvider } from '@tanstack/react-query'
import { createPortalQueryClient } from '@/core/query/createPortalQueryClient'
import { CardEditor } from './CardEditor'
import { PublicTextEditor } from './PublicTextEditor'
const api = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
  user: { clientAccountId: 'a', userId: 'u' } as { clientAccountId: string; userId: string } | null,
}))
vi.mock('@/core/api/apiClient', () => ({ apiClient: api }))
vi.mock('@/core/auth/useAuth', () => ({ useAuth: () => ({ user: api.user }) }))
const card = {
  term_id: 1,
  company: 'Компания',
  inn: null,
  source_chat: 'Чат',
  date: '2026-11-20',
  offer_type: 'invoice',
  invoice: { id: 3, number: '42', description: 'Первая строка\nВторая строка' },
  terms: {},
  client_fields: { subject: 'Исходное' },
  unknown: [],
  match: 'full',
  version: 'v1',
  public_text: { revision: null, text: 'Исходный\nтекст', preview: 'Исходный текст', stale: false, warnings: [] },
  client_comment: { revision: null, text: '' },
  operator_review: { revision: null, accepted: false },
}
const fresh = {
  ...card,
  version: 'v2',
  client_fields: { subject: 'Серверное' },
  public_text: { ...card.public_text, revision: 8, text: 'Текущий серверный текст' },
}
const cardKey = 'trading-card-draft-v1:a:u:2026-11-20:1'
const textKey = 'trading-public-text-v1:a:u:2026-11-20:1'
const mountCard = () =>
  render(
    <QueryClientProvider client={createPortalQueryClient()}>
      <CardEditor card={card} onSaved={vi.fn()} />
    </QueryClientProvider>,
  )
beforeEach(() => {
  api.user = { clientAccountId: 'a', userId: 'u' }
  sessionStorage.clear()
  api.get.mockReset()
  api.post.mockReset()
  api.get.mockImplementation((url: string) =>
    Promise.resolve({
      data: url.includes('product-groups')
        ? { groups: [] }
        : url.includes('vat-options')
          ? { values: ['не указан'] }
          : { results: [fresh] },
    }),
  )
})
test('invoice description shows and submits multiple lines without flattening', async () => {
  api.post.mockResolvedValue({
    data: {
      item: { ...card, version: 'v2', invoice: { ...card.invoice, description: 'Первая строка\nИзменённая строка' } },
    },
  })
  mountCard()
  const input = screen.getByLabelText('Описание счёта')
  expect(input.tagName).toBe('TEXTAREA')
  expect(input).toHaveValue('Первая строка\nВторая строка')
  fireEvent.change(input, { target: { value: 'Первая строка\nИзменённая строка' } })
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить поля' }))
  await waitFor(() => expect(api.post).toHaveBeenCalled())
  expect(api.post.mock.calls[0][1].changes.invoice).toEqual({ description: 'Первая строка\nИзменённая строка' })
})
test('discard resets only local card changes without a request', async () => {
  mountCard()
  await userEvent.type(screen.getByLabelText('Назначение'), ' ещё')
  expect(sessionStorage.getItem(cardKey)).not.toBeNull()
  await userEvent.click(screen.getByRole('button', { name: 'Отменить несохранённые изменения карточки' }))
  expect(screen.getByLabelText('Назначение')).toHaveValue('Исходное')
  expect(sessionStorage.getItem(cardKey)).toBeNull()
  expect(api.post).not.toHaveBeenCalled()
})
test('unknown card save cannot be discarded before reconciliation and restores fresh data afterwards', async () => {
  api.post.mockRejectedValue({ kind: 'network' })
  mountCard()
  await userEvent.type(screen.getByLabelText('Назначение'), ' ещё')
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить поля' }))
  await screen.findByText(/Сохранение не подтверждено/)
  expect(screen.getByRole('button', { name: 'Отменить несохранённые изменения карточки' })).toBeDisabled()
  expect(sessionStorage.getItem(cardKey)).not.toBeNull()
  await userEvent.click(screen.getByRole('button', { name: 'Обновить карточку для сверки' }))
  await screen.findByRole('button', { name: 'Сверил данные и продолжить' })
  await userEvent.click(screen.getByRole('button', { name: 'Сверил данные и продолжить' }))
  await userEvent.click(screen.getByRole('button', { name: 'Отменить несохранённые изменения карточки' }))
  expect(screen.getByLabelText('Назначение')).toHaveValue('Серверное')
  expect(sessionStorage.getItem(cardKey)).toBeNull()
  expect(api.post).toHaveBeenCalledTimes(1)
})
test('discarding client text restores server text without touching other drafts', async () => {
  sessionStorage.setItem(cardKey, 'другая операция')
  render(<PublicTextEditor card={card} onSaved={vi.fn()} />)
  await userEvent.click(screen.getByText('Редактировать текст для клиента'))
  fireEvent.change(screen.getByLabelText('Текст для клиента'), { target: { value: 'Черновик\nс переносом' } })
  await userEvent.click(screen.getByRole('button', { name: 'Отменить несохранённые изменения текста' }))
  expect(screen.getByLabelText('Текст для клиента')).toHaveValue('Исходный\nтекст')
  expect(sessionStorage.getItem(textKey)).toBeNull()
  expect(sessionStorage.getItem(cardKey)).toBe('другая операция')
  expect(api.post).not.toHaveBeenCalled()
})
test('unknown text save cannot be discarded before reconciliation', async () => {
  api.post.mockRejectedValue({ kind: 'network' })
  render(<PublicTextEditor card={card} onSaved={vi.fn()} />)
  await userEvent.click(screen.getByText('Редактировать текст для клиента'))
  fireEvent.change(screen.getByLabelText('Текст для клиента'), { target: { value: 'Новый текст' } })
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить текст' }))
  await screen.findByText(/Сохранение не подтверждено/)
  expect(screen.getByRole('button', { name: 'Отменить несохранённые изменения текста' })).toBeDisabled()
  expect(sessionStorage.getItem(textKey)).not.toBeNull()
  await userEvent.click(screen.getByRole('button', { name: 'Обновить карточку для сверки текста' }))
  await screen.findByRole('button', { name: 'Сверил данные и продолжить редактирование текста' })
  await userEvent.click(screen.getByRole('button', { name: 'Сверил данные и продолжить редактирование текста' }))
  await userEvent.click(screen.getByRole('button', { name: 'Отменить несохранённые изменения текста' }))
  expect(screen.getByLabelText('Текст для клиента')).toHaveValue('Текущий серверный текст')
  expect(sessionStorage.getItem(textKey)).toBeNull()
  expect(api.post).toHaveBeenCalledTimes(1)
})
test('damaged stored card draft is not removed as a known cancellation', () => {
  sessionStorage.setItem(cardKey, '{')
  mountCard()
  expect(screen.getByRole('button', { name: 'Отменить несохранённые изменения карточки' })).toBeDisabled()
  expect(sessionStorage.getItem(cardKey)).toBe('{')
})
test('a second card cannot overwrite or discard an in-flight draft from the first', async () => {
  let reject!: (error: unknown) => void
  api.post.mockImplementation(
    () =>
      new Promise((_resolve, fail) => {
        reject = fail
      }),
  )
  render(
    <QueryClientProvider client={createPortalQueryClient()}>
      <div data-testid="first">
        <CardEditor card={card} onSaved={vi.fn()} />
      </div>
      <div data-testid="second">
        <CardEditor card={card} onSaved={vi.fn()} />
      </div>
    </QueryClientProvider>,
  )
  const first = within(screen.getByTestId('first'))
  const second = within(screen.getByTestId('second'))
  fireEvent.change(first.getByLabelText('Назначение'), { target: { value: 'Первый ввод' } })
  expect(second.getByLabelText('Назначение')).toBeDisabled()
  await userEvent.click(first.getByRole('button', { name: 'Сохранить поля' }))
  const pending = sessionStorage.getItem(cardKey)
  expect(JSON.parse(pending!).blocked).toBe(true)
  expect(second.getByRole('button', { name: 'Открыть текущий черновик карточки' })).toBeDisabled()
  expect(sessionStorage.getItem(cardKey)).toBe(pending)
  await act(async () => {
    reject({ kind: 'network' })
  })
  expect(second.getByRole('button', { name: 'Открыть текущий черновик карточки' })).toBeEnabled()
  await userEvent.click(second.getByRole('button', { name: 'Открыть текущий черновик карточки' }))
  expect(second.getByLabelText('Назначение')).toHaveValue('Первый ввод')
  expect(second.getByRole('button', { name: 'Отменить несохранённые изменения карточки' })).toBeDisabled()
  expect(sessionStorage.getItem(cardKey)).toBe(pending)
  expect(api.post).toHaveBeenCalledTimes(1)
})
test('a second text editor cannot overwrite an unknown save from the first', async () => {
  let reject!: (error: unknown) => void
  api.post.mockImplementation(
    () =>
      new Promise((_resolve, fail) => {
        reject = fail
      }),
  )
  render(
    <>
      <div data-testid="first">
        <PublicTextEditor card={card} onSaved={vi.fn()} />
      </div>
      <div data-testid="second">
        <PublicTextEditor card={card} onSaved={vi.fn()} />
      </div>
    </>,
  )
  const first = within(screen.getByTestId('first'))
  const second = within(screen.getByTestId('second'))
  await userEvent.click(first.getByText('Редактировать текст для клиента'))
  await userEvent.click(second.getByText('Редактировать текст для клиента'))
  fireEvent.change(first.getByLabelText('Текст для клиента'), { target: { value: 'Первый ввод' } })
  expect(second.getByLabelText('Текст для клиента')).toBeDisabled()
  await userEvent.click(first.getByRole('button', { name: 'Сохранить текст' }))
  const pending = sessionStorage.getItem(textKey)
  expect(JSON.parse(pending!).blocked).toBe(true)
  expect(second.getByRole('button', { name: 'Открыть текущий черновик текста' })).toBeDisabled()
  await act(async () => {
    reject({ status: 409 })
  })
  await userEvent.click(second.getByRole('button', { name: 'Открыть текущий черновик текста' }))
  expect(second.getByLabelText('Текст для клиента')).toHaveValue('Первый ввод')
  expect(second.getByRole('button', { name: 'Отменить несохранённые изменения текста' })).toBeDisabled()
  expect(sessionStorage.getItem(textKey)).toBe(pending)
  expect(api.post).toHaveBeenCalledTimes(1)
})
test.each([
  '{',
  JSON.stringify({ fields: {}, base: {}, blocked: false }),
  JSON.stringify({
    fields: { subject: 42 },
    base: { version: 'v1', public_revision: null, comment_revision: null, review_revision: null },
    blocked: false,
  }),
])('damaged card state %s cannot be overwritten before explicit comparison', async (raw) => {
  sessionStorage.setItem(cardKey, raw)
  mountCard()
  expect(screen.getByRole('alert')).toHaveTextContent('черновик повреждён')
  expect(screen.getByLabelText('Назначение')).toBeDisabled()
  expect(screen.getByRole('button', { name: 'Отменить несохранённые изменения карточки' })).toBeDisabled()
  expect(sessionStorage.getItem(cardKey)).toBe(raw)
  await userEvent.click(screen.getByRole('button', { name: 'Обновить карточку для сверки' }))
  expect(await screen.findByRole('button', { name: 'Сверил данные и продолжить' })).toBeInTheDocument()
})
test('text storage changed without notification cannot be overwritten by stale input', async () => {
  render(<PublicTextEditor card={card} onSaved={vi.fn()} />)
  await userEvent.click(screen.getByText('Редактировать текст для клиента'))
  const other = JSON.stringify({ text: 'Другой черновик', version: 'v1', revision: null, blocked: true })
  sessionStorage.setItem(textKey, other)
  fireEvent.change(screen.getByLabelText('Текст для клиента'), { target: { value: 'Устаревший ввод' } })
  expect(sessionStorage.getItem(textKey)).toBe(other)
  expect(screen.getByLabelText('Текст для клиента')).toBeDisabled()
  expect(screen.getAllByText(/Черновик изменился в другой карточке/).length).toBeGreaterThan(0)
  expect(api.post).not.toHaveBeenCalled()
})
test('text save continues to block reconciliation after unmount until the request settles', async () => {
  let reject!: (error: unknown) => void
  api.post.mockImplementation(
    () =>
      new Promise((_resolve, fail) => {
        reject = fail
      }),
  )
  const view = render(<PublicTextEditor card={card} onSaved={vi.fn()} />)
  await userEvent.click(screen.getByText('Редактировать текст для клиента'))
  fireEvent.change(screen.getByLabelText('Текст для клиента'), { target: { value: 'Ввод в ожидании' } })
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить текст' }))
  view.unmount()
  render(<PublicTextEditor card={card} onSaved={vi.fn()} />)
  await userEvent.click(screen.getByText('Редактировать текст для клиента'))
  expect(screen.getByRole('button', { name: 'Обновить карточку для сверки текста' })).toBeDisabled()
  const snapshot = sessionStorage.getItem(textKey)
  await act(async () => {
    reject({ status: 409 })
  })
  expect(screen.getByRole('button', { name: 'Обновить карточку для сверки текста' })).toBeEnabled()
  expect(sessionStorage.getItem(textKey)).toBe(snapshot)
  expect(api.post).toHaveBeenCalledTimes(1)
})
test('a draft saved for another card does not block a different text editor', async () => {
  const other = { ...card, term_id: 2 }
  render(
    <>
      <div data-testid="first">
        <PublicTextEditor card={card} onSaved={vi.fn()} />
      </div>
      <div data-testid="second">
        <PublicTextEditor card={other} onSaved={vi.fn()} />
      </div>
    </>,
  )
  const first = within(screen.getByTestId('first'))
  const second = within(screen.getByTestId('second'))
  await userEvent.click(first.getByText('Редактировать текст для клиента'))
  await userEvent.click(second.getByText('Редактировать текст для клиента'))
  fireEvent.change(second.getByLabelText('Текст для клиента'), { target: { value: 'Ввод другой карточки' } })
  expect(first.getByLabelText('Текст для клиента')).toBeEnabled()
  fireEvent.change(first.getByLabelText('Текст для клиента'), { target: { value: 'Независимый ввод' } })
  expect(JSON.parse(sessionStorage.getItem(textKey)!).text).toBe('Независимый ввод')
  expect(JSON.parse(sessionStorage.getItem('trading-public-text-v1:a:u:2026-11-20:2')!).text).toBe(
    'Ввод другой карточки',
  )
  expect(first.getByLabelText('Текст для клиента')).toBeEnabled()
})

test('client text editor requires a signed-in owner', () => {
  api.user = null
  render(<PublicTextEditor card={card} onSaved={vi.fn()} />)
  expect(screen.queryByText('Редактировать текст для клиента')).not.toBeInTheDocument()
})

test('discarding card changes tells another editor of the same card that its draft changed', async () => {
  const first = mountCard()
  await userEvent.type(within(first.container).getByLabelText('Назначение'), ' ещё')
  const other = mountCard()
  expect(within(other.container).queryByText(/Черновик изменился в другой карточке/)).not.toBeInTheDocument()
  await userEvent.click(
    within(first.container).getByRole('button', { name: 'Отменить несохранённые изменения карточки' }),
  )
  expect(sessionStorage.getItem(cardKey)).toBeNull()
  expect(await within(other.container).findByText(/Черновик изменился в другой карточке/)).toBeInTheDocument()
})
test('discarding client text tells another editor of the same text that its draft changed', async () => {
  const first = render(<PublicTextEditor card={card} onSaved={vi.fn()} />)
  await userEvent.click(within(first.container).getByText('Редактировать текст для клиента'))
  fireEvent.change(within(first.container).getByLabelText('Текст для клиента'), { target: { value: 'Черновик' } })
  const other = render(<PublicTextEditor card={card} onSaved={vi.fn()} />)
  expect(within(other.container).queryByText(/Черновик изменился в другой карточке/)).not.toBeInTheDocument()
  await userEvent.click(
    within(first.container).getByRole('button', { name: 'Отменить несохранённые изменения текста' }),
  )
  expect(sessionStorage.getItem(textKey)).toBeNull()
  expect(await within(other.container).findByText(/Черновик изменился в другой карточке/)).toBeInTheDocument()
})
