import type { ComponentProps } from 'react'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClientProvider } from '@tanstack/react-query'
import { createPortalQueryClient } from '@/core/query/createPortalQueryClient'
import { CardEditor } from './CardEditor'
const { get, post, identity } = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
  identity: { userId: 'u', clientAccountId: 'a' },
}))
vi.mock('@/core/api/apiClient', () => ({ apiClient: { get, post } }))
vi.mock('@/core/auth/useAuth', () => ({ useAuth: () => ({ user: identity }) }))
const card = {
  term_id: 1,
  company: 'Компания',
  inn: '1234567890',
  inn_status: 'verified',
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
  company_vat: { value: 'НДС 10%', conflict: false, records: [] },
}
const fresh = {
  ...card,
  version: 'v2',
  inn: '9876543210',
  inn_status: 'unverified',
  identity_confirmation: { kind: 'user', source: 'Уточнение оператора', at: '2026-11-20', reason: 'Сверить документ' },
  public_text: { revision: 8, stale: true, preview: 'Сверьте текст' },
  company_vat: {
    value: null,
    conflict: true,
    records: [{ value: 'Без НДС', source: 'Сообщение', date: '2026-11-20', status: 'conflict' }],
  },
}
function mount(item: ComponentProps<typeof CardEditor>['card'] = card) {
  return render(
    <QueryClientProvider client={createPortalQueryClient()}>
      <CardEditor card={item} onSaved={vi.fn()} />
    </QueryClientProvider>,
  )
}
beforeEach(() => {
  sessionStorage.clear()
  identity.userId = 'u'
  get.mockReset()
  post.mockReset()
  get.mockImplementation((url: string) =>
    Promise.resolve({
      data: url.includes('product-groups')
        ? { groups: [] }
        : url.includes('vat-options')
          ? { values: ['не указан', 'НДС 10%', 'Без НДС'] }
          : { results: [fresh] },
    }),
  )
  post.mockResolvedValue({ data: { item: fresh } })
})
test('saves company changes and VAT atomically with other sections and all revisions', async () => {
  mount()
  await within(screen.getByLabelText('НДС компании')).findByRole('option', { name: 'Без НДС' })
  expect(screen.getAllByText(/ко всем её предложениям/)).toHaveLength(2)
  expect(screen.getByText(/проверенные документы станут неподтверждёнными/)).toBeInTheDocument()
  await userEvent.clear(screen.getByLabelText('Название компании'))
  await userEvent.type(screen.getByLabelText('Название компании'), ' Новое имя ')
  await userEvent.clear(screen.getByLabelText('ИНН компании'))
  await userEvent.selectOptions(screen.getByLabelText('НДС компании'), 'Без НДС')
  await userEvent.type(screen.getByLabelText('Комментарий для клиента'), 'Комментарий')
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить поля' }))
  await waitFor(() => expect(post).toHaveBeenCalled())
  expect(post.mock.calls[0][1]).toMatchObject({
    date: card.date,
    version: 'v1',
    public_revision: 5,
    comment_revision: 6,
    review_revision: 7,
    changes: { company: { name: 'Новое имя', inn: null }, company_vat: 'Без НДС', client_comment: 'Комментарий' },
  })
  expect(post.mock.calls[0][1].changes.vat_condition).toBeUndefined()
})
test('rejects empty company and malformed INN without sending', async () => {
  mount()
  await userEvent.clear(screen.getByLabelText('Название компании'))
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить поля' }))
  expect(screen.getByText(/Укажите название компании/)).toBeInTheDocument()
  expect(post).not.toHaveBeenCalled()
  await userEvent.type(screen.getByLabelText('Название компании'), 'Имя')
  await userEvent.clear(screen.getByLabelText('ИНН компании'))
  await userEvent.type(screen.getByLabelText('ИНН компании'), '123')
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить поля' }))
  expect(screen.getByText(/ИНН из 10 или 12 цифр/)).toBeInTheDocument()
  expect(post).not.toHaveBeenCalled()
})
test('returning to original company and VAT produces no write', async () => {
  mount()
  await within(screen.getByLabelText('НДС компании')).findByRole('option', { name: 'Без НДС' })
  await userEvent.type(screen.getByLabelText('Название компании'), 'X')
  await userEvent.clear(screen.getByLabelText('Название компании'))
  await userEvent.type(screen.getByLabelText('Название компании'), 'Компания')
  await userEvent.selectOptions(screen.getByLabelText('НДС компании'), 'НДС 10%')
  expect(screen.getByRole('button', { name: 'Сохранить поля' })).toBeDisabled()
  expect(post).not.toHaveBeenCalled()
})
test('409 keeps only changed name; after comparison the untouched INN comes from fresh card', async () => {
  post.mockRejectedValueOnce({ status: 409 }).mockResolvedValueOnce({ data: { item: fresh } })
  const view = mount()
  await userEvent.clear(screen.getByLabelText('Название компании'))
  await userEvent.type(screen.getByLabelText('Название компании'), 'Черновик')
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить поля' }))
  await screen.findByText(/Сохранение отклонено/)
  view.unmount()
  mount()
  expect(screen.getByLabelText('Название компании')).toHaveValue('Черновик')
  await userEvent.click(screen.getByRole('button', { name: 'Обновить карточку для сверки' }))
  expect(await screen.findByText(/9876543210 · ИНН указан; внешняя проверка не зафиксирована/)).toBeInTheDocument()
  expect(screen.getByText(/пользователь · источник: Уточнение оператора/)).toBeInTheDocument()
  expect(screen.getByText(/источник: Сообщение/)).toBeInTheDocument()
  expect(screen.getByText(/Сохранённый текст может устареть/)).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Сверил данные и продолжить' }))
  expect(screen.getByLabelText('ИНН компании')).toHaveValue('9876543210')
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить поля' }))
  await waitFor(() => expect(post).toHaveBeenCalledTimes(2))
  expect(post.mock.calls[1][1]).toMatchObject({
    version: 'v2',
    public_revision: 8,
    changes: { company: { name: 'Черновик', inn: '9876543210' } },
  })
})
test('conflicting company VAT can be explicitly resolved as unknown', async () => {
  mount({ ...card, company_vat: { value: null, conflict: true, records: [] } })
  await within(screen.getByLabelText('НДС компании')).findByRole('option', { name: 'не указан' })
  expect(screen.getByRole('option', { name: /Текущее значение: есть расхождение/ })).toBeInTheDocument()
  await userEvent.selectOptions(screen.getByLabelText('НДС компании'), 'не указан')
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить поля' }))
  await waitFor(() => expect(post).toHaveBeenCalled())
  expect(post.mock.calls[0][1].changes).toEqual({ company_vat: 'не указан' })
})
test.each([{ kind: 'network' }, { status: 500 }, { status: 409 }])(
  'unconfirmed company edit stays blocked and restores input for %o',
  async (error) => {
    post.mockRejectedValue(error)
    const view = mount()
    await userEvent.type(screen.getByLabelText('Название компании'), 'X')
    await userEvent.click(screen.getByRole('button', { name: 'Сохранить поля' }))
    await waitFor(() => expect(screen.getByLabelText('Название компании')).toBeDisabled())
    view.unmount()
    mount()
    expect(screen.getByLabelText('Название компании')).toHaveValue('КомпанияX')
    expect(screen.getByRole('button', { name: 'Сохранить поля' })).toBeDisabled()
    expect(post).toHaveBeenCalledTimes(1)
  },
)

test('allows explicit unknown company VAT when no value is recorded', async () => {
  mount({ ...card, company_vat: { value: null, conflict: false, records: [] } })
  await within(screen.getByLabelText('НДС компании')).findByRole('option', { name: 'не указан' })
  await userEvent.selectOptions(screen.getByLabelText('НДС компании'), 'не указан')
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить поля' }))
  await waitFor(() => expect(post).toHaveBeenCalled())
  expect(post.mock.calls[0][1].changes).toEqual({ company_vat: 'не указан' })
})

test('two offers of one company reconcile a concurrent name change before saving an INN', async () => {
  const current = { ...fresh, term_id: 2, company: 'Новое имя', inn: card.inn }
  get.mockImplementation((url: string) =>
    Promise.resolve({
      data: url.includes('product-groups')
        ? { groups: [] }
        : url.includes('vat-options')
          ? { values: ['не указан', 'НДС 10%', 'Без НДС'] }
          : { results: [current] },
    }),
  )
  post
    .mockReset()
    .mockResolvedValueOnce({ data: { item: { ...current, term_id: 1 } } })
    .mockRejectedValueOnce({ status: 409 })
    .mockResolvedValueOnce({ data: { item: current } })
  render(
    <QueryClientProvider client={createPortalQueryClient()}>
      <div data-testid="first">
        <CardEditor card={card} onSaved={vi.fn()} />
      </div>
      <div data-testid="second">
        <CardEditor card={{ ...card, term_id: 2 }} onSaved={vi.fn()} />
      </div>
    </QueryClientProvider>,
  )
  const first = within(screen.getByTestId('first'))
  const second = within(screen.getByTestId('second'))
  await userEvent.clear(first.getByLabelText('Название компании'))
  await userEvent.type(first.getByLabelText('Название компании'), 'Новое имя')
  await userEvent.clear(second.getByLabelText('ИНН компании'))
  await userEvent.type(second.getByLabelText('ИНН компании'), '9876543210')
  await userEvent.click(first.getByRole('button', { name: 'Сохранить поля' }))
  await waitFor(() => expect(post).toHaveBeenCalledTimes(1))
  await userEvent.click(second.getByRole('button', { name: 'Сохранить поля' }))
  await second.findByText(/Сохранение отклонено/)
  await userEvent.click(second.getByRole('button', { name: 'Обновить карточку для сверки' }))
  await second.findByText(/Новое имя/)
  expect(second.getByLabelText('ИНН компании')).toHaveValue('9876543210')
  await userEvent.click(second.getByRole('button', { name: 'Сверил данные и продолжить' }))
  await userEvent.click(second.getByRole('button', { name: 'Сохранить поля' }))
  await waitFor(() => expect(post).toHaveBeenCalledTimes(3))
  expect(post.mock.calls[2][1]).toMatchObject({
    version: 'v2',
    public_revision: 8,
    changes: { company: { name: 'Новое имя', inn: '9876543210' } },
  })
})
