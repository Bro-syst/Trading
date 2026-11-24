/* Turns the model's candidate values into form values.
   Nothing here saves anything: the operator sees the prefilled form, corrects it and confirms. The formats
   are the ones the local service accepts on save (routes.py), so a recognised value is not refused later. */

const DIGITS = {
  'company.inn': [10, 12], 'company.kpp': [9], 'company.ogrn': [13, 15], 'bank.bik': [9], 'bank.account': [20],
};
const DECIMAL = new Set(['terms.source_rate', 'terms.final_rate', 'terms.markup_pp', 'terms.amount', 'terms.minimum',
  'terms.delivery_days_min', 'terms.delivery_days_max', 'invoice.amount']);
const DATES = new Set(['invoice.date', 'invoice.due_date']);
const COLORS = {green: 'green', 'зелёный': 'green', 'зеленый': 'green', yellow: 'yellow', 'жёлтый': 'yellow', 'желтый': 'yellow'};
const DAY_TYPES = {working: 'working', 'рабочие': 'working', 'рабочий': 'working', calendar: 'calendar', 'календарные': 'calendar',
  'календарный': 'calendar', unspecified: 'unspecified'};
// Free text, a long list of rows or the client text are never guessed from candidates.
const SKIP = new Set(['client_text', 'terms.groups']);

// The same list as the main application (web_core.VAT_VALUES); the portal classifies exactly these values.
export const VAT_VALUES = ['НДС 22%', 'НДС 20%', 'НДС 10%', 'НДС 7%', 'НДС 5%', 'НДС 0%', 'Безотчёт', 'Без НДС', 'не указан'];
const VAT_KEYS = new Set(['terms.vat_condition', 'terms.company_vat']);

/** The list item a recognised VAT wording stands for, or null when it is not clear. */
export function vatValue(raw) {
  const text = String(raw ?? '').trim().toLowerCase().replace(/ё/g, 'е').replace(/\s+/g, ' ');
  if (!text) return null;
  const exact = VAT_VALUES.find(value => value.toLowerCase().replace(/ё/g, 'е') === text);
  if (exact) return exact;
  if (/без\s*ндс|не\s*облага|ндс\s*не\s*(?:облагается|начисля)/.test(text)) return 'Без НДС';
  if (/безотчет/.test(text)) return 'Безотчёт';
  const rate = text.match(/(?:ндс|nds)\D{0,12}?(\d{1,2})\s*%|(\d{1,2})\s*%\s*(?:ндс|nds)/);
  const number = rate && (rate[1] || rate[2]);
  return number && ['22', '20', '10', '7', '5', '0'].includes(number) ? `НДС ${number}%` : null;
}

// The same list as the main application (the card's "Выдача"; web_core accepts exactly these values).
export const DELIVERY_VALUES = ['День в день', 'Следующий день', 'Через день', '3 - 4 дня'];

/** The list item a recognised delivery wording stands for, or null when it is not clear. */
export function deliveryValue(raw) {
  const text = String(raw ?? '').trim().toLowerCase().replace(/ё/g, 'е').replace(/\s+/g, ' ');
  if (!text) return null;
  const exact = DELIVERY_VALUES.find(value => value.toLowerCase() === text);
  if (exact) return exact;
  if (/3\s*[-–—]\s*4|3\s*(?:или|до)\s*4|три\s*[-–—]?\s*четыре/.test(text)) return '3 - 4 дня';
  if (/день\s*в\s*день|в\s*тот\s*же\s*день|в\s*день\s*обращения|сегодня/.test(text)) return 'День в день';
  if (/через\s*(?:1\s*|один\s*)?день|послезавтра|(?:^|\s)т\s*\+\s*2(?:\s|$)|(?:^|\s)t\s*\+\s*2(?:\s|$)/.test(text)) return 'Через день';
  if (/следующ|завтра|на\s*след|(?:^|\s)[тt]\s*\+\s*1(?:\s|$)/.test(text)) return 'Следующий день';
  return null;
}

const pad = value => String(value).padStart(2, '0');

/** One candidate value in the form's format: {value, ok}. `ok: false` keeps the raw text so the operator can fix it. */
export function normalize(key, raw) {
  const text = String(raw ?? '').trim();
  if (!text) return {value: '', ok: false};
  if (DIGITS[key]) {
    const digits = text.replace(/\D/g, '');
    return {value: DIGITS[key].includes(digits.length) ? digits : text, ok: DIGITS[key].includes(digits.length)};
  }
  if (DECIMAL.has(key)) {
    const value = text.replace(/[\s ]/g, '').replace(/₽|%|руб(?:лей|\.)?|р\.|п\.п\.|rub/gi, '').replace(',', '.');
    const pattern = key === 'terms.markup_pp' || key === 'terms.amount' || key === 'terms.minimum' || key === 'invoice.amount'
      ? /^-?(0|[1-9][0-9]*)(\.[0-9]+)?$/ : /^(0|[1-9][0-9]*)(\.[0-9]+)?$/;
    return pattern.test(value) ? {value, ok: true} : {value: text, ok: false};
  }
  if (DATES.has(key)) {
    let match = text.match(/^(\d{1,2})[./](\d{1,2})[./](\d{4})$/);
    if (match) return validDate(match[3], match[2], match[1], text);
    match = text.match(/^(\d{4})-(\d{2})-(\d{2})$/);
    return match ? validDate(match[1], match[2], match[3], text) : {value: text, ok: false};
  }
  if (VAT_KEYS.has(key)) {
    const value = vatValue(text);
    return value ? {value, ok: true} : {value: text, ok: false};
  }
  if (key === 'terms.delivery_original') {
    const value = deliveryValue(text);
    return value ? {value, ok: true} : {value: text, ok: false};
  }
  if (key === 'terms.color') {
    const value = COLORS[text.toLowerCase()];
    return value ? {value, ok: true} : {value: text, ok: false};
  }
  if (key === 'terms.delivery_day_type') {
    const value = DAY_TYPES[text.toLowerCase()];
    return value ? {value, ok: true} : {value: text, ok: false};
  }
  return {value: text, ok: true};
}

function validDate(year, month, day, original) {
  const date = new Date(Number(year), Number(month) - 1, Number(day));
  const real = date.getFullYear() === Number(year) && date.getMonth() === Number(month) - 1 && date.getDate() === Number(day);
  return real ? {value: `${year}-${pad(month)}-${pad(day)}`, ok: true} : {value: original, ok: false};
}

/**
 * Plans the prefill. Returns a Map: form key -> {state, value, claim, changed, alternatives}.
 * state: 'ok' (one value), 'uncertain' (the model was unsure), 'check' (not in the expected format),
 * 'conflict' (several different values: nothing is filled, the operator chooses).
 * `claim` is attached only while the value equals the candidate exactly: the service accepts a source
 * assertion for an exact candidate only.
 */
export function planPrefill(claims, keys) {
  const wanted = new Set(keys.filter(key => !SKIP.has(key)));
  const byName = new Map();
  for (const claim of claims || []) {
    if (!wanted.has(claim?.name) || claim.value == null || String(claim.value).trim() === '') continue;
    if (!byName.has(claim.name)) byName.set(claim.name, []);
    byName.get(claim.name).push(claim);
  }
  const plan = new Map();
  for (const [key, list] of byName) {
    const options = [];
    for (const claim of list) {
      const result = normalize(key, claim.value);
      const existing = options.find(item => item.value === result.value);
      if (existing) { existing.uncertain ||= claim.uncertain === true; continue; }
      options.push({value: result.value, ok: result.ok, claim, changed: result.value !== claim.value, uncertain: claim.uncertain === true});
    }
    if (options.length > 1) { plan.set(key, {state: 'conflict', value: '', claim: null, changed: false, alternatives: options, excerpt: null}); continue; }
    const [only] = options;
    plan.set(key, {state: !only.ok ? 'check' : only.uncertain ? 'uncertain' : 'ok', value: only.value, claim: only.claim,
      changed: only.changed, alternatives: [], excerpt: only.claim.excerpt ?? null});
  }
  // The model often keeps only the wording of the price ("7,5%") and leaves the rate itself empty: the incoming
  // rate is taken from that wording when it is a plain percentage, and marked for checking.
  const original = plan.get('terms.source_rate_original');
  if (wanted.has('terms.source_rate') && !plan.has('terms.source_rate') && original && original.state !== 'conflict') {
    const rate = normalize('terms.source_rate', original.value);
    if (rate.ok) plan.set('terms.source_rate', {state: 'uncertain', value: rate.value, claim: null, changed: true, alternatives: [], excerpt: original.excerpt});
  }
  return plan;
}

/** Splits a text into plain and highlighted parts for the given fragments (the first occurrence of each). */
export function highlightParts(text, fragments) {
  const source = String(text ?? '');
  const ranges = [];
  for (const fragment of fragments || []) {
    const needle = String(fragment ?? '').trim();
    if (needle.length < 2) continue;
    const at = source.indexOf(needle);
    if (at >= 0) ranges.push([at, at + needle.length]);
  }
  ranges.sort((a, b) => a[0] - b[0]);
  const merged = [];
  for (const range of ranges) {
    const last = merged.at(-1);
    if (last && range[0] <= last[1]) last[1] = Math.max(last[1], range[1]); else merged.push([...range]);
  }
  const parts = [];
  let cursor = 0;
  for (const [start, end] of merged) {
    if (start > cursor) parts.push({text: source.slice(cursor, start), mark: false});
    parts.push({text: source.slice(start, end), mark: true});
    cursor = end;
  }
  if (cursor < source.length) parts.push({text: source.slice(cursor), mark: false});
  return parts.length ? parts : [{text: source, mark: false}];
}
