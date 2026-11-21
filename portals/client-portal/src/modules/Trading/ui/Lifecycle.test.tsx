import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { Lifecycle } from './Lifecycle'
const api = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn(), identity: { userId: 'u', clientAccountId: 'a' } }))
vi.mock('@/core/api/apiClient', () => ({ apiClient: { get: api.get, post: api.post } }))
vi.mock('@/core/auth/useAuth', () => ({ useAuth: () => ({ user: api.identity }) }))
const card = {
  term_id: 1,
  company: 'Компания',
  inn: null,
  source_chat: 'Чат',
  date: '2026-11-20',
  offer_type: 'company',
  terms: {},
  client_fields: {},
  unknown: [],
  match: 'full',
  version: 'v1',
  public_text: { revision: 5 },
  client_comment: { revision: 6 },
  operator_review: { revision: 7 },
}
const withdrawn = {
  term_id: 1,
  company: 'Компания',
  inn: null,
  source_chat: 'Чат',
  date: card.date,
  version: 'v2',
  reopenable: true,
}
const key = 'trading-lifecycle-v1:a:u'
function mount(selected: typeof card | null = card) {
  return render(<Lifecycle date={card.date} selected={selected} onClear={vi.fn()} onUpdated={vi.fn()} />)
}
beforeEach(() => {
  sessionStorage.clear()
  api.identity.userId = 'u'
  api.post.mockReset()
  api.get.mockReset()
  api.get.mockImplementation((url: string) =>
    Promise.resolve({ data: url.endsWith('withdrawn') ? { items: [withdrawn] } : { results: [] } }),
  )
})
test('withdraws with exact revisions, preserves reason, requires comparison', async () => {
  api.post.mockResolvedValue({ data: { term_id: 1, active: false } })
  mount()
  await userEvent.type(screen.getByLabelText('Причина'), ' Источник снял ')
  await userEvent.dblClick(screen.getByRole('button', { name: 'Подтвердить снятие' }))
  await waitFor(() => expect(api.post).toHaveBeenCalledTimes(1))
  expect(api.post).toHaveBeenCalledWith(
    '/api/client/v1/trading/terms/1/lifecycle',
    {
      date: card.date,
      version: 'v1',
      action: 'withdraw',
      reason: 'Источник снял',
      public_revision: 5,
      comment_revision: 6,
      review_revision: 7,
    },
    { skipAuthRefresh: true },
  )
  expect(JSON.parse(sessionStorage.getItem(key)!)).toMatchObject({ confirmed: true, reason: 'Источник снял' })
  await userEvent.click(screen.getByRole('button', { name: 'Сверить активные и снятые' }))
  expect(await screen.findByText(/Сейчас снято/)).toBeInTheDocument()
  expect(api.get).toHaveBeenCalledWith('/api/client/v1/trading/search', { params: { date: card.date } })
  await userEvent.click(screen.getByRole('button', { name: 'Сверил состояние и продолжить' }))
  expect(sessionStorage.getItem(key)).toBeNull()
})
test('lists withdrawn, blocks replaced, sends reopen with null revisions', async () => {
  api.get.mockResolvedValue({
    data: { items: [withdrawn, { ...withdrawn, term_id: 2, company: 'Заменённая', reopenable: false }] },
  })
  api.post.mockResolvedValue({ data: { term_id: 1, active: true } })
  mount(null)
  await userEvent.click(screen.getByRole('button', { name: 'Снятые предложения' }))
  expect(await screen.findByText(/Заменено; восстановление недоступно/)).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Восстановить' }))
  await userEvent.type(screen.getByLabelText('Причина'), 'Уточнили условия')
  await userEvent.click(screen.getByRole('button', { name: 'Подтвердить восстановление' }))
  await waitFor(() => expect(api.post).toHaveBeenCalled())
  expect(api.post.mock.calls[0][1]).toEqual({
    date: card.date,
    version: 'v2',
    action: 'reopen',
    reason: 'Уточнили условия',
    public_revision: null,
    comment_revision: null,
    review_revision: null,
  })
})
test.each([{ status: 409 }, { status: 500 }, { kind: 'network' }, { status: 401 }])(
  'unconfirmed operation persists by owner and never auto-retries %o',
  async (error) => {
    api.post.mockRejectedValue(error)
    const view = mount()
    await userEvent.type(screen.getByLabelText('Причина'), 'Причина')
    await userEvent.click(screen.getByRole('button', { name: 'Подтвердить снятие' }))
    await screen.findByText(/Результат не подтверждён/)
    view.unmount()
    mount(null)
    expect(screen.getByText(/Результат неизвестен или отклонён/)).toBeInTheDocument()
    expect(api.post).toHaveBeenCalledTimes(1)
    expect(JSON.parse(sessionStorage.getItem(key)!)).toMatchObject({ reason: 'Причина', confirmed: false })
    api.identity.userId = 'other'
    const second = mount(null)
    expect(within(second.container).queryByText(/Результат неизвестен или отклонён/)).not.toBeInTheDocument()
  },
)
test('blocks withdraw while card draft exists', async () => {
  sessionStorage.setItem('trading-card-draft-v1:a:u:2026-11-20:1', JSON.stringify({ fields: { subject: 'Черновик' } }))
  mount()
  await userEvent.type(screen.getByLabelText('Причина'), 'Причина')
  await userEvent.click(screen.getByRole('button', { name: 'Подтвердить снятие' }))
  expect(screen.getByText(/Сначала сохраните или отмените изменения карточки/)).toBeInTheDocument()
  expect(api.post).not.toHaveBeenCalled()
})
test('failed or contradictory comparison cannot unlock pending', async () => {
  sessionStorage.setItem(
    key,
    JSON.stringify({
      termId: 1,
      company: 'Компания',
      date: card.date,
      action: 'withdraw',
      reason: 'Причина',
      version: 'v1',
      confirmed: false,
    }),
  )
  api.get.mockImplementation((url: string) =>
    Promise.resolve({ data: url.endsWith('withdrawn') ? { items: [withdrawn] } : { results: [card] } }),
  )
  mount(null)
  await userEvent.click(screen.getByRole('button', { name: 'Сверить активные и снятые' }))
  expect(await screen.findByText(/Состояние предложения не установлено/)).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Сверил состояние и продолжить' })).not.toBeInTheDocument()
  api.get.mockRejectedValue({ status: 500 })
  await userEvent.click(screen.getByRole('button', { name: 'Сверить активные и снятые' }))
  expect(await screen.findByText(/Не удалось сверить оба списка/)).toBeInTheDocument()
  expect(sessionStorage.getItem(key)).not.toBeNull()
})

test.each([
  'trading-public-text-v1:a:u:2026-11-20:1',
  'trading-upload-v1:a:u:2026-11-20:1',
  'trading-upload-v1:a:u:2026-11-20:1:share',
])('blocks withdrawal while related state %s exists', async (key) => {
  sessionStorage.setItem(key, '{}')
  mount()
  await userEvent.type(screen.getByLabelText('Причина'), 'Причина')
  await userEvent.click(screen.getByRole('button', { name: 'Подтвердить снятие' }))
  expect(screen.getByText(/завершите действия с файлами/)).toBeInTheDocument()
  expect(api.post).not.toHaveBeenCalled()
})
test('old withdrawn response cannot appear under a new date', async () => {
  let complete!: (value: unknown) => void
  api.get.mockImplementation(
    () =>
      new Promise((resolve) => {
        complete = resolve
      }),
  )
  const view = mount(null)
  await userEvent.click(screen.getByRole('button', { name: 'Снятые предложения' }))
  view.rerender(<Lifecycle date="2026-11-21" selected={null} onClear={vi.fn()} onUpdated={vi.fn()} />)
  complete({ data: { items: [withdrawn] } })
  await waitFor(() => expect(screen.queryByText(/Снятые предложения за/)).not.toBeInTheDocument())
  expect(screen.queryByRole('button', { name: 'Восстановить' })).not.toBeInTheDocument()
})

test('selected file and upload in progress both prevent withdrawing the card', async () => {
  const { DocumentUpload } = await import('./DocumentUpload')
  const docCard = { ...card, documents: [], company_documents: [] }
  render(
    <>
      <Lifecycle date={card.date} selected={card} onClear={vi.fn()} onUpdated={vi.fn()} />
      <DocumentUpload card={docCard} onUpdated={vi.fn()} />
    </>,
  )
  await userEvent.upload(screen.getByLabelText('Файлы компании'), new File(['x'], 'файл.txt'))
  await userEvent.type(screen.getByLabelText('Причина'), 'Причина')
  await userEvent.click(screen.getByRole('button', { name: 'Подтвердить снятие' }))
  expect(screen.getByText(/завершите действия с файлами/)).toBeInTheDocument()
  expect(api.post).not.toHaveBeenCalled()
})

test('wrong success response keeps pending and survives unmount', async () => {
  api.post.mockResolvedValue({ data: { term_id: 2, active: false } })
  const view = mount()
  await userEvent.type(screen.getByLabelText('Причина'), 'Причина')
  await userEvent.click(screen.getByRole('button', { name: 'Подтвердить снятие' }))
  await screen.findByText(/Результат не подтверждён/)
  view.unmount()
  mount(null)
  expect(screen.getByText(/Результат неизвестен или отклонён/)).toBeInTheDocument()
  expect(JSON.parse(sessionStorage.getItem(key)!).confirmed).toBe(false)
})
test('empty draft permits withdrawal, missing revision does not', async () => {
  sessionStorage.setItem(
    'trading-card-draft-v1:a:u:2026-11-20:1',
    JSON.stringify({ base: {}, blocked: false, fields: {} }),
  )
  api.post.mockResolvedValue({ data: { term_id: 1, active: false } })
  const view = mount()
  await userEvent.type(screen.getByLabelText('Причина'), 'Причина')
  await userEvent.click(screen.getByRole('button', { name: 'Подтвердить снятие' }))
  await waitFor(() => expect(api.post).toHaveBeenCalled())
  view.unmount()
  sessionStorage.clear()
  api.post.mockClear()
  mount({ ...card, operator_review: null } as unknown as typeof card)
  await userEvent.type(screen.getByLabelText('Причина'), 'Причина')
  await userEvent.click(screen.getByRole('button', { name: 'Подтвердить снятие' }))
  expect(screen.getByText(/Версия или ревизии карточки недоступны/)).toBeInTheDocument()
  expect(api.post).not.toHaveBeenCalled()
})
test('corrupt pending locks operations and a failed withdrawn query shows an error', async () => {
  sessionStorage.setItem(key, '{')
  api.get.mockRejectedValue({ status: 500 })
  mount(null)
  expect(screen.getByText(/Сведения о попытке повреждены/)).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Сверить активные и снятые' })).toBeDisabled()
  await userEvent.click(screen.getByRole('button', { name: 'Снятые предложения' }))
  expect(await screen.findByText(/Не удалось загрузить снятые предложения/)).toBeInTheDocument()
})
test('active state can be reconciled but blank reason is rejected', async () => {
  mount()
  await userEvent.click(screen.getByRole('button', { name: 'Подтвердить снятие' }))
  expect(screen.getByText(/Укажите причину/)).toBeInTheDocument()
  await userEvent.type(screen.getByLabelText('Причина'), 'Причина')
  api.post.mockRejectedValue({ kind: 'network' })
  await userEvent.click(screen.getByRole('button', { name: 'Подтвердить снятие' }))
  await screen.findByText(/Результат не подтверждён/)
  api.get.mockImplementation((url: string) =>
    Promise.resolve({ data: url.endsWith('withdrawn') ? { items: [] } : { results: [card] } }),
  )
  await userEvent.click(screen.getByRole('button', { name: 'Сверить активные и снятые' }))
  expect(await screen.findByText(/Сейчас активно/)).toBeInTheDocument()
})

test('a malformed active list does not release the comparison while the withdrawn request is still running', async () => {
  let finishWithdrawn!: (value: unknown) => void
  sessionStorage.setItem(
    key,
    JSON.stringify({
      termId: 1,
      company: 'Компания',
      date: card.date,
      action: 'withdraw',
      reason: 'Причина',
      version: 'v1',
      confirmed: false,
    }),
  )
  api.get.mockImplementation((url: string) =>
    url.endsWith('withdrawn')
      ? new Promise((resolve) => {
          finishWithdrawn = resolve
        })
      : Promise.resolve({ data: { results: 'broken' } }),
  )
  mount(null)
  await userEvent.click(screen.getByRole('button', { name: 'Сверить активные и снятые' }))
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 20))
  })
  expect(screen.getByRole('button', { name: 'Сверить активные и снятые' })).toBeDisabled()
  expect(screen.queryByText(/Не удалось сверить оба списка/)).not.toBeInTheDocument()
  finishWithdrawn({ data: { items: [] } })
  expect(await screen.findByText(/Не удалось сверить оба списка/)).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Сверить активные и снятые' })).toBeEnabled()
})

test.each([
  ['network', { kind: 'network' }],
  ['HTTP', { kind: 'server', status: 500 }],
])(
  'a %s error of one request releases the comparison at once, while the other is still running',
  async (_name, error) => {
    sessionStorage.setItem(
      key,
      JSON.stringify({
        termId: 1,
        company: 'Компания',
        date: card.date,
        action: 'withdraw',
        reason: 'Причина',
        version: 'v1',
        confirmed: false,
      }),
    )
    const hanging = new Promise(() => undefined)
    api.get.mockImplementation((url: string) => (url.endsWith('withdrawn') ? hanging : Promise.reject(error)))
    mount(null)
    await userEvent.click(screen.getByRole('button', { name: 'Сверить активные и снятые' }))
    expect(await screen.findByText(/Не удалось сверить оба списка/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Сверить активные и снятые' })).toBeEnabled()
  },
)

test('an error of the second request releases the comparison at once, while the first is still running', async () => {
  sessionStorage.setItem(
    key,
    JSON.stringify({
      termId: 1,
      company: 'Компания',
      date: card.date,
      action: 'withdraw',
      reason: 'Причина',
      version: 'v1',
      confirmed: false,
    }),
  )
  const hanging = new Promise(() => undefined)
  api.get.mockImplementation((url: string) =>
    url.endsWith('withdrawn') ? Promise.reject({ kind: 'network' }) : hanging,
  )
  mount(null)
  await userEvent.click(screen.getByRole('button', { name: 'Сверить активные и снятые' }))
  expect(await screen.findByText(/Не удалось сверить оба списка/)).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Сверить активные и снятые' })).toBeEnabled()
})
