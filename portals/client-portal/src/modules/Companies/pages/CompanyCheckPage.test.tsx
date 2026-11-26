import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { CompanyCheckPage } from './CompanyCheckPage'

const api = vi.hoisted(() => ({ checkCompany: vi.fn() }))
vi.mock('../api/companyCheckApi', async (original) => ({
  ...(await original<object>()),
  checkCompany: api.checkCompany,
}))

const data = {
  name: { full_with_opf: 'ООО «Пример»' },
  inn: '7707083893',
  kpp: '773601001',
  ogrn: '1027700132195',
  type: 'LEGAL',
  branch_type: 'MAIN',
  state: { status: 'ACTIVE', registration_date: 1036886400000 },
  management: { name: 'Иванов Иван', post: 'Директор' },
  founders: [{ name: 'Банк России', type: 'LEGAL', share: { type: 'PERCENT', value: 50 } }],
  finance: { income: 1000, year: 2025 },
  okved: '64.19',
  future_field: 'новое поле',
}
const reply = (extra = {}) => ({
  schema_version: 3,
  query: { kind: 'inn', value: '7707083893' },
  state: 'ok',
  checked_at: '2026-11-24T08:00:00+00:00',
  error_code: null,
  possibly_truncated: false,
  candidates: [
    {
      name: 'ООО «Пример»',
      inn: '7707083893',
      kpp: '773601001',
      ogrn: '1027700132195',
      data,
      provider_fields: { value: 'ООО ПРИМЕР' },
    },
  ],
  ...extra,
})
function show() {
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })}
    >
      <CompanyCheckPage />
    </QueryClientProvider>,
  )
}
beforeEach(() => vi.clearAllMocks())

test('says plainly what to enter and checks the number before spending a request', async () => {
  show()
  expect(screen.getByLabelText('ИНН или ОГРН')).toBeInTheDocument()
  expect(screen.getByText(/ИНН — 10 цифр у организации, 12 у предпринимателя/)).toBeInTheDocument()
  await userEvent.type(screen.getByLabelText('ИНН или ОГРН'), '7707083894')
  await userEvent.click(screen.getByRole('button', { name: 'Проверить' }))
  expect(screen.getByRole('alert')).toHaveTextContent('ИНН не прошёл проверку контрольной суммы')
  expect(api.checkCompany).not.toHaveBeenCalled()
})

test('shows the structured card with founders, finance and the full provider data', async () => {
  api.checkCompany.mockResolvedValue(reply())
  show()
  await userEvent.type(screen.getByLabelText('ИНН или ОГРН'), '7707 083 893')
  await userEvent.click(screen.getByRole('button', { name: 'Проверить' }))
  const card = await screen.findByRole('article', { name: 'Карточка компании' })
  expect(api.checkCompany).toHaveBeenCalledWith({ kind: 'inn', value: '7707083893' }, expect.any(AbortSignal))
  expect(within(card).getByRole('heading', { name: 'ООО «Пример»' })).toBeInTheDocument()
  expect(card.querySelector('.cc-status')).toHaveTextContent('Действует')
  expect(within(card).getByRole('heading', { name: 'Учредители' })).toBeInTheDocument()
  expect(within(card).getByRole('cell', { name: 'Банк России' })).toBeInTheDocument()
  expect(within(card).getByRole('cell', { name: '50%' })).toBeInTheDocument()
  expect(within(card).getByText('Показатели ФНС за 2025 год')).toBeInTheDocument()
  // Nothing is hidden: unknown fields stay visible in the full dump.
  await userEvent.click(within(card).getByText(/Все данные DaData/))
  expect(within(card).getByText('future field')).toBeInTheDocument()
  expect(within(card).getByText('новое поле')).toBeInTheDocument()
})

test('says what is missing instead of leaving a gap', async () => {
  api.checkCompany.mockResolvedValue(
    reply({
      candidates: [
        { name: null, inn: '7707083893', kpp: null, ogrn: null, data: { inn: '7707083893' }, provider_fields: {} },
      ],
    }),
  )
  show()
  await userEvent.type(screen.getByLabelText('ИНН или ОГРН'), '7707083893')
  await userEvent.click(screen.getByRole('button', { name: 'Проверить' }))
  expect(await screen.findByText(/DaData не вернула учредителей/)).toBeInTheDocument()
  expect(screen.getByText(/DaData не вернула финансовых показателей/)).toBeInTheDocument()
})

test('offers a choice between the head office and branches', async () => {
  const branch = { ...data, kpp: '502401001', branch_type: 'BRANCH' }
  const base = reply().candidates[0]
  api.checkCompany.mockResolvedValue(reply({ candidates: [base, { ...base, kpp: '502401001', data: branch }] }))
  show()
  await userEvent.type(screen.getByLabelText('ИНН или ОГРН'), '7707083893')
  await userEvent.click(screen.getByRole('button', { name: 'Проверить' }))
  await userEvent.click(await screen.findByRole('button', { name: 'филиал · КПП 502401001' }))
  expect(screen.getByRole('button', { name: 'филиал · КПП 502401001' })).toHaveAttribute('aria-pressed', 'true')
  expect(screen.getAllByText('Филиал').length).toBeGreaterThan(0)
})

test.each([
  ['not_found', null, /ничего не нашла/],
  ['unavailable', 'authentication', /DADATA_API_KEY/],
  ['unavailable', 'rate_limited', /ограничила число запросов/],
])('explains a failed lookup (%s, %s)', async (state, code, text) => {
  api.checkCompany.mockResolvedValue(reply({ state, error_code: code, candidates: [] }))
  show()
  await userEvent.type(screen.getByLabelText('ИНН или ОГРН'), '7707083893')
  await userEvent.click(screen.getByRole('button', { name: 'Проверить' }))
  expect(await screen.findByRole('alert')).toHaveTextContent(text)
})

test('reports a transport failure without technical details', async () => {
  api.checkCompany.mockRejectedValue({ kind: 'server', status: 500 })
  show()
  await userEvent.type(screen.getByLabelText('ИНН или ОГРН'), '7707083893')
  await userEvent.click(screen.getByRole('button', { name: 'Проверить' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Не удалось выполнить проверку')
})

test('collapses the checked card to its header and expands it again without a new request', async () => {
  api.checkCompany.mockResolvedValue(reply())
  show()
  await userEvent.type(screen.getByLabelText('ИНН или ОГРН'), '7707083893')
  await userEvent.click(screen.getByRole('button', { name: 'Проверить' }))
  const card = await screen.findByRole('article', { name: 'Карточка компании' })
  const toggle = within(card).getByRole('button', { name: 'Свернуть' })
  expect(toggle).toHaveAttribute('aria-expanded', 'true')
  await userEvent.click(toggle)
  expect(within(card).getByRole('button', { name: 'Развернуть' })).toHaveAttribute('aria-expanded', 'false')
  expect(card.querySelector('#cc-result-body')).not.toBeVisible()
  expect(screen.getByLabelText('ИНН или ОГРН')).toHaveValue('7707083893')
  await userEvent.click(within(card).getByRole('button', { name: 'Развернуть' }))
  expect(card.querySelector('#cc-result-body')).toBeVisible()
  expect(api.checkCompany).toHaveBeenCalledTimes(1)
})
