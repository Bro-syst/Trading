import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClientProvider } from '@tanstack/react-query'
import { createPortalQueryClient } from '@/core/query/createPortalQueryClient'
import { CardEditor } from './CardEditor'
const api = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }))
vi.mock('@/core/api/apiClient', () => ({ apiClient: api }))
vi.mock('@/core/auth/useAuth', () => ({ useAuth: () => ({ user: { userId: 'u', clientAccountId: 'a' } }) }))
const card = {
  term_id: 1,
  company: 'Компания',
  inn: null,
  source_chat: 'Чат',
  date: '2026-11-20',
  offer_type: 'invoice',
  terms: {},
  client_fields: {},
  unknown: [],
  match: 'possible',
  version: 'v1',
  public_text: { revision: 5 },
  client_comment: { revision: 6 },
  operator_review: { revision: 7 },
  invoice: {
    id: 2,
    number: '42',
    amount: '100.20',
    currency: 'RUB',
    subject: 'Товар',
    field_provenance: { number: { document_id: 4, operator_text: 'Номер по документу' } },
  },
}
const fresh = {
  ...card,
  version: 'v2',
  public_text: { revision: 8 },
  invoice: { ...card.invoice, number: '43', currency: 'EUR' },
}
function mount(done = vi.fn()) {
  return render(
    <QueryClientProvider client={createPortalQueryClient()}>
      <CardEditor card={card} onSaved={done} />
    </QueryClientProvider>,
  )
}
beforeEach(() => {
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
test('saves only changed invoice fields including explicit clearing in atomic card request', async () => {
  const done = vi.fn()
  api.post.mockResolvedValue({ data: { item: fresh } })
  mount(done)
  await userEvent.clear(screen.getByLabelText('Сумма счёта'))
  await userEvent.type(screen.getByLabelText('Сумма счёта'), '0,01')
  await userEvent.clear(screen.getByLabelText('Предмет счёта'))
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить поля' }))
  await waitFor(() => expect(done).toHaveBeenCalledWith(fresh))
  expect(api.post.mock.calls[0][1]).toEqual({
    date: card.date,
    version: 'v1',
    public_revision: 5,
    comment_revision: 6,
    review_revision: 7,
    changes: { invoice: { amount: '0,01', subject: null } },
  })
  expect(api.post.mock.calls[0][2]).toEqual({ skipAuthRefresh: true })
})
test.each([{ status: 409 }, { kind: 'network' }, { status: 500 }])(
  'retains draft and requires explicit comparison after %o',
  async (error) => {
    api.post.mockRejectedValueOnce(error).mockResolvedValueOnce({ data: { item: fresh } })
    const view = mount()
    await userEvent.clear(screen.getByLabelText('Сумма счёта'))
    await userEvent.type(screen.getByLabelText('Сумма счёта'), '200')
    await userEvent.click(screen.getByRole('button', { name: 'Сохранить поля' }))
    await waitFor(() => expect(screen.getByLabelText('Сумма счёта')).toBeDisabled())
    view.unmount()
    mount()
    expect(screen.getByLabelText('Сумма счёта')).toHaveValue('200')
    await userEvent.click(screen.getByRole('button', { name: 'Обновить карточку для сверки' }))
    expect(await screen.findByText('43')).toBeInTheDocument()
    expect(screen.getByText(/EUR/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Сверил данные и продолжить' }))
    expect(screen.getByLabelText('Номер счёта')).toHaveValue('43')
    expect(screen.getByLabelText('Сумма счёта')).toHaveValue('200')
    await userEvent.click(screen.getByRole('button', { name: 'Сохранить поля' }))
    await waitFor(() => expect(api.post).toHaveBeenCalledTimes(2))
    expect(api.post.mock.calls[1][1]).toMatchObject({
      version: 'v2',
      public_revision: 8,
      changes: { invoice: { amount: '200' } },
    })
  },
)
test('reverting to original invoice value does not write', async () => {
  mount()
  await userEvent.type(screen.getByLabelText('Номер счёта'), 'X')
  await userEvent.clear(screen.getByLabelText('Номер счёта'))
  await userEvent.type(screen.getByLabelText('Номер счёта'), '42')
  expect(screen.getByRole('button', { name: 'Сохранить поля' })).toBeDisabled()
  expect(api.post).not.toHaveBeenCalled()
})

test('changed invoice identity cannot be accepted during conflict comparison', async () => {
  api.post.mockRejectedValue({ status: 409 })
  api.get.mockImplementation((url: string) =>
    Promise.resolve({
      data: url.includes('product-groups')
        ? { groups: [] }
        : url.includes('vat-options')
          ? { values: ['не указан'] }
          : { results: [{ ...fresh, invoice: { ...fresh.invoice, id: 99 } }] },
    }),
  )
  mount()
  await userEvent.type(screen.getByLabelText('Номер счёта'), 'X')
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить поля' }))
  await waitFor(() => expect(screen.getByLabelText('Номер счёта')).toBeDisabled())
  await userEvent.click(screen.getByRole('button', { name: 'Обновить карточку для сверки' }))
  expect(await screen.findByText(/Предложение недоступно/)).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Сверил данные и продолжить' })).not.toBeInTheDocument()
  expect(screen.getByLabelText('Номер счёта')).toHaveValue('42X')
})
test('double click does not repeat a non-idempotent save and unmount retains draft', async () => {
  let reject!: (error: unknown) => void
  api.post.mockImplementation(
    () =>
      new Promise((_resolve, fail) => {
        reject = fail
      }),
  )
  const view = mount()
  await userEvent.type(screen.getByLabelText('Номер счёта'), 'X')
  const save = screen.getByRole('button', { name: 'Сохранить поля' })
  await userEvent.dblClick(save)
  expect(api.post).toHaveBeenCalledTimes(1)
  view.unmount()
  reject({ kind: 'network' })
  mount()
  expect(screen.getByLabelText('Номер счёта')).toHaveValue('42X')
  expect(screen.getByLabelText('Номер счёта')).toBeDisabled()
})

test.each([
  { ...fresh, invoice: null },
  { ...fresh, invoice: { ...fresh.invoice, id: 99 } },
  { ...fresh, offer_type: 'company' },
])('повреждённый ответ сохраняет заблокированный черновик', async (returned) => {
  api.post.mockResolvedValue({ data: { item: returned } })
  const done = vi.fn()
  const view = mount(done)
  expect(screen.getByText(/привязка к документу снимается/)).toBeInTheDocument()
  await userEvent.type(screen.getByLabelText('Номер счёта'), 'X')
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить поля' }))
  await screen.findByText(/Сохранение не подтверждено/)
  expect(done).not.toHaveBeenCalled()
  view.unmount()
  mount(done)
  expect(screen.getByLabelText('Номер счёта')).toHaveValue('42X')
  expect(screen.getByLabelText('Номер счёта')).toBeDisabled()
})
