/** Render the returned DaData fields as text, including nested and unknown fields. */
const labels = {
  name:'Наименование', full_with_opf:'Полное наименование', short_with_opf:'Краткое наименование',
  inn:'ИНН', kpp:'КПП', kpp_largest:'КПП крупнейшего налогоплательщика', ogrn:'ОГРН / ОГРНИП',
  ogrn_date:'Дата выдачи ОГРН', type:'Тип', branch_type:'Подразделение', branch_count:'Число филиалов',
  state:'Состояние', status:'Статус', actuality_date:'Дата актуальности', registration_date:'Дата регистрации',
  liquidation_date:'Дата ликвидации', opf:'Организационно-правовая форма', full:'Полное', short:'Краткое',
  code:'Код', value:'Значение', unrestricted_value:'Полное значение', source:'Исходные сведения',
  management:'Руководитель', post:'Должность', start_date:'Дата начала', disqualified:'Дисквалификация',
  managers:'Руководители', founders:'Учредители', fio:'ФИО', surname:'Фамилия', patronymic:'Отчество',
  share:'Доля', numerator:'Числитель', denominator:'Знаменатель', invalidity:'Недостоверность',
  invalid:'Признак недостоверных сведений', decision:'Решение', court_name:'Суд',
  predecessors:'Правопредшественники', successors:'Правопреемники', capital:'Уставный капитал',
  okved:'Основной ОКВЭД', okved_type:'Версия ОКВЭД', okveds:'Виды деятельности', main:'Основной',
  okpo:'ОКПО', okato:'ОКАТО', oktmo:'ОКТМО', okogu:'ОКОГУ', okfs:'ОКФС',
  address:'Адрес', data:'Данные', postal_code:'Индекс', country:'Страна', region_with_type:'Регион',
  city_with_type:'Город', street_with_type:'Улица', house:'Дом', block:'Корпус', flat:'Помещение',
  authorities:'Государственные органы', fts_registration:'Налоговый орган регистрации',
  fts_report:'Налоговый орган отчётности', pf:'Пенсионный фонд', sif:'Социальное страхование',
  documents:'Документы', pf_registration:'Регистрация в пенсионном фонде', sif_registration:'Регистрация в ФСС',
  smb:'Реестр малого и среднего предпринимательства', category:'Категория',
  licenses:'Лицензии', number:'Номер', series:'Серия', issue_date:'Дата выдачи',
  issue_authority:'Выдавший орган', suspend_date:'Дата приостановки', suspend_authority:'Орган приостановки',
  valid_from:'Действует с', valid_to:'Действует до', activities:'Виды деятельности', addresses:'Адреса действия',
  finance:'Финансовые показатели', finance_history:'История финансовой отчётности', year:'Год', metrics:'Показатели',
  income:'Доходы', revenue:'Выручка', expense:'Расходы', debt:'Недоимки', penalty:'Штрафы',
  tax_system:'Система налогообложения', employee_count:'Численность сотрудников',
  phones:'Телефоны', emails:'Электронная почта', sites:'Сайты', domain:'Домен', contact:'Контактное лицо',
  region:'Регион', city:'Город', timezone:'Часовой пояс', country_code:'Код страны',
  city_code:'Код города', provider:'Провайдер', date:'Дата', gender:'Пол',
};
const displayValues = {
  ACTIVE:'Действующая', LIQUIDATING:'Ликвидируется', LIQUIDATED:'Ликвидирована',
  BANKRUPT:'Банкротство', REORGANIZING:'Реорганизация', MAIN:'Головная организация',
  BRANCH:'Филиал', LEGAL:'Юридическое лицо', INDIVIDUAL:'Индивидуальный предприниматель',
};

function element(tag, text, cls) {
  const node = document.createElement(tag);
  if (text !== undefined && text !== null) node.textContent = String(text);
  if (cls) node.className = cls;
  return node;
}

function scalar(key, value) {
  if (value === null || value === '') return 'Нет данных';
  if (typeof value === 'boolean') return value ? 'Да' : 'Нет';
  if (typeof value === 'number' && (key === 'date' || key.endsWith('_date') || key === 'valid_from' || key === 'valid_to')) {
    const date = new Date(value);
    if (!Number.isNaN(date.getTime())) return date.toLocaleDateString('ru-RU', {timeZone:'UTC'});
  }
  return typeof value === 'string' && Object.hasOwn(displayValues, value) ? displayValues[value] : String(value);
}

function appendValue(container, key, value, overrideLabel) {
  const label = overrideLabel || (Object.hasOwn(labels, key) ? labels[key] : key.replaceAll('_', ' '));
  if (value !== null && typeof value === 'object') {
    const group = element('details', null, 'company-details-group');
    const entries = Array.isArray(value)
      ? value.map((item, index) => [String(index + 1), item])
      : Object.entries(value);
    group.append(element('summary', label + (Array.isArray(value) ? ' (' + entries.length + ')' : '')));
    if (!entries.length) group.append(element('p', 'Нет данных'));
    else for (const [childKey, childValue] of entries) appendValue(group, childKey, childValue);
    container.append(group);
    return;
  }
  const row = element('div', null, 'company-details-row');
  row.append(element('span', label, 'company-details-label'), element('span', scalar(key, value)));
  container.append(row);
}

export function renderCompanyData(data, providerFields = {}) {
  const container = element('div', null, 'company-details-data');
  const information = [
    ['Наименование', data.name?.full_with_opf || providerFields.value],
    ['ИНН', data.inn],
    ['КПП', data.kpp],
    ['ОГРН / ОГРНИП', data.ogrn],
    ['Подразделение', data.branch_type],
    ['Статус', data.state?.status],
    ['Дата регистрации', data.state?.registration_date],
    ['Адрес', data.address?.unrestricted_value || data.address?.value],
    ['Руководитель', data.management?.name],
    ['Должность', data.management?.post],
    ['Основной ОКВЭД', data.okved],
  ];
  const table = element('table', null, 'company-details-table');
  const body = element('tbody');
  for (const [label, value] of information) {
    const row = element('tr');
    const header = element('th', label);
    header.setAttribute('scope', 'row');
    const key = label === 'Дата регистрации' ? 'registration_date' : '';
    row.append(header, element('td', scalar(key, value ?? null)));
    body.append(row);
  }
  table.append(body);
  container.append(table);
  const additional = element('details', null, 'company-details-all');
  additional.append(element('summary', 'Все сведения DaData'));
  const providerLabels = {value:'Наименование DaData', unrestricted_value:'Полное наименование DaData'};
  for (const [key, value] of Object.entries(providerFields)) {
    const overrideLabel = Object.hasOwn(providerLabels, key) ? providerLabels[key] : undefined;
    appendValue(additional, key, value, overrideLabel);
  }
  for (const [key, value] of Object.entries(data)) appendValue(additional, key, value);
  if (!Object.keys(data).length && !Object.keys(providerFields).length) additional.append(element('p', 'DaData не вернула подробные сведения.'));
  container.append(additional);
  return container;
}
