import { buildCompanyCard, formatDate, formatMoney, formatShare, parseCompanyQuery } from './companyCard'

const sample = {
  name: { full_with_opf: 'ООО «Пример»', short_with_opf: 'ООО «Пример»' },
  inn: '7707083893',
  kpp: '773601001',
  ogrn: '1027700132195',
  ogrn_date: 1036886400000,
  type: 'LEGAL',
  branch_type: 'MAIN',
  state: { status: 'ACTIVE', registration_date: 1036886400000, liquidation_date: null, actuality_date: 1764028800000 },
  management: {
    name: 'Иванов Иван Иванович',
    post: 'Генеральный директор',
    start_date: 1500000000000,
    disqualified: null,
  },
  founders: [
    {
      name: 'Банк России',
      type: 'LEGAL',
      inn: '7702235133',
      ogrn: '1037700013020',
      share: { type: 'PERCENT', value: 50 },
    },
    {
      fio: { surname: 'Петров', name: 'Пётр', patronymic: 'Петрович' },
      type: 'PHYSICAL',
      share: { type: 'FRACTION', numerator: 1, denominator: 4 },
    },
    { name: 'Третий', type: 'LEGAL', share: { type: 'DECIMAL', value: 0.25 } },
  ],
  capital: { type: 'УСТАВНЫЙ КАПИТАЛ', value: 67760844000 },
  finance: { tax_system: null, income: 1234567.5, expense: 1000000, debt: 5000, penalty: null, year: 2025 },
  okved: '64.19',
  okveds: [
    { main: true, code: '64.19', name: 'Денежное посредничество' },
    { main: false, code: '66.19', name: null },
  ],
  address: {
    value: 'г Москва, ул Вавилова, д 19',
    unrestricted_value: '117312, г Москва, ул Вавилова, д 19',
    data: { postal_code: '117312' },
  },
  authorities: { fts_registration: { name: 'Межрайонная ИФНС № 46', code: '7746' }, pf: null },
  licenses: [{ series: null, number: 'Л-1', issue_date: 1400000000000, activities: ['Банковская деятельность'] }],
  predecessors: [{ name: 'Старое ООО', inn: '7700000000', ogrn: null }],
  employee_count: 250,
}

describe('company query', () => {
  it('recognises ИНН and ОГРН, also copied with spaces', () => {
    expect(parseCompanyQuery('7707083893')).toEqual({ query: { kind: 'inn', value: '7707083893' } })
    expect(parseCompanyQuery(' 7707 083-893 ')).toEqual({ query: { kind: 'inn', value: '7707083893' } })
    expect(parseCompanyQuery('1027700132195')).toEqual({ query: { kind: 'ogrn', value: '1027700132195' } })
    expect(parseCompanyQuery('304500116000157')).toEqual({ query: { kind: 'ogrn', value: '304500116000157' } })
  })
  it('explains every kind of mistake in words', () => {
    expect(parseCompanyQuery('')).toEqual({ error: expect.stringContaining('ИНН') })
    expect(parseCompanyQuery('abc')).toEqual({ error: expect.stringContaining('только цифры') })
    expect(parseCompanyQuery('12345')).toEqual({ error: expect.stringContaining('5 цифр') })
    expect(parseCompanyQuery('7707083894')).toEqual({ error: expect.stringContaining('ИНН не прошёл') })
    expect(parseCompanyQuery('1027700132196')).toEqual({ error: expect.stringContaining('ОГРН не прошёл') })
  })
})

describe('formatting', () => {
  it('shows provider timestamps, money and shares in the Russian form', () => {
    expect(formatDate(1036886400000)).toBe('10.11.2002')
    expect(formatDate(null)).toBeNull()
    expect(formatMoney(1234567.5)?.replace(/\s/g, ' ')).toBe('1 234 567,5 ₽')
    expect(formatShare({ type: 'PERCENT', value: 50 })).toBe('50%')
    expect(formatShare({ type: 'DECIMAL', value: 0.25 })).toBe('25%')
    expect(formatShare({ type: 'FRACTION', numerator: 1, denominator: 4 })).toBe('1/4')
    expect(formatShare(null)).toBeNull()
  })
})

describe('company card', () => {
  const card = buildCompanyCard(sample, { value: 'ООО ПРИМЕР' })
  it('collects identity, status and registration', () => {
    expect(card.title).toBe('ООО «Пример»')
    expect(card.status).toEqual({ label: 'Действует', tone: 'ok' })
    expect(card.identifiers).toEqual([
      { label: 'ИНН', value: '7707083893' },
      { label: 'КПП', value: '773601001' },
      { label: 'ОГРН', value: '1027700132195' },
      { label: 'Тип', value: 'Юридическое лицо' },
      { label: 'Подразделение', value: 'Головная организация' },
    ])
    expect(card.registration.map((row) => row.label)).toEqual([
      'Дата регистрации',
      'Дата присвоения ОГРН',
      'Сведения актуальны на',
    ])
    expect(card.address.find((row) => row.label === 'Адрес')?.value).toContain('117312')
  })
  it('lists founders with their share and manager', () => {
    expect(card.founders.map((f) => [f.name, f.kind, f.share])).toEqual([
      ['Банк России', 'Организация', '50%'],
      ['Петров Пётр Петрович', 'Физическое лицо', '1/4'],
      ['Третий', 'Организация', '25%'],
    ])
    expect(card.management.head).toEqual([
      { label: 'Руководитель', value: 'Иванов Иван Иванович' },
      { label: 'Должность', value: 'Генеральный директор' },
      { label: 'В должности с', value: expect.stringMatching(/^\d{2}\.\d{2}\.\d{4}$/) },
    ])
    expect(card.capital).toContain('₽')
  })
  it('shows finance, activities, authorities, licenses and predecessors; skips what is absent', () => {
    expect(card.finance?.year).toBe('2025')
    expect(card.finance?.rows.map((row) => row.label)).toEqual(['Доходы', 'Расходы', 'Недоимки'])
    expect(card.activities.all).toEqual([
      { code: '64.19', name: 'Денежное посредничество', main: true },
      { code: '66.19', name: null, main: false },
    ])
    expect(card.activities.main.map((row) => row.label)).toContain('Численность сотрудников')
    expect(card.authorities).toEqual([
      { label: 'Налоговый орган регистрации', value: 'Межрайонная ИФНС № 46, код 7746' },
    ])
    expect(card.licenses[0].title).toBe('Л-1')
    expect(card.predecessors).toEqual([{ name: 'Старое ООО', inn: '7700000000', ogrn: null }])
    expect(card.successors).toEqual([])
    expect(card.contacts).toEqual([])
  })
  it('warns about debts, invalid data, liquidation and a disqualified head', () => {
    expect(card.alerts).toEqual([{ tone: 'warn', text: expect.stringContaining('Есть недоимки') }])
    const bad = buildCompanyCard({
      name: { full_with_opf: 'X' },
      state: { status: 'LIQUIDATED', liquidation_date: 1500000000000 },
      invalid: true,
      management: { name: 'Н', disqualified: true },
      address: { value: 'a', invalidity: { code: 1 } },
    })
    expect(bad.status).toEqual({ label: 'Ликвидирована', tone: 'bad' })
    expect(bad.alerts.map((alert) => alert.tone)).toEqual(['bad', 'bad', 'warn', 'bad'])
  })
  it('does not invent anything for an almost empty answer', () => {
    const empty = buildCompanyCard({ inn: '7707083893' })
    expect(empty.title).toBe('Название не указано')
    expect(empty.status).toBeNull()
    expect(empty.founders).toEqual([])
    expect(empty.finance).toBeNull()
    expect(empty.management.head).toEqual([])
    expect(empty.alerts).toEqual([])
  })
})
