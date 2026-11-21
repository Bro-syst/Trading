import type { ComponentProps } from 'react'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClientProvider } from '@tanstack/react-query'
import { createPortalQueryClient } from '@/core/query/createPortalQueryClient'
import { CardEditor } from './CardEditor'
const { get, post } = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }))
vi.mock('@/core/api/apiClient', () => ({ apiClient: { get, post } }))
vi.mock('@/core/auth/useAuth', () => ({ useAuth: () => ({ user: { userId: 'u', clientAccountId: 'a' } }) }))
const card = {
  term_id: 1,
  company: 'Компания',
  inn: null,
  source_chat: 'Чат',
  date: '2026-11-20',
  offer_type: 'company',
  terms: { groups: ['Группа А'], color: 'green', color_date: '2026-11-20', color_source: 'источник' },
  client_fields: {},
  unknown: [],
  match: 'full',
  version: 'v1',
  public_text: { revision: 5 },
  client_comment: { revision: 6, text: '' },
  operator_review: { revision: 7, accepted: false, stale: false },
}
const changed = { ...card, version: 'v2', terms: { ...card.terms, groups: ['Группа Б'] }, public_text: { revision: 8 } }
function mount(item: ComponentProps<typeof CardEditor>['card'] = card) {
  return render(
    <QueryClientProvider client={createPortalQueryClient()}>
      <CardEditor card={item} onSaved={vi.fn()} />
    </QueryClientProvider>,
  )
}
beforeEach(() => {
  sessionStorage.clear()
  get.mockReset()
  post.mockReset()
  get.mockImplementation((url: string) =>
    Promise.resolve({
      data: url.includes('product-groups')
        ? { groups: ['Группа А', 'Группа Б'] }
        : url.includes('vat-options')
          ? { values: ['не указан'] }
          : { results: [changed] },
    }),
  )
  post.mockResolvedValue({ data: { item: changed } })
})
test('atomically sends color, groups and comment using revisions', async () => {
  mount()
  await screen.findByRole('checkbox', { name: 'Группа Б' })
  expect(screen.getByText(/источник: источник/)).toBeInTheDocument()
  await userEvent.selectOptions(screen.getByLabelText('Светофор'), 'yellow')
  await userEvent.click(screen.getByRole('checkbox', { name: 'Группа Б' }))
  await userEvent.type(screen.getByLabelText('Комментарий для клиента'), 'Проверить')
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить поля' }))
  await waitFor(() => expect(post).toHaveBeenCalled())
  expect(post.mock.calls[0][1]).toMatchObject({
    version: 'v1',
    public_revision: 5,
    comment_revision: 6,
    review_revision: 7,
    changes: {
      classification: { groups: ['Группа А', 'Группа Б'], color: 'yellow', groups_changed: true, color_changed: true },
      client_comment: 'Проверить',
    },
  })
})
test('color only keeps obsolete groups without confirming or removing them', async () => {
  const old = { ...card, terms: { ...card.terms, groups: ['Устаревшая'] } }
  mount(old)
  await screen.findByRole('checkbox', { name: /Устаревшая/ })
  await userEvent.selectOptions(screen.getByLabelText('Светофор'), 'red')
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить поля' }))
  await waitFor(() => expect(post).toHaveBeenCalled())
  expect(post.mock.calls[0][1].changes.classification).toEqual({
    groups: ['Устаревшая'],
    color: 'red',
    groups_changed: false,
    color_changed: true,
  })
})
test('stale groups need explicit confirmation and obsolete groups must be removed', async () => {
  mount({ ...card, terms: { ...card.terms, groups: ['Устаревшая', 'Группа А'] }, groups_stale: true })
  await screen.findByRole('checkbox', { name: /Устаревшая/ })
  expect(screen.getByText(/Назначение изменилось или меняется/)).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Подтвердить выбранные группы' }))
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить поля' }))
  expect(screen.getByText(/снимите отсутствующие в нём группы/)).toBeInTheDocument()
  expect(post).not.toHaveBeenCalled()
  await userEvent.click(screen.getByRole('checkbox', { name: /Устаревшая/ }))
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить поля' }))
  await waitFor(() => expect(post).toHaveBeenCalled())
  expect(post.mock.calls[0][1].changes.classification).toEqual({
    groups: ['Группа А'],
    color: 'green',
    groups_changed: true,
    color_changed: false,
  })
})
test('can explicitly confirm unchanged stale color and groups', async () => {
  mount({ ...card, groups_stale: true, unknown: ['color'] })
  await screen.findByRole('checkbox', { name: 'Группа А' })
  await userEvent.click(screen.getByRole('button', { name: 'Подтвердить цвет' }))
  await userEvent.click(screen.getByRole('button', { name: 'Подтвердить выбранные группы' }))
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить поля' }))
  await waitFor(() => expect(post).toHaveBeenCalled())
  expect(post.mock.calls[0][1].changes.classification).toEqual({
    groups: ['Группа А'],
    color: 'green',
    groups_changed: true,
    color_changed: true,
  })
})
test('409 preserves color draft, then rebase retains server groups untouched', async () => {
  post.mockRejectedValueOnce({ status: 409 }).mockResolvedValueOnce({ data: { item: changed } })
  const view = mount()
  await screen.findByRole('checkbox', { name: 'Группа А' })
  await userEvent.selectOptions(screen.getByLabelText('Светофор'), 'yellow')
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить поля' }))
  await screen.findByText(/Сохранение отклонено/)
  view.unmount()
  mount()
  expect(screen.getByLabelText('Светофор')).toHaveValue('yellow')
  await userEvent.click(screen.getByRole('button', { name: 'Обновить карточку для сверки' }))
  expect((await screen.findAllByText(/Группа Б/)).length).toBeGreaterThan(0)
  await userEvent.click(screen.getByRole('button', { name: 'Сверил данные и продолжить' }))
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить поля' }))
  await waitFor(() => expect(post).toHaveBeenCalledTimes(2))
  expect(post.mock.calls[1][1]).toMatchObject({
    version: 'v2',
    public_revision: 8,
    changes: { classification: { groups: ['Группа Б'], color: 'yellow', groups_changed: false, color_changed: true } },
  })
})
test('group catalogue failure prevents changing groups but allows color-only save', async () => {
  get.mockImplementation((url: string) =>
    url.includes('product-groups')
      ? Promise.reject(new Error('offline'))
      : Promise.resolve({ data: { values: ['не указан'] } }),
  )
  mount()
  expect(await screen.findByText(/Не удалось загрузить товарные группы/)).toBeInTheDocument()
  await userEvent.selectOptions(screen.getByLabelText('Светофор'), 'red')
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить поля' }))
  await waitFor(() => expect(post).toHaveBeenCalled())
  expect(post.mock.calls[0][1].changes.classification.groups_changed).toBe(false)
})

test('sends changed subject and explicit group confirmation in one transaction', async () => {
  mount()
  await screen.findByRole('checkbox', { name: 'Группа А' })
  await userEvent.type(screen.getByLabelText('Назначение'), 'Новые условия')
  await userEvent.click(screen.getByRole('button', { name: 'Подтвердить выбранные группы' }))
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить поля' }))
  await waitFor(() => expect(post).toHaveBeenCalled())
  expect(post.mock.calls[0][1].changes).toMatchObject({
    client_fields: { subject: 'Новые условия' },
    classification: { groups: ['Группа А'], color: 'green', groups_changed: true, color_changed: false },
  })
})
test('can clear color without reclassifying groups', async () => {
  mount()
  await screen.findByRole('checkbox', { name: 'Группа А' })
  await userEvent.selectOptions(screen.getByLabelText('Светофор'), '')
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить поля' }))
  await waitFor(() => expect(post).toHaveBeenCalled())
  expect(post.mock.calls[0][1].changes.classification).toEqual({
    groups: ['Группа А'],
    color: null,
    groups_changed: false,
    color_changed: true,
  })
})
test('group changes cannot be saved with an unavailable catalogue', async () => {
  const first = mount()
  await screen.findByRole('checkbox', { name: 'Группа Б' })
  await userEvent.click(screen.getByRole('checkbox', { name: 'Группа Б' }))
  first.unmount()
  get.mockImplementation((url: string) =>
    url.includes('product-groups')
      ? Promise.reject(new Error('offline'))
      : Promise.resolve({ data: { values: ['не указан'] } }),
  )
  mount()
  await screen.findByText(/Не удалось загрузить товарные группы/)
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить поля' }))
  expect(screen.getByText(/Проверьте справочник/)).toBeInTheDocument()
  expect(post).not.toHaveBeenCalled()
})

test('offers explicit confirmation for an unfiltered color missing provenance', async () => {
  mount({ ...card, terms: { ...card.terms, color_source: '', color_date: '2026-11-19' }, unknown: [] })
  await screen.findByRole('checkbox', { name: 'Группа А' })
  await userEvent.click(screen.getByRole('button', { name: 'Подтвердить цвет' }))
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить поля' }))
  await waitFor(() => expect(post).toHaveBeenCalled())
  expect(post.mock.calls[0][1].changes.classification).toEqual({
    groups: ['Группа А'],
    color: 'green',
    groups_changed: false,
    color_changed: true,
  })
})
test('group conflict shows latest groups and stale status before preserving draft', async () => {
  const fresh = {
    ...changed,
    groups_stale: true,
    terms: { ...changed.terms, groups: ['Группа А'], color: 'red', color_source: 'другой источник' },
  }
  get.mockImplementation((url: string) =>
    Promise.resolve({
      data: url.includes('product-groups')
        ? { groups: ['Группа А', 'Группа Б'] }
        : url.includes('vat-options')
          ? { values: ['не указан'] }
          : { results: [fresh] },
    }),
  )
  post.mockRejectedValueOnce({ status: 409 }).mockResolvedValueOnce({ data: { item: fresh } })
  mount()
  await screen.findByRole('checkbox', { name: 'Группа Б' })
  await userEvent.click(screen.getByRole('checkbox', { name: 'Группа Б' }))
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить поля' }))
  await screen.findByText(/Сохранение отклонено/)
  await userEvent.click(screen.getByRole('button', { name: 'Обновить карточку для сверки' }))
  expect(await screen.findByText(/Группа А — требуют повторного подтверждения/)).toBeInTheDocument()
  expect(screen.getByText(/другой источник/)).toBeInTheDocument()
  expect(screen.getByRole('checkbox', { name: 'Группа Б' })).toBeChecked()
  await userEvent.click(screen.getByRole('button', { name: 'Сверил данные и продолжить' }))
  await userEvent.click(screen.getByRole('button', { name: 'Сохранить поля' }))
  await waitFor(() => expect(post).toHaveBeenCalledTimes(2))
  expect(post.mock.calls[1][1].changes.classification).toEqual({
    groups: ['Группа А', 'Группа Б'],
    color: 'red',
    groups_changed: true,
    color_changed: false,
  })
})
