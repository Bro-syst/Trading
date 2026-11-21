import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClientProvider } from '@tanstack/react-query'
import { createPortalQueryClient } from '@/core/query/createPortalQueryClient'
import { CardEditor } from './CardEditor'
const api = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }))
vi.mock('@/core/api/apiClient', () => ({ apiClient: api }))
vi.mock('@/core/auth/useAuth', () => ({ useAuth: () => ({ user: { userId: 'u', clientAccountId: 'a' } }) }))
const company = {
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
  invoice: null,
}
const invoice = { ...company, offer_type: 'invoice', version: 'v2', invoice: { id: 3, number: '42' } }
function mount(card: typeof company | typeof invoice = company, done = vi.fn()) {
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
          : { results: [invoice] },
    }),
  )
})
test('company to invoice saves invoice data and comment in one operation', async () => {
  const done = vi.fn()
  api.post.mockResolvedValue({ data: { item: invoice } })
  mount(company, done)
  await userEvent.selectOptions(screen.getByLabelText('Тип предложения'), 'invoice')
  expect(screen.getByText(/может восстановиться ранее связанный счёт/)).toBeInTheDocument()
  await userEvent.type(screen.getByLabelText('Номер счёта'), '42')
  await userEvent.type(screen.getByLabelText('Комментарий для клиента'), 'Комментарий')
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить поля' }))
  await waitFor(() => expect(done).toHaveBeenCalledWith(invoice))
  expect(api.post.mock.calls[0][1]).toMatchObject({
    version: 'v1',
    public_revision: 5,
    changes: { offer_type: 'invoice', invoice: { number: '42' }, client_comment: 'Комментарий' },
  })
})
test('invoice to company saves modified invoice before removing link', async () => {
  const result = { ...company, version: 'v3' }
  api.post.mockResolvedValue({ data: { item: result } })
  const done = vi.fn()
  mount(invoice, done)
  await userEvent.clear(screen.getByLabelText('Номер счёта'))
  await userEvent.type(screen.getByLabelText('Номер счёта'), '43')
  await userEvent.selectOptions(screen.getByLabelText('Тип предложения'), 'company')
  expect(screen.getByLabelText('Номер счёта')).toHaveValue('43')
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить поля' }))
  await waitFor(() => expect(done).toHaveBeenCalledWith(result))
  expect(api.post.mock.calls[0][1].changes).toEqual({ offer_type: 'company', invoice: { number: '43' } })
})
test('switching back clears type change while preserving other draft', async () => {
  mount()
  await userEvent.selectOptions(screen.getByLabelText('Тип предложения'), 'invoice')
  await userEvent.type(screen.getByLabelText('Комментарий для клиента'), 'Текст')
  await userEvent.selectOptions(screen.getByLabelText('Тип предложения'), 'company')
  api.post.mockResolvedValue({ data: { item: company } })
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить поля' }))
  await waitFor(() => expect(api.post).toHaveBeenCalled())
  expect(api.post.mock.calls[0][1].changes).toEqual({ client_comment: 'Текст' })
})
test.each(['зафиксированная отправка', 'несколько вариантов'])(
  'отклонение (%s) сохраняет черновик и требует сверки',
  async () => {
    api.post.mockRejectedValue({ status: 409 })
    const view = mount()
    await userEvent.selectOptions(screen.getByLabelText('Тип предложения'), 'invoice')
    await userEvent.type(screen.getByLabelText('Номер счёта'), 'Номер')
    await userEvent.click(screen.getByRole('button', { name: 'Сохранить поля' }))
    await screen.findByText(/Сохранение отклонено/)
    view.unmount()
    mount()
    expect(screen.getByLabelText('Тип предложения')).toHaveValue('invoice')
    expect(screen.getByLabelText('Номер счёта')).toHaveValue('Номер')
    expect(screen.getByRole('button', { name: 'Сохранить поля' })).toBeDisabled()
  },
)
test('lost response after committed conversion requires comparison and does not resend type', async () => {
  api.post.mockRejectedValueOnce({ kind: 'network' }).mockResolvedValueOnce({ data: { item: invoice } })
  mount()
  await userEvent.selectOptions(screen.getByLabelText('Тип предложения'), 'invoice')
  await userEvent.type(screen.getByLabelText('Комментарий для клиента'), 'Текст')
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить поля' }))
  await screen.findByText(/Сохранение не подтверждено/)
  await userEvent.click(screen.getByRole('button', { name: 'Обновить карточку для сверки' }))
  expect(await screen.findByText('42')).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Сверил данные и продолжить' }))
  expect(screen.getByLabelText('Тип предложения')).toHaveValue('invoice')
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить поля' }))
  await waitFor(() => expect(api.post).toHaveBeenCalledTimes(2))
  expect(api.post.mock.calls[1][1]).toMatchObject({ version: 'v2', changes: { client_comment: 'Текст' } })
  expect(api.post.mock.calls[1][1].changes.offer_type).toBeUndefined()
})
test('unconfirmed invoice to company preserves invoice draft until explicitly discarded', async () => {
  api.post.mockRejectedValue({ kind: 'network' })
  api.get.mockImplementation((url: string) =>
    Promise.resolve({
      data: url.includes('product-groups')
        ? { groups: [] }
        : url.includes('vat-options')
          ? { values: ['не указан'] }
          : { results: [{ ...company, version: 'v3' }] },
    }),
  )
  mount(invoice)
  await userEvent.type(screen.getByLabelText('Номер счёта'), 'X')
  await userEvent.selectOptions(screen.getByLabelText('Тип предложения'), 'company')
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить поля' }))
  await screen.findByText(/Сохранение не подтверждено/)
  await userEvent.click(screen.getByRole('button', { name: 'Обновить карточку для сверки' }))
  await screen.findByRole('button', { name: 'Сверил данные и продолжить' })
  await userEvent.click(screen.getByRole('button', { name: 'Сверил данные и продолжить' }))
  expect(screen.getByLabelText('Номер счёта')).toHaveValue('42X')
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить поля' }))
  expect(screen.getByText(/явно удалите изменения счёта/)).toBeInTheDocument()
  expect(api.post).toHaveBeenCalledTimes(1)
  await userEvent.click(screen.getByRole('button', { name: 'Удалить изменения счёта из черновика' }))
  expect(screen.getByRole('button', { name: 'Сохранить поля' })).toBeDisabled()
})
