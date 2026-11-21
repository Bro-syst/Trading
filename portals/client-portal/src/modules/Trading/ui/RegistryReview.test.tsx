import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClientProvider } from '@tanstack/react-query'
import { createPortalQueryClient } from '@/core/query/createPortalQueryClient'
import { RegistryReview } from './RegistryReview'
const api = vi.hoisted(() => ({ get: vi.fn() }))
vi.mock('@/core/api/apiClient', () => ({ apiClient: api }))
const fixture = {
  items: [
    {
      term_id: 1,
      company: 'Тестовая компания',
      offer_type: 'invoice',
      source_chat: 'Источник',
      date: '2026-11-19',
      inn: null,
      terms: { category: 'Материалы', rate: '3.5' },
      invoice: { number: 'С01' },
      reasons: ['identity_review'],
      message_id: 2,
      source_path: 'private-secret',
    },
  ],
  documents: [
    {
      id: 3,
      name: 'Документ.txt',
      company: 'Тестовая компания',
      source_chat: 'Источник',
      date: '2026-11-19',
      inn: null,
      status: 'unverified',
      reasons: ['document_unverified'],
      message_id: 2,
      path: 'private-secret',
    },
  ],
  requests: [
    {
      request_id: 4,
      source_chat: 'Другой источник',
      date: '2026-11-18',
      data: { text: 'Неоднозначная заявка' },
      reasons: ['classification_review'],
      message_id: 2,
    },
  ],
  document_issues: [
    {
      id: 5,
      name: 'Нет файла',
      recorded_at: '2026-11-17',
      reason: 'missing_file',
      file_available: false,
      message_id: null,
    },
  ],
}
const mount = (owner = 'a:u') =>
  render(
    <QueryClientProvider client={createPortalQueryClient()}>
      <RegistryReview owner={owner} />
    </QueryClientProvider>,
  )
beforeEach(() => {
  api.get.mockReset()
  api.get.mockResolvedValue({ data: fixture })
})
test('shows four review groups with actual source dates and no paths', async () => {
  mount()
  expect(await screen.findByRole('heading', { name: 'Предложения · 1' })).toBeInTheDocument()
  for (const heading of ['Документы · 1', 'Неоднозначные заявки · 1', 'Проблемы файлов · 1'])
    expect(screen.getByRole('heading', { name: heading })).toBeInTheDocument()
  expect(screen.getByText(/Источник: Другой источник · 2026-11-18/)).toBeInTheDocument()
  expect(screen.getByText(/Неоднозначная заявка/)).toBeInTheDocument()
  expect(screen.getByText(/файл не подтверждён|файла не подтверждена/i)).toBeInTheDocument()
  expect(screen.queryByText(/private-secret/)).not.toBeInTheDocument()
})
test('source message opens through authenticated route and can be closed', async () => {
  api.get.mockImplementation((url: string) =>
    Promise.resolve({
      data: url.endsWith('/messages/2')
        ? {
            id: 2,
            text: 'Текст источника',
            date: '2026-11-19',
            time: null,
            author: null,
            chat: 'Источник',
            platform: 'telegram',
          }
        : fixture,
    }),
  )
  mount()
  await screen.findByRole('heading', { name: 'Предложения · 1' })
  const group = screen.getByRole('heading', { name: 'Предложения · 1' }).parentElement!
  await userEvent.click(within(group).getByRole('button', { name: 'Открыть исходное сообщение' }))
  expect(await screen.findByText('Текст источника')).toBeInTheDocument()
  await userEvent.click(within(group).getByRole('button', { name: 'Закрыть исходное сообщение' }))
  expect(screen.queryByText('Текст источника')).not.toBeInTheDocument()
})
test('private download uses blob route and reports unavailable files', async () => {
  const create = vi.fn(() => 'blob:test')
  const revoke = vi.fn()
  URL.createObjectURL = create
  URL.revokeObjectURL = revoke
  const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
  api.get.mockImplementation((url: string) =>
    url.endsWith('/documents/3') ? Promise.resolve({ data: new Blob(['test']) }) : Promise.resolve({ data: fixture }),
  )
  mount()
  await screen.findByRole('heading', { name: 'Документы · 1' })
  await userEvent.click(screen.getByRole('button', { name: 'Скачать документ' }))
  await waitFor(() => expect(click).toHaveBeenCalled())
  expect(create).toHaveBeenCalled()
  expect(revoke).toHaveBeenCalledWith('blob:test')
  api.get.mockImplementation((url: string) =>
    url.endsWith('/documents/3') ? Promise.reject(new Error('unavailable')) : Promise.resolve({ data: fixture }),
  )
  await userEvent.click(screen.getByRole('button', { name: 'Скачать документ' }))
  expect(await screen.findByText(/Не удалось скачать документ/)).toBeInTheDocument()
  click.mockRestore()
})
test('empty and malformed results never claim complete history; retry uses fresh data', async () => {
  api.get
    .mockResolvedValueOnce({ data: { items: [], documents: [] } })
    .mockResolvedValueOnce({ data: { items: [], documents: [], requests: [], document_issues: [] } })
  mount()
  expect(await screen.findByText(/Не удалось загрузить список проверки/)).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Обновить список проверки' }))
  expect(await screen.findByText(/Открытых вопросов в загруженных данных нет/)).toBeInTheDocument()
  expect(screen.getByText(/не подтверждает полноту истории/)).toBeInTheDocument()
})
test('uncertain fields and issue provenance stay explicit without inventing file links', async () => {
  api.get.mockResolvedValue({
    data: {
      items: [{ term_id: 9, reasons: [] }],
      documents: [{ name: 'Сомнительный', status: 'new', reasons: ['bad reason'] }],
      requests: [{ data: null, reasons: [] }],
      document_issues: [{ name: 'Копия', file_available: true, reasons: [5], company_id: 8 }],
    },
  })
  mount()
  await screen.findByRole('heading', { name: 'Проблемы файлов · 1' })
  expect(screen.getByText(/Копия сохранена; связь с компанией/)).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Скачать документ' })).not.toBeInTheDocument()
  expect(screen.getAllByText(/причина не указана/).length).toBeGreaterThan(0)
  expect(screen.getAllByText(/требуется дополнительная проверка/).length).toBeGreaterThan(0)
})
test('non-file response is rejected without triggering a download', async () => {
  URL.createObjectURL = vi.fn()
  api.get.mockImplementation((url: string) =>
    Promise.resolve({ data: url.endsWith('/documents/3') ? { not: 'a file' } : fixture }),
  )
  mount()
  await screen.findByRole('heading', { name: 'Документы · 1' })
  await userEvent.click(screen.getByRole('button', { name: 'Скачать документ' }))
  expect(await screen.findByText(/Не удалось скачать документ/)).toBeInTheDocument()
  expect(URL.createObjectURL).not.toHaveBeenCalled()
})
test('file fetch is cancelled if the review screen closes', async () => {
  let signal: AbortSignal | undefined
  api.get.mockImplementation((url: string, options: { signal?: AbortSignal }) =>
    url.endsWith('/documents/3')
      ? new Promise(() => {
          signal = options.signal
        })
      : Promise.resolve({ data: fixture }),
  )
  const view = mount()
  await screen.findByRole('heading', { name: 'Документы · 1' })
  await userEvent.click(screen.getByRole('button', { name: 'Скачать документ' }))
  expect(signal?.aborted).toBe(false)
  view.unmount()
  expect(signal?.aborted).toBe(true)
})
test('unknown document status and issue reason do not expose private fields', async () => {
  const data = {
    items: [],
    requests: [],
    documents: [
      {
        id: 6,
        name: 'Синтетика',
        status: 'conflict',
        reasons: ['document_conflict'],
        source_chat: 'Чат',
        date: '2026-11-20',
      },
    ],
    document_issues: [
      { id: 7, name: 'Не привязан', reason: 'raw-internal-description', file_available: true, company_id: 1 },
    ],
  }
  api.get.mockResolvedValue({ data })
  mount()
  await screen.findByRole('heading', { name: 'Проблемы файлов · 1' })
  expect(screen.getByText(/есть расхождение/)).toBeInTheDocument()
  expect(screen.getByText(/требуется дополнительная проверка/)).toBeInTheDocument()
  expect(screen.queryByText(/raw-internal-description/)).not.toBeInTheDocument()
})

test.each([0, 3.25])('shows a finite numeric source rate %s without converting unknown structures', async (rate) => {
  api.get.mockResolvedValue({
    data: {
      items: [{ term_id: 1, company: 'Ставка', terms: { rate }, reasons: [] }],
      documents: [],
      requests: [],
      document_issues: [],
    },
  })
  mount()
  await screen.findByText('Ставка')
  expect(screen.getByText(new RegExp(`ставка ${rate === 0 ? '0' : '3\\.25'}`))).toBeInTheDocument()
})
