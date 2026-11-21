import { render, screen, waitFor, within } from '@testing-library/react'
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
  terms: { rate: '2', groups: [], color: 'green' },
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
    amount: '100',
    subject: 'Материалы',
    field_provenance: { number: { document_id: 4, operator_text: 'Номер из документа' } },
  },
}
const fresh = {
  ...card,
  version: 'v2',
  public_text: { revision: 8, stale: true },
  invoice: { ...card.invoice, number: '43' },
  company: 'Другая компания',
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
        ? { groups: ['Группа'] }
        : url.includes('vat-options')
          ? { values: ['не указан', 'НДС 10%'] }
          : { results: [fresh] },
    }),
  )
})
test('saves invoice and common fields together with one version and all revisions', async () => {
  const done = vi.fn()
  api.post.mockResolvedValue({ data: { item: fresh } })
  mount(done)
  await within(screen.getByLabelText('НДС предложения')).findByRole('option', { name: 'НДС 10%' })
  expect(screen.getByLabelText('Назначение')).toHaveValue('Материалы')
  await userEvent.clear(screen.getByLabelText('Сумма счёта'))
  await userEvent.type(screen.getByLabelText('Сумма счёта'), '200')
  await userEvent.clear(screen.getByLabelText('Назначение'))
  await userEvent.type(screen.getByLabelText('Назначение'), 'Детали')
  await userEvent.type(screen.getByLabelText('Наценка, п.п.'), '1')
  await userEvent.selectOptions(screen.getByLabelText('НДС предложения'), 'НДС 10%')
  await userEvent.click(screen.getByRole('checkbox', { name: 'Группа' }))
  await userEvent.type(screen.getByLabelText('Комментарий для клиента'), 'Комментарий')
  await userEvent.click(screen.getByRole('checkbox', { name: 'Проверено' }))
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить поля' }))
  await waitFor(() => expect(done).toHaveBeenCalledWith(fresh))
  expect(api.post.mock.calls[0][1]).toMatchObject({
    version: 'v1',
    public_revision: 5,
    comment_revision: 6,
    review_revision: 7,
    changes: {
      invoice: { amount: '200' },
      client_fields: { subject: 'Детали' },
      markup: '1',
      vat_condition: 'НДС 10%',
      classification: { groups: ['Группа'], groups_changed: true },
      client_comment: 'Комментарий',
      review: true,
    },
  })
})
test('conflict preserves mixed draft and rebases untouched company and invoice data after comparison', async () => {
  api.post.mockRejectedValueOnce({ status: 409 }).mockResolvedValueOnce({ data: { item: fresh } })
  const view = mount()
  await userEvent.clear(screen.getByLabelText('Сумма счёта'))
  await userEvent.type(screen.getByLabelText('Сумма счёта'), '200')
  await userEvent.type(screen.getByLabelText('Комментарий для клиента'), 'Черновик')
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить поля' }))
  await waitFor(() => expect(screen.getByLabelText('Сумма счёта')).toBeDisabled())
  view.unmount()
  mount()
  expect(screen.getByLabelText('Комментарий для клиента')).toHaveValue('Черновик')
  await userEvent.click(screen.getByRole('button', { name: 'Обновить карточку для сверки' }))
  expect(await screen.findByText('43')).toBeInTheDocument()
  expect(screen.getByText(/Сохранённый текст может устареть/)).toBeInTheDocument()
  expect(screen.getByText(/Номер из документа/)).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Сверил данные и продолжить' }))
  expect(screen.getByLabelText('Название компании')).toHaveValue('Другая компания')
  expect(screen.getByLabelText('Номер счёта')).toHaveValue('43')
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить поля' }))
  await waitFor(() => expect(api.post).toHaveBeenCalledTimes(2))
  expect(api.post.mock.calls[1][1]).toMatchObject({
    version: 'v2',
    public_revision: 8,
    changes: { invoice: { amount: '200' }, client_comment: 'Черновик' },
  })
})
