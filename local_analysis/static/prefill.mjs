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
    if (options.length > 1) { plan.set(key, {state: 'conflict', value: '', claim: null, changed: false, alternatives: options}); continue; }
    const [only] = options;
    plan.set(key, {state: !only.ok ? 'check' : only.uncertain ? 'uncertain' : 'ok', value: only.value, claim: only.claim,
      changed: only.changed, alternatives: []});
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
