/* Разбор ответа DaData в карточку компании. Только чтение: ничего не сохраняется и не меняется.
   Ответ приходит как есть, поэтому каждое поле читается осторожно: чего нет, того нет, ничего не придумываем. */

export type Raw = Record<string, unknown>
export type Row = { label: string; value: string }
export type Tone = 'ok' | 'warn' | 'bad' | 'neutral'
export type Alert = { tone: Tone; text: string }

const isObject = (value: unknown): value is Raw => !!value && typeof value === 'object' && !Array.isArray(value)
export const obj = (value: unknown): Raw => (isObject(value) ? value : {})
export const list = (value: unknown): Raw[] => (Array.isArray(value) ? value.filter(isObject) : [])
export const text = (value: unknown): string | null =>
  typeof value === 'string' && value.trim()
    ? value.trim()
    : typeof value === 'number' && Number.isFinite(value)
      ? String(value)
      : null

// ---- ввод ----

export type CompanyQuery = { kind: 'inn' | 'ogrn'; value: string }

function innValid(digits: string) {
  const n = [...digits].map(Number)
  const sum = (weights: number[]) => (weights.reduce((total, weight, index) => total + weight * n[index], 0) % 11) % 10
  if (n.length === 10) return sum([2, 4, 10, 3, 5, 9, 4, 6, 8]) === n[9]
  if (n.length === 12)
    return sum([7, 2, 4, 10, 3, 5, 9, 4, 6, 8]) === n[10] && sum([3, 7, 2, 4, 10, 3, 5, 9, 4, 6, 8]) === n[11]
  return false
}
function ogrnValid(digits: string) {
  const modulus = digits.length === 13 ? 11n : 13n
  return (BigInt(digits.slice(0, -1)) % modulus) % 10n === BigInt(digits.at(-1)!)
}

/** Что ввёл оператор -> ИНН или ОГРН, либо текст ошибки для показа. Те же правила, что на сервере. */
export function parseCompanyQuery(raw: string): { query: CompanyQuery } | { error: string } {
  const digits = raw.trim().replace(/[\s-]/g, '')
  if (!digits) return { error: 'Введите ИНН (10 или 12 цифр) или ОГРН (13 или 15 цифр).' }
  if (!/^[0-9]+$/.test(digits))
    return { error: 'Введите только цифры: ИНН (10 или 12 цифр) или ОГРН (13 или 15 цифр).' }
  if (digits.length === 10 || digits.length === 12)
    return innValid(digits)
      ? { query: { kind: 'inn', value: digits } }
      : { error: 'ИНН не прошёл проверку контрольной суммы: проверьте цифры.' }
  if (digits.length === 13 || digits.length === 15)
    return ogrnValid(digits)
      ? { query: { kind: 'ogrn', value: digits } }
      : { error: 'ОГРН не прошёл проверку контрольной суммы: проверьте цифры.' }
  return { error: `В номере ${digits.length} цифр. ИНН — 10 или 12 цифр, ОГРН — 13 или 15 цифр.` }
}

// ---- форматирование ----

/** DaData отдаёт даты числом (миллисекунды, UTC). */
export function formatDate(value: unknown): string | null {
  if (typeof value === 'number' && Number.isFinite(value)) {
    const date = new Date(value)
    return Number.isNaN(date.getTime()) ? null : date.toLocaleDateString('ru-RU', { timeZone: 'UTC' })
  }
  const asText = text(value)
  if (asText && /^\d{4}-\d{2}-\d{2}/.test(asText)) return asText.slice(0, 10).split('-').reverse().join('.')
  return asText
}
export function formatMoney(value: unknown): string | null {
  if (typeof value !== 'number' || !Number.isFinite(value)) return null
  return `${new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 2 }).format(value)} ₽`
}
const number = (value: unknown) => (typeof value === 'number' && Number.isFinite(value) ? value : null)

const fullName = (fio: unknown): string | null => {
  const f = obj(fio)
  return [f.surname, f.name, f.patronymic].map(text).filter(Boolean).join(' ') || null
}

export const statusLabels: Record<string, string> = {
  ACTIVE: 'Действует',
  LIQUIDATING: 'Ликвидируется',
  LIQUIDATED: 'Ликвидирована',
  BANKRUPT: 'Банкротство',
  REORGANIZING: 'Реорганизация',
}
const statusTone = (status: string | null): Tone =>
  status === 'ACTIVE'
    ? 'ok'
    : status === 'LIQUIDATING' || status === 'REORGANIZING'
      ? 'warn'
      : status
        ? 'bad'
        : 'neutral'
const kindLabels: Record<string, string> = { LEGAL: 'Юридическое лицо', INDIVIDUAL: 'Индивидуальный предприниматель' }
const branchLabels: Record<string, string> = { MAIN: 'Головная организация', BRANCH: 'Филиал' }

/** Доля учредителя: процент, десятичная дробь или обыкновенная дробь. */
export function formatShare(share: unknown): string | null {
  const s = obj(share)
  const value = number(s.value)
  if (s.type === 'FRACTION' || (s.numerator != null && s.denominator != null)) {
    const numerator = number(s.numerator)
    const denominator = number(s.denominator)
    if (numerator !== null && denominator !== null) return `${numerator}/${denominator}`
  }
  if (value === null) return null
  const percent = s.type === 'DECIMAL' ? value * 100 : value
  return `${new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 4 }).format(percent)}%`
}

// ---- карточка ----

export type Person = { name: string; role: string | null; inn: string | null; extra: string | null }
export type Founder = {
  name: string
  kind: string | null
  inn: string | null
  ogrn: string | null
  share: string | null
}
export type Activity = { code: string; name: string | null; main: boolean }
export type License = { title: string; rows: Row[] }
export type Relative = { name: string; inn: string | null; ogrn: string | null }

export type CompanyCard = {
  title: string
  shortName: string | null
  status: { label: string; tone: Tone } | null
  identifiers: Row[]
  alerts: Alert[]
  registration: Row[]
  address: Row[]
  management: { head: Row[]; others: Person[] }
  founders: Founder[]
  capital: string | null
  finance: { rows: Row[]; year: string | null } | null
  activities: { main: Row[]; all: Activity[] }
  authorities: Row[]
  registers: Row[]
  contacts: Row[]
  licenses: License[]
  predecessors: Relative[]
  successors: Relative[]
}

const rows = (items: [string, unknown][]): Row[] =>
  items.flatMap(([label, value]) => {
    const shown = typeof value === 'string' ? value : text(value)
    return shown ? [{ label, value: shown }] : []
  })

const authority = (value: unknown) => {
  const a = obj(value)
  return [text(a.name), text(a.code) && `код ${text(a.code)}`].filter(Boolean).join(', ') || null
}
const relatives = (value: unknown): Relative[] =>
  list(value).map((item) => ({
    name: text(item.name) ?? 'Название не указано',
    inn: text(item.inn),
    ogrn: text(item.ogrn),
  }))

export function buildCompanyCard(data: Raw, providerFields: Raw = {}): CompanyCard {
  const name = obj(data.name)
  const state = obj(data.state)
  const stateCode = text(state.status)
  const address = obj(data.address)
  const addressData = obj(address.data)
  const management = obj(data.management)
  const finance = obj(data.finance)
  const documents = obj(data.documents)
  const authorities = obj(data.authorities)
  const capital = obj(data.capital)

  const alerts: Alert[] = []
  if (data.invalid === true) alerts.push({ tone: 'bad', text: 'В реестре отмечены недостоверные сведения о компании.' })
  if (management.disqualified === true)
    alerts.push({ tone: 'bad', text: 'Руководитель числится дисквалифицированным.' })
  if (address.invalidity) alerts.push({ tone: 'warn', text: 'Адрес отмечен как недостоверный.' })
  const liquidation = formatDate(state.liquidation_date)
  if (liquidation) alerts.push({ tone: 'bad', text: `Дата ликвидации: ${liquidation}.` })
  const debt = number(finance.debt)
  if (debt && debt > 0) alerts.push({ tone: 'warn', text: `Есть недоимки: ${formatMoney(debt)}.` })

  const otherManagers: Person[] = list(data.managers).map((item) => ({
    name: text(item.name) ?? fullName(item.fio) ?? 'Имя не указано',
    role: text(item.post),
    inn: text(item.inn),
    extra: formatDate(item.start_date) && `с ${formatDate(item.start_date)}`,
  }))
  const founders: Founder[] = list(data.founders).map((item) => ({
    name: text(item.name) ?? fullName(item.fio) ?? 'Имя не указано',
    kind: item.type === 'LEGAL' ? 'Организация' : item.type === 'PHYSICAL' ? 'Физическое лицо' : null,
    inn: text(item.inn),
    ogrn: text(item.ogrn),
    share: formatShare(item.share),
  }))

  const okveds = list(data.okveds).map((item) => ({
    code: text(item.code) ?? '—',
    name: text(item.name),
    main: item.main === true,
  }))
  const financeRows = rows([
    ['Доходы', formatMoney(finance.income)],
    ['Расходы', formatMoney(finance.expense)],
    ['Недоимки', formatMoney(finance.debt)],
    ['Штрафы', formatMoney(finance.penalty)],
  ])
  const smb = obj(documents.smb)
  const contactRows = [
    ...list(data.phones).map((item) => ({ label: 'Телефон', value: text(item.value) ?? '' })),
    ...list(data.emails).map((item) => ({ label: 'Почта', value: text(item.value) ?? '' })),
  ].filter((row) => row.value)

  return {
    title: text(name.full_with_opf) ?? text(providerFields.value) ?? text(name.short_with_opf) ?? 'Название не указано',
    shortName: text(name.short_with_opf) !== text(name.full_with_opf) ? text(name.short_with_opf) : null,
    status: stateCode ? { label: statusLabels[stateCode] ?? stateCode, tone: statusTone(stateCode) } : null,
    identifiers: rows([
      ['ИНН', data.inn],
      ['КПП', data.kpp],
      ['ОГРН', data.ogrn],
      ['Тип', kindLabels[String(data.type)] ?? text(data.type)],
      ['Подразделение', branchLabels[String(data.branch_type)] ?? text(data.branch_type)],
      ['Число филиалов', number(data.branch_count) ? String(data.branch_count) : null],
    ]),
    alerts,
    registration: rows([
      ['Дата регистрации', formatDate(state.registration_date)],
      ['Дата присвоения ОГРН', formatDate(data.ogrn_date)],
      ['Организационно-правовая форма', text(obj(data.opf).full) ?? text(obj(data.opf).short)],
      ['Дата ликвидации', liquidation],
      ['Сведения актуальны на', formatDate(state.actuality_date)],
    ]),
    address: rows([
      ['Адрес', text(address.unrestricted_value) ?? text(address.value)],
      ['Индекс', addressData.postal_code],
      ['Регион', text(addressData.region_with_type)],
      ['Налоговая инспекция по адресу', text(addressData.tax_office)],
    ]),
    management: {
      head: rows([
        ['Руководитель', management.name],
        ['Должность', management.post],
        ['В должности с', formatDate(management.start_date)],
      ]),
      others: otherManagers,
    },
    founders,
    capital: capital.value != null ? formatMoney(number(capital.value)) : null,
    finance:
      financeRows.length || finance.year || finance.tax_system
        ? {
            rows: [...rows([['Система налогообложения', text(finance.tax_system)]]), ...financeRows],
            year: text(finance.year),
          }
        : null,
    activities: {
      main: rows([
        ['Основной ОКВЭД', data.okved],
        ['Версия ОКВЭД', data.okved_type],
        ['Численность сотрудников', number(data.employee_count) !== null ? String(data.employee_count) : null],
      ]),
      all: okveds,
    },
    authorities: rows([
      ['Налоговый орган регистрации', authority(authorities.fts_registration)],
      ['Налоговый орган отчётности', authority(authorities.fts_report)],
      ['Пенсионный фонд', authority(authorities.pf)],
      ['Социальное страхование', authority(authorities.sif)],
    ]),
    registers: rows([
      [
        'Реестр МСП',
        smb.category
          ? `${text(smb.category)}${formatDate(smb.issue_date) ? `, с ${formatDate(smb.issue_date)}` : ''}`
          : null,
      ],
      ['ОКПО', data.okpo],
      ['ОКТМО', data.oktmo],
      ['ОКАТО', data.okato],
      ['ОКОГУ', data.okogu],
      ['ОКФС', data.okfs],
    ]),
    contacts: contactRows,
    licenses: list(data.licenses).map((item) => ({
      title: [text(item.series), text(item.number)].filter(Boolean).join(' ') || 'Номер не указан',
      rows: rows([
        ['Выдана', formatDate(item.issue_date)],
        ['Кем выдана', text(item.issue_authority)],
        ['Действует с', formatDate(item.valid_from)],
        ['Действует до', formatDate(item.valid_to)],
        ['Приостановлена', formatDate(item.suspend_date)],
        [
          'Виды деятельности',
          Array.isArray(item.activities) ? item.activities.map(text).filter(Boolean).join('; ') : null,
        ],
      ]),
    })),
    predecessors: relatives(data.predecessors),
    successors: relatives(data.successors),
  }
}

/** Подписи для дерева «Все данные DaData»; незнакомые ключи показываются как есть. */
export const rawLabels: Record<string, string> = {
  name: 'Наименование',
  full_with_opf: 'Полное наименование',
  short_with_opf: 'Краткое наименование',
  full: 'Полное',
  short: 'Краткое',
  latin: 'Латиницей',
  inn: 'ИНН',
  kpp: 'КПП',
  ogrn: 'ОГРН',
  ogrn_date: 'Дата присвоения ОГРН',
  type: 'Тип',
  branch_type: 'Подразделение',
  branch_count: 'Число филиалов',
  state: 'Состояние',
  status: 'Статус',
  actuality_date: 'Сведения актуальны на',
  registration_date: 'Дата регистрации',
  liquidation_date: 'Дата ликвидации',
  code: 'Код',
  opf: 'Организационно-правовая форма',
  management: 'Руководитель',
  post: 'Должность',
  start_date: 'Дата начала',
  disqualified: 'Дисквалификация',
  managers: 'Руководители',
  founders: 'Учредители',
  fio: 'ФИО',
  surname: 'Фамилия',
  patronymic: 'Отчество',
  gender: 'Пол',
  share: 'Доля',
  numerator: 'Числитель',
  denominator: 'Знаменатель',
  value: 'Значение',
  invalid: 'Недостоверные сведения',
  invalidity: 'Недостоверность',
  capital: 'Уставный капитал',
  okved: 'Основной ОКВЭД',
  okved_type: 'Версия ОКВЭД',
  okveds: 'Виды деятельности',
  main: 'Основной',
  okpo: 'ОКПО',
  okato: 'ОКАТО',
  oktmo: 'ОКТМО',
  okogu: 'ОКОГУ',
  okfs: 'ОКФС',
  address: 'Адрес',
  unrestricted_value: 'Полное значение',
  data: 'Данные',
  postal_code: 'Индекс',
  country: 'Страна',
  region_with_type: 'Регион',
  city_with_type: 'Город',
  street_with_type: 'Улица',
  house: 'Дом',
  block: 'Корпус',
  flat: 'Помещение',
  tax_office: 'Налоговая инспекция',
  authorities: 'Государственные органы',
  fts_registration: 'Налоговый орган регистрации',
  fts_report: 'Налоговый орган отчётности',
  pf: 'Пенсионный фонд',
  sif: 'Социальное страхование',
  documents: 'Документы',
  smb: 'Реестр МСП',
  category: 'Категория',
  licenses: 'Лицензии',
  series: 'Серия',
  number: 'Номер',
  issue_date: 'Дата выдачи',
  issue_authority: 'Кем выдана',
  suspend_date: 'Дата приостановки',
  valid_from: 'Действует с',
  valid_to: 'Действует до',
  activities: 'Виды деятельности',
  addresses: 'Адреса',
  finance: 'Финансы',
  year: 'Год',
  income: 'Доходы',
  expense: 'Расходы',
  debt: 'Недоимки',
  penalty: 'Штрафы',
  tax_system: 'Система налогообложения',
  employee_count: 'Численность сотрудников',
  phones: 'Телефоны',
  emails: 'Почта',
  predecessors: 'Правопредшественники',
  successors: 'Правопреемники',
  source: 'Источник сведений',
  qc: 'Код качества',
  hid: 'Идентификатор DaData',
  citizenship: 'Гражданство',
  okveds_count: 'Число ОКВЭД',
}
