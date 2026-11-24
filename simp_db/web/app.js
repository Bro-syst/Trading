'use strict';
/* База рынка: интерфейс. Без сборки и библиотек; все данные выводятся через textContent, а не innerHTML. */
const $ = id => document.getElementById(id);
const ICONS = {green: '🟢', yellow: '🟡', red: '🔴', unknown: '⚪'};
const STATUS = {actual: 'актуально', check: 'требует проверки', archive: 'архив'};
const PLATFORM = {telegram: 'Telegram', whatsapp: 'WhatsApp', other: 'другое'};
// «Тип запроса» — внутренняя пометка карточки; в текст для получателя она не попадает.
const REQUEST_TYPE = {receive_payment: 'Получить оплату', send_payment: 'Отправить оплату'};
const DEFAULT_REQUEST_TYPE = 'receive_payment';
const state = {meta: {vat_values: []}, days: [], day: null, scope: 'in', transfer: null, tab: 'offers', chats: [], groups: [], companies: [], offers: {items: [], total: 0}, filters: {q: '', chat_id: '', group_id: '', color: '', status: '', request_type: '', date_from: '', date_to: '', rate_min: '', rate_max: '', include_archived: ''}, offset: 0};

function h(tag, attrs, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value === false || value == null) continue;
    if (key === 'class') node.className = value;
    else if (key.startsWith('on')) node.addEventListener(key.slice(2), value);
    else if (key === 'value') node.value = value;
    else node.setAttribute(key, value === true ? '' : value);
  }
  for (const child of children.flat()) if (child != null && child !== false) node.append(child.nodeType ? child : String(child));
  return node;
}
const button = (label, onclick, cls = 'secondary', extra = {}) => h('button', {type: 'button', class: cls, onclick, ...extra}, label);
const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
const today = () => new Date().toLocaleDateString('sv-SE');
// Рабочий день хранится в браузере; по умолчанию это сегодняшняя дата.
function savedDay() { try { return localStorage.getItem('market.day') || today(); } catch { return today(); } }
function saveDay(day) { try { localStorage.setItem('market.day', day); } catch { /* без сохранения тоже работает */ } }
state.day = savedDay();
const dayLabel = day => { const d = new Date(day + 'T12:00:00'); return Number.isNaN(d.valueOf()) ? day : d.toLocaleDateString('ru-RU', {day: '2-digit', month: '2-digit', weekday: 'short'}); };
const shiftDay = (day, delta) => { const d = new Date(day + 'T12:00:00'); d.setDate(d.getDate() + delta); return d.toLocaleDateString('sv-SE'); };
// Поиск идёт по всем дням: иначе карточку, которой нет в этом дне, нельзя было бы найти, чтобы отметить.
const effectiveScope = () => (state.filters.q.trim() && state.scope === 'in' ? 'all' : state.scope);

let toastTimer = null;
function toast(text, error = false, action = null) {
  const node = $('toast');
  node.className = 'toast' + (error ? ' error' : '');
  node.replaceChildren(text);
  if (action) node.append(' ', h('button', {type: 'button', class: 'toast-action', onclick: guarded(async () => { node.hidden = true; await action.handler(); })}, action.label));
  node.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { node.hidden = true; }, error ? 7000 : action ? 9000 : 2600);
}

async function api(path, {method = 'GET', body} = {}) {
  const headers = {'X-Requested-With': 'market-base'};
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  const reply = await fetch('/api' + path, {method, headers, body: body === undefined ? undefined : JSON.stringify(body), cache: 'no-store'});
  const data = await reply.json().catch(() => null);
  if (!reply.ok) throw new Error(data?.error || `Ошибка ${reply.status}`);
  return data;
}
const guarded = fn => async (...args) => { try { await fn(...args); } catch (error) { toast(error.message, true); } };

// ------------------------------------------------------------------ текст карточки и экспорт
const SEPARATOR = '\n\n────────\n\n';
// Текст карточки формирует сервер (store.client_text): здесь он только показывается и копируется.
const clientTexts = items => items.map(o => o.client_text).join(SEPARATOR);
function download(name, content, type) {
  const url = URL.createObjectURL(new Blob([content], {type}));
  const link = h('a', {href: url, download: name});
  document.body.append(link); link.click(); link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1500);
}
async function copyText(text, notify = true) {
  try { await navigator.clipboard.writeText(text); }
  catch { const area = h('textarea'); area.value = text; document.body.append(area); area.select(); document.execCommand('copy'); area.remove(); }
  if (notify) toast('Скопировано');
}
const query = (extra = {}) => {
  const params = new URLSearchParams();
  const view = state.transfer ? {day: state.transfer.from, scope: 'in', not_day: state.day} : {day: state.day, scope: effectiveScope()};
  for (const [key, value] of Object.entries({...state.filters, ...view, ...extra})) if (value !== '' && value != null) params.set(key, value);
  return params.toString();
};
// Весь отбор страницами по 1000: ни копирование, ни экспорт, ни «Перенести все» не обрезаются.
async function selection() {
  const items = [];
  for (;;) {
    const page = await api('/offers?' + query({limit: 1000, offset: items.length}));
    items.push(...page.items);
    if (!page.items.length || items.length >= page.total) return items;
  }
}
async function exportHtml() {
  const items = await selection();
  const cards = items.map(o => `<article><h2>${esc(o.company.name)} ${ICONS[o.color] || '⚪'}</h2><pre>${esc(o.client_text)}</pre></article>`).join('');
  download('подборка_предложений.html', `<!doctype html><html lang="ru"><meta charset="utf-8"><title>Подборка предложений</title><style>body{font:15px system-ui;max-width:900px;margin:30px auto;background:#f4f6fa;color:#17283b;padding:0 15px}article{background:#fff;border:1px solid #d8e1eb;border-radius:12px;margin:15px 0;padding:18px 20px}h2{margin:0 0 8px;font-size:1.1rem}pre{margin:0;font:inherit;white-space:pre-wrap;line-height:1.6}</style><h1>Подборка предложений</h1><p>Записей: ${items.length} · ${esc(new Date().toLocaleString('ru-RU'))}</p>${cards}</html>`, 'text/html;charset=utf-8');
}

// ------------------------------------------------------------------ загрузка данных
async function loadRefs() {
  const [chats, groups, companies, meta, days] = await Promise.all([api('/chats'), api('/groups'), api('/companies'), api('/meta'), api('/days')]);
  state.days = days.items; state.chats = chats.items; state.groups = groups.items; state.companies = companies.items; state.meta = meta;
  $('stats').textContent = `Чатов: ${meta.chats} · компаний: ${meta.companies} · групп: ${meta.groups} · предложений: ${meta.offers}`;
}
async function loadOffers(append = false) {
  if (!append) state.offset = 0;
  const result = await api('/offers?' + query({limit: 100, offset: state.offset}));
  state.offers = append ? {...result, items: [...state.offers.items, ...result.items]} : result;
  renderOffers();
}

// ------------------------------------------------------------------ вкладка «Предложения»
function select(id, options, value, label) {
  const node = h('select', {id}, h('option', {value: ''}, label), options.map(([v, text]) => h('option', {value: v}, text)));
  node.value = value;
  return node;
}
let searchTimer = null;
const dayCount = () => state.days.find(d => d.day === state.day)?.offers ?? 0;
function renderDayCount() {
  const node = $('day-count');
  if (node) node.textContent = `В дне ${dayLabel(state.day)}: ${dayCount()} ${dayCount() === 1 ? 'карточка' : 'карточек'}`;
}
async function setDay(day) {
  if (!day) return;
  state.day = day; saveDay(day);
  renderOffersShell(); await loadOffers();
}
function startTransfer() {
  const sources = state.days.filter(d => d.day !== state.day);
  if (!sources.length) { toast('Других дней с карточками пока нет', true); return; }
  const from = (sources.find(d => d.day < state.day) || sources[0]).day;
  state.transfer = {from, selected: new Set()};
  renderOffersShell(); guarded(() => loadOffers())();
}
function stopTransfer() { state.transfer = null; state.scope = 'in'; guarded(async () => { await loadRefs(); renderOffersShell(); await loadOffers(); })(); }
// Отмена массового переноса: тот же вызов с active=false.
const undoMark = ids => ({label: 'Отменить', handler: async () => { await api('/days/mark', {method: 'POST', body: {offer_ids: ids, day: state.day, active: false}}); await loadRefs(); await loadOffers(); toast('Перенос отменён'); }});
async function moveToToday(ids) {
  const result = await api('/days/mark', {method: 'POST', body: {offer_ids: ids, day: state.day, active: true}});
  if (state.transfer) ids.forEach(id => state.transfer.selected.delete(id));
  await loadRefs(); await loadOffers();
  toast(`Перенесено в ${dayLabel(state.day)}: ${result.count}`, false, undoMark(ids));
}
function renderTransferCount() {
  const node = $('transfer-count'), move = $('transfer-move');
  if (!node || !state.transfer) return;
  const n = state.transfer.selected.size, total = state.offers.total;
  node.textContent = total ? `Ещё не перенесено: ${total} · выбрано: ${n}` : 'Всё перенесено';
  if (move) { move.textContent = `Перенести выбранные (${n})`; move.disabled = !n; }
}
function transferBar() {
  const sources = state.days.filter(d => d.day !== state.day);
  const picker = select('transfer-from', sources.map(d => [d.day, `${dayLabel(d.day)} · карточек: ${d.offers}`]), state.transfer.from, '');
  picker.firstChild.remove(); picker.value = state.transfer.from;
  picker.addEventListener('change', guarded(async () => { state.transfer = {from: picker.value, selected: new Set()}; await loadOffers(); }));
  return h('div', {class: 'panel daybar transfer'},
    h('div', {class: 'daynav'}, h('b', null, `Перенос в текущий день ${dayLabel(state.day)}`), h('span', {class: 'muted'}, 'из дня:'), picker, h('span', {class: 'grow'}), button('Готово', stopTransfer, 'secondary')),
    h('div', {class: 'daybar-row'}, h('strong', {id: 'transfer-count'}),
      button('Выбрать все', () => { document.querySelectorAll('#offers-list .pick input').forEach(i => { if (!i.checked) i.click(); }); }, 'secondary'),
      h('button', {id: 'transfer-move', type: 'button', class: 'primary', onclick: guarded(() => moveToToday([...state.transfer.selected]))}, 'Перенести выбранные (0)'),
      button('Перенести все', guarded(async () => {
        const ids = (await selection()).map(o => o.id);
        if (ids.length && confirm(`Перенести в день ${dayLabel(state.day)} все карточки (${ids.length}) из дня ${dayLabel(state.transfer.from)}, которых там ещё нет?`)) await moveToToday(ids);
      }), 'secondary')),
    h('p', {class: 'muted'}, 'Перенесённые карточки исчезают из этого списка: что осталось, ещё не перенесено. В старом дне они остаются. Поиск и фильтры работают и здесь.'));
}
function dayBar() {
  if (state.transfer) return transferBar();
  const picker = h('input', {type: 'date', value: state.day, 'aria-label': 'Рабочий день'});
  picker.addEventListener('change', guarded(() => setDay(picker.value)));
  const scopes = [['in', 'В этом дне'], ['out', 'Не в этом дне'], ['all', 'Все дни']];
  return h('div', {class: 'panel daybar'},
    h('div', {class: 'daynav'}, h('b', null, 'Рабочий день'),
      button('◀', guarded(() => setDay(shiftDay(state.day, -1))), 'secondary', {'aria-label': 'Предыдущий день'}), picker,
      button('▶', guarded(() => setDay(shiftDay(state.day, 1))), 'secondary', {'aria-label': 'Следующий день'}),
      button('Сегодня', guarded(() => setDay(today())), 'secondary'),
      h('span', {class: 'muted'}, dayLabel(state.day))),
    h('div', {class: 'daybar-row'},
      h('strong', {id: 'day-count'}),
      h('div', {class: 'segmented', role: 'group', 'aria-label': 'Какие карточки показывать'}, scopes.map(([value, label]) =>
        h('button', {type: 'button', class: state.scope === value ? 'active' : '', onclick: guarded(async () => { state.scope = value; renderOffersShell(); await loadOffers(); })}, label))),
      h('span', {id: 'day-hint', class: 'muted', hidden: !(state.filters.q.trim() && state.scope === 'in')}, 'Идёт поиск: показаны все дни'),
      h('span', {class: 'grow'}),
      button('Перенести из другого дня…', startTransfer, 'secondary')));
}
function renderOffersShell() {
  const root = $('tab-offers');
  const f = state.filters;
  const bind = (node, key, immediate = false) => {
    node.addEventListener(node.tagName === 'SELECT' || node.type === 'date' || node.type === 'checkbox' ? 'change' : 'input', () => {
      f[key] = node.type === 'checkbox' ? (node.checked ? '1' : '') : node.value;
      clearTimeout(searchTimer);
      searchTimer = setTimeout(guarded(() => loadOffers()), immediate || node.tagName === 'SELECT' ? 0 : 250);
    });
    return node;
  };
  const search = bind(h('input', {class: 'search', type: 'search', placeholder: 'Поиск: компания, ИНН, чат, текст или вид работ — например «строительные работы»', 'aria-label': 'Поиск', value: f.q}), 'q');
  const field = (label, node) => h('label', null, label, node);
  root.replaceChildren(
    dayBar(),
    h('div', {class: 'panel'}, search,
      h('div', {class: 'filters gap-top'},
        field('Чат', bind(select('f-chat', state.chats.map(c => [c.id, c.name]), f.chat_id, 'Все'), 'chat_id')),
        field('Группа', bind(select('f-group', state.groups.map(g => [g.id, g.name]), f.group_id, 'Все'), 'group_id')),
        field('Светофор', bind(select('f-color', Object.entries(ICONS).map(([k, v]) => [k, `${v} ${k === 'unknown' ? 'не определён' : k === 'green' ? 'зелёный' : k === 'yellow' ? 'жёлтый' : 'красный'}`]), f.color, 'Все'), 'color')),
        field('Тип запроса', bind(select('f-request-type', Object.entries(REQUEST_TYPE), f.request_type, 'Все'), 'request_type')),
        field('Статус', bind(select('f-status', Object.entries(STATUS), f.status, 'Все, кроме архива'), 'status')),
        field('Дата предложения с', bind(h('input', {type: 'date', value: f.date_from}), 'date_from')),
        field('Дата предложения по', bind(h('input', {type: 'date', value: f.date_to}), 'date_to')),
        field('Ставка от, %', bind(h('input', {type: 'number', step: 'any', value: f.rate_min}), 'rate_min')),
        field('Ставка до, %', bind(h('input', {type: 'number', step: 'any', value: f.rate_max}), 'rate_max')),
        h('label', {class: 'check'}, bind(h('input', {type: 'checkbox', checked: f.include_archived === '1'}), 'include_archived'), 'Показывать архив')),
      h('div', {class: 'bar gap-top'},
        button('＋ Добавить предложение', () => openOffer(), 'primary'),
        button('Сбросить фильтры', guarded(async () => { Object.keys(f).forEach(k => { f[k] = ''; }); state.scope = 'in'; renderOffersShell(); await loadOffers(); })),
        h('span', {class: 'grow'}),
        button('Копировать отбор', guarded(async () => copyText(clientTexts(await selection())))),
        button('Экспорт HTML', guarded(exportHtml)),
        button('TXT', guarded(async () => download('предложения.txt', clientTexts(await selection()), 'text/plain'))),
        button('CSV (Excel)', () => { location.href = '/api/export.csv?' + query(); }))),
    h('div', {id: 'offers-count', class: 'muted'}),
    h('div', {id: 'offers-list', class: 'cards'}),
    h('div', {id: 'offers-more', class: 'bar'}));
}
async function uploadFile(offerId, file) {
  const reply = await fetch(`/api/offers/${offerId}/files`, {
    method: 'POST', cache: 'no-store', body: file,
    headers: {'X-Requested-With': 'market-base', 'Content-Type': 'application/octet-stream', 'X-File-Name': encodeURIComponent(file.name || 'файл')},
  });
  const data = await reply.json().catch(() => null);
  if (!reply.ok) throw new Error(`${file.name}: ${data?.error || 'не удалось загрузить'}`);
  return data;
}
async function uploadFiles(offerId, files) {
  const list = [...files];
  for (const [index, file] of list.entries()) {
    toast(`Загрузка файла ${index + 1} из ${list.length}: ${file.name}`);
    await uploadFile(offerId, file);
  }
  await refreshAll();
  toast(list.length === 1 ? 'Файл прикреплён' : `Прикреплено файлов: ${list.length}`);
}
const fileSize = bytes => bytes >= 1048576 ? (bytes / 1048576).toFixed(1).replace('.', ',') + ' МБ' : Math.max(1, Math.round(bytes / 1024)) + ' КБ';
const fileIcon = mime => mime === 'application/pdf' ? '📄' : mime.startsWith('image/') ? '🖼️' : mime.includes('sheet') || mime.includes('excel') ? '📊' : '📎';
const fileAction = (id, action) => guarded(async () => {
  const result = await api(`/files/${id}/${action}`, {method: 'POST', body: {}});
  if (action === 'remove') { await refreshAll(); toast('Файл отвязан (на диске остался)'); } else toast(result.message, !result.ok);
});
function fileRow(f) {
  const row = h('div', {class: 'file' + (f.present === false ? ' missing' : ''), draggable: f.present !== false ? 'true' : null, title: 'Перетащите файл мышью в чат или на рабочий стол (Chrome, Edge)'},
    h('span', {class: 'file-icon'}, fileIcon(f.mime)), h('span', {class: 'file-name'}, f.name), h('span', {class: 'muted'}, fileSize(f.size)),
    f.present === false ? h('span', {class: 'warning'}, 'файла нет в папке') : null,
    f.present !== false ? [button('Копировать файл', fileAction(f.id, 'copy'), 'text'), button('В папке', fileAction(f.id, 'reveal'), 'text'), button('Открыть', fileAction(f.id, 'open'), 'text'),
      h('a', {class: 'link', href: `/api/files/${f.id}/download`}, 'Скачать')] : null,
    button('✕', () => { if (confirm(`Отвязать файл «${f.name}» от предложения? На диске он останется.`)) fileAction(f.id, 'remove')(); }, 'text', {'aria-label': 'Отвязать файл', title: 'Отвязать от предложения'}));
  row.addEventListener('dragstart', e => {
    const url = `${location.origin}/api/files/${f.id}/download`;
    e.dataTransfer.effectAllowed = 'copy';
    e.dataTransfer.setData('DownloadURL', `${f.mime}:${f.name}:${url}`);
    e.dataTransfer.setData('text/uri-list', url);
  });
  return row;
}
function copyButton(label, text, cls) {
  const node = button(label, async () => {
    await copyText(text, false);
    node.textContent = 'Скопировано ✓'; node.classList.add('done');
    setTimeout(() => { node.textContent = label; node.classList.remove('done'); }, 1600);
  }, cls);
  return node;
}
function attachButton(o) {
  const input = h('input', {type: 'file', multiple: true, hidden: true});
  input.addEventListener('change', guarded(async () => { if (input.files.length) await uploadFiles(o.id, input.files); }));
  return h('span', null, button('📎 Прикрепить файл', () => input.click(), 'text'), input);
}
function enableDrop(card, o) {
  const hasFiles = e => [...(e.dataTransfer?.types || [])].includes('Files');
  card.addEventListener('dragover', e => { if (hasFiles(e)) { e.preventDefault(); card.classList.add('drop'); } });
  card.addEventListener('dragleave', e => { if (!card.contains(e.relatedTarget)) card.classList.remove('drop'); });
  card.addEventListener('drop', guarded(async e => {
    card.classList.remove('drop');
    if (!hasFiles(e)) return;
    e.preventDefault();
    await uploadFiles(o.id, e.dataTransfer.files);
  }));
}
function offerCard(o) {
  const card = offerCardBody(o);
  enableDrop(card, o);
  return card;
}
function dayButton(o) {
  const inDay = o.days.includes(state.day);
  if (inDay) return h('button', {type: 'button', class: 'secondary day-on', disabled: true}, `✓ В текущем дне ${dayLabel(state.day)}`);
  return button(`→ Перенести в текущий день (${dayLabel(state.day)})`, guarded(async () => {
    await api('/days/mark', {method: 'POST', body: {offer_ids: [o.id], day: state.day, active: true}});
    state.days = (await api('/days')).items;
    const scope = effectiveScope(), updated = await api('/offers/' + o.id);
    const node = document.querySelector(`[data-offer="${o.id}"]`);
    state.offers.items = state.offers.items.map(x => (x.id === o.id ? updated : x));
    if (state.transfer || (node?.closest('#offers-list') && scope === 'out')) { state.offers.total -= 1; node?.remove(); renderTransferCount(); }
    else node?.replaceWith(offerCard(updated));
    renderDayCount();
    toast(`Карточка перенесена в день ${dayLabel(state.day)}`, false, undoMark([o.id]));
  }), 'primary day-off');
}
function offerCardBody(o) {
  const service = [o.raw_text && 'Исходный текст:\n' + o.raw_text, o.note && 'Примечание: ' + o.note, o.source_ref && 'Источник: ' + o.source_ref].filter(Boolean);
  const inDay = o.days.includes(state.day);
  const pick = state.transfer ? h('label', {class: 'pick'}, h('input', {type: 'checkbox', checked: state.transfer.selected.has(o.id), 'aria-label': 'Выбрать для переноса', onchange: e => { e.target.checked ? state.transfer.selected.add(o.id) : state.transfer.selected.delete(o.id); renderTransferCount(); }})) : null;
  return h('article', {class: 'card' + (inDay ? ' in-day' : ''), 'data-color': o.color, 'data-status': o.status, 'data-offer': o.id},
    h('header', {class: 'card-top'},
      h('div', {class: 'title'}, pick, h('span', {class: 'light', title: ({green: 'зелёный', yellow: 'жёлтый', red: 'красный', unknown: 'светофор не определён'})[o.color]}, ICONS[o.color] || '⚪'), h('h3', null, o.company.name)),
      h('div', {class: 'meta'},
        h('span', {class: 'chip request-type ' + (o.request_type || DEFAULT_REQUEST_TYPE), title: 'Тип запроса (внутренняя пометка, в текст не попадает)'}, REQUEST_TYPE[o.request_type] || REQUEST_TYPE[DEFAULT_REQUEST_TYPE]),
        h('span', {class: 'chip'}, o.date), o.files.length ? h('span', {class: 'chip'}, '📎 ' + o.files.length) : null,
        h('span', {class: 'chip'}, `${o.chat.name} · ${PLATFORM[o.chat.platform] || ''}`),
        h('span', {class: 'chip status-' + o.status}, STATUS[o.status]))),
    h('div', {class: 'daystrip'}, h('span', {class: 'muted'}, 'Актуально в днях:'), o.days.length ? o.days.slice(0, 8).map(d => h('span', {class: 'chip day' + (d === state.day ? ' current' : '')}, dayLabel(d))) : h('span', {class: 'muted'}, 'не отмечено'), o.days.length > 8 ? h('span', {class: 'muted'}, `и ещё ${o.days.length - 8}`) : null),
    h('div', {class: 'message'}, h('pre', {class: 'message-text'}, o.client_text), copyButton('Копировать', o.client_text, 'primary copy')),
    h('div', {class: 'files'}, o.files.map(fileRow),
      h('div', {class: 'files-bar'}, attachButton(o), o.files.length ? h('span', {class: 'muted hint'}, 'Отправка: «Копировать файл» → ⌘V / Ctrl+V в чате WhatsApp или Telegram, затем «Копировать» текст → вставить в подпись. Или перетащите файл мышью.') : h('span', {class: 'muted hint'}, 'Перетащите файл на карточку, чтобы прикрепить'))),
    o.match?.length ? h('div', {class: 'match'}, 'Найдено: ' + o.match.join(' · ')) : null,
    service.length ? h('details', null, h('summary', null, 'Источник и примечание'), h('pre', null, service.join('\n\n'))) : null,
    h('div', {class: 'dayaction'}, dayButton(o)),
    h('div', {class: 'card-actions'},
      copyButton('Копировать с источником', o.full_text, 'text'),
      button('Повторить', () => openOffer(o, 'repeat'), 'text'),
      button('Изменить', () => openOffer(o, 'edit'), 'text'),
      button('Компания', guarded(() => openCompany(o.company.id)), 'text'),
      button(o.status === 'archive' ? 'Вернуть из архива' : 'В архив', guarded(async () => {
        await api('/offers/' + o.id, {method: 'PATCH', body: {status: o.status === 'archive' ? 'check' : 'archive'}});
        await loadOffers(); toast(o.status === 'archive' ? 'Предложение возвращено' : 'Предложение в архиве');
      }), 'text')));
}
function renderOffers() {
  if (!$('offers-list')) renderOffersShell();
  const {items, total} = state.offers;
  $('offers-count').textContent = `Найдено: ${total}` + (items.length < total ? ` · показано ${items.length}` : '');
  $('offers-list').replaceChildren(...(items.length ? items.map(offerCard) : [h('div', {class: 'panel empty'}, state.transfer ? 'В выбранном дне не осталось карточек, которые ещё не перенесены.' : state.scope === 'in' && !state.filters.q.trim() ? 'В этом дне пока нет карточек. Найдите компанию поиском и нажмите «→ Перенести в текущий день» или перенесите карточки из другого дня (кнопка «Перенести из другого дня…»).' : 'Ничего не найдено. Измените фильтры или добавьте предложение.')]));
  $('offers-more').replaceChildren(...(items.length < total ? [button('Показать ещё', guarded(async () => { state.offset = items.length; await loadOffers(true); }))] : []));
  renderDayCount(); renderTransferCount();
  const hint = $('day-hint'); if (hint) hint.hidden = !(state.filters.q.trim() && state.scope === 'in');
}

// ------------------------------------------------------------------ форма предложения
function openOffer(source, mode = 'new') {
  const o = source || {};
  const dialog = $('dialog');
  const defaultChat = o.chat?.id ?? (state.filters.chat_id ? Number(state.filters.chat_id) : state.chats.find(c => !c.archived)?.id ?? '');
  const chatSelect = select('o-chat', state.chats.filter(c => !c.archived || c.id === o.chat?.id).map(c => [c.id, c.name]), defaultChat, 'Новый чат…');
  const newChat = h('input', {placeholder: 'Название нового чата', 'aria-label': 'Название нового чата'});
  const newPlatform = select('o-platform', Object.entries(PLATFORM), 'telegram', 'Платформа');
  newPlatform.firstChild.remove();
  const newRow = h('div', {class: 'full bar'}, h('div', {class: 'grow'}, newChat), h('div', null, newPlatform));
  const toggleNew = () => { newRow.hidden = chatSelect.value !== ''; };
  const company = h('input', {list: 'companies-list', value: o.company?.name ?? '', required: true, 'aria-label': 'Компания'});
  const inn = h('input', {value: o.company?.inn ?? '', inputmode: 'numeric', placeholder: '10 или 12 цифр', 'aria-label': 'ИНН'});
  company.addEventListener('change', () => {
    const matches = state.companies.filter(c => c.name.toLowerCase() === company.value.trim().toLowerCase());
    if (matches.length === 1 && !inn.value) inn.value = matches[0].inn;
  });
  const picks = h('div', {class: 'group-picks'}, state.groups.map(g => h('label', null, h('input', {type: 'checkbox', value: g.id, checked: o.groups?.some(x => x.id === g.id)}), g.name)));
  const extraGroups = h('input', {placeholder: 'Другие группы через запятую (будут созданы)', 'aria-label': 'Другие группы'});
  const rates = h('div');
  const addRate = (rate = {percent: '', delivery: ''}) => rates.append(h('div', {class: 'rate-row'},
    h('input', {value: rate.percent ?? '', placeholder: '%', inputmode: 'decimal', 'aria-label': 'Ставка, %'}),
    h('input', {value: rate.delivery ?? '', placeholder: 'срок / условие, например «отгрузка через день»', 'aria-label': 'Срок'}),
    button('✕', e => e.target.closest('.rate-row').remove(), 'text', {'aria-label': 'Убрать ставку'})));
  (o.rates?.length ? o.rates : [{}]).forEach(addRate);
  const text = (value, rows = 3) => h('textarea', {rows}, value ?? '');
  const raw = text(o.raw_text, 5), note = text(o.note, 2), payment = text(o.payment_terms, 2);
  const requestType = h('select', {'aria-label': 'Тип запроса'}, Object.entries(REQUEST_TYPE).map(([key, label]) => h('option', {value: key}, label)));
  requestType.value = mode === 'new' ? DEFAULT_REQUEST_TYPE : (o.request_type || DEFAULT_REQUEST_TYPE);
  const date = h('input', {type: 'date', required: true, value: mode === 'repeat' || mode === 'new' ? state.day : o.date});
  const vatKnown = state.meta.vat_values.includes(o.vat ?? '');
  const vat = h('select', null, h('option', {value: ''}, 'не указан'), state.meta.vat_values.map(v => h('option', {value: v}, v)),
    o.vat && !vatKnown ? h('option', {value: o.vat}, o.vat + ' (прежнее значение, выберите из списка)') : null);
  vat.value = o.vat ?? '';
  const pending = [];
  const pendingList = h('ul', {class: 'pending'});
  const drawPending = () => pendingList.replaceChildren(...pending.map(file => h('li', null, `${fileIcon(file.type || '')} ${file.name} · ${fileSize(file.size)} `, button('✕', () => { pending.splice(pending.indexOf(file), 1); drawPending(); }, 'text', {'aria-label': 'Убрать'}))));
  const addPending = files => { pending.push(...files); drawPending(); };
  const picker = h('input', {type: 'file', multiple: true, hidden: true});
  picker.addEventListener('change', () => { addPending([...picker.files]); picker.value = ''; });
  const dropzone = h('div', {class: 'dropzone', tabindex: '0', role: 'button'}, 'Перетащите файлы сюда или нажмите, чтобы выбрать — они сохранятся в папку и привяжутся к предложению');
  dropzone.addEventListener('click', () => picker.click());
  dropzone.addEventListener('dragover', e => { e.preventDefault(); dropzone.classList.add('drop'); });
  dropzone.addEventListener('dragleave', () => dropzone.classList.remove('drop'));
  dropzone.addEventListener('drop', e => { e.preventDefault(); dropzone.classList.remove('drop'); addPending([...e.dataTransfer.files]); });
  const minimum = h('input', {value: o.min_amount ?? ''}), source_ref = h('input', {value: o.source_ref ?? ''});
  const statusSelect = select('o-status', Object.entries(STATUS), mode === 'edit' ? o.status : 'check', ''); statusSelect.firstChild.remove();
  const colors = h('div', {class: 'colors'}, Object.entries(ICONS).map(([key, icon]) => h('label', null, h('input', {type: 'radio', name: 'color', value: key, checked: (o.color || 'unknown') === key}), icon + ' ' + ({green: 'зелёный', yellow: 'жёлтый', red: 'красный', unknown: 'не определён'})[key])));
  const f = (label, node, full = false) => h('label', {class: full ? 'full' : null}, label, node);
  const title = {new: 'Новое предложение', repeat: 'Повтор предложения (новая запись, прежняя сохраняется)', edit: 'Изменение предложения'}[mode];
  const form = h('form', {method: 'dialog'},
    h('h2', null, title),
    h('div', {class: 'form'},
      f('Тип запроса', requestType, true),
      f('Дата *', date), f('Чат *', chatSelect),
      newRow,
      f('Компания *', company), f('ИНН', inn),
      f('Группы (товарные направления)', picks, true), f('', extraGroups, true),
      h('div', {class: 'full'}, h('label', null, 'Ставки и сроки'), rates, button('＋ Ещё ставка', () => addRate(), 'text')),
      f('НДС', vat), f('Минимальная сумма', minimum),
      f('Условия приёма оплат', payment, true), f('Светофор', colors), f('Статус', statusSelect),
      f('Источник (ссылка, ячейка, сообщение)', source_ref, true), f('Исходный текст', raw, true), f('Примечание', note, true),
      h('div', {class: 'full'}, h('label', null, 'Файлы (счёт, документ, скриншот)'), dropzone, picker, pendingList)),
    h('div', {class: 'dialog-actions'}, h('button', {class: 'primary', type: 'submit'}, 'Сохранить'), button('Отмена', () => dialog.close())));
  chatSelect.addEventListener('change', toggleNew);
  form.addEventListener('submit', guarded(async event => {
    event.preventDefault();
    const groups = [...picks.querySelectorAll('input:checked')].map(i => Number(i.value)).concat(extraGroups.value.split(',').map(s => s.trim()).filter(Boolean));
    const body = {
      request_type: requestType.value, date: date.value, company_name: company.value.trim(), inn: inn.value.trim(), groups,
      rates: [...rates.querySelectorAll('.rate-row')].map(row => { const [p, d] = row.querySelectorAll('input'); return {percent: p.value.trim(), delivery: d.value.trim()}; }).filter(r => r.percent || r.delivery),
      vat: vat.value, min_amount: minimum.value, payment_terms: payment.value, color: form.querySelector('input[name=color]:checked').value,
      status: statusSelect.value, source_ref: source_ref.value, raw_text: raw.value, note: note.value,
    };
    if (chatSelect.value) body.chat_id = Number(chatSelect.value);
    else { body.chat_name = newChat.value.trim(); body.chat_platform = newPlatform.value; }
    let saved;
    if (mode === 'edit') saved = await api('/offers/' + o.id, {method: 'PATCH', body});
    else saved = await api('/offers', {method: 'POST', body: mode === 'repeat' ? {...body, supersedes_id: o.id} : body});
    dialog.close();
    if (pending.length) { try { await uploadFiles(saved.id, pending); } catch (error) { await refreshAll(); toast(error.message + ' — предложение сохранено, файл можно прикрепить на карточке', true); return; } }
    else { await refreshAll(); toast('Сохранено'); }
  }));
  dialog.replaceChildren(h('datalist', {id: 'companies-list'}, state.companies.map(c => h('option', {value: c.name}, c.inn))), form);
  toggleNew();
  dialog.showModal();
}

// ------------------------------------------------------------------ вкладка «Чаты»
function renderChats() {
  const rows = state.chats.map(c => h('tr', null,
    h('td', null, h('b', null, c.name), c.archived ? h('span', {class: 'chip status-archive'}, 'архив') : null),
    h('td', null, PLATFORM[c.platform]), h('td', null, c.offers), h('td', null, c.last_date || '—'), h('td', {class: 'muted'}, c.note),
    h('td', null, button('Предложения', () => { Object.keys(state.filters).forEach(k => { state.filters[k] = ''; }); state.filters.chat_id = String(c.id); switchTab('offers'); }, 'text'),
      button('Изменить', () => openChat(c), 'text'))));
  $('tab-chats').replaceChildren(h('div', {class: 'panel'},
    h('div', {class: 'bar'}, h('h2', {class: 'grow'}, 'Чаты — источники предложений'), button('＋ Новый чат', () => openChat(), 'primary')),
    h('p', {class: 'muted'}, 'Чат — это канал или переписка, откуда пришло предложение. Чаты создаются здесь или прямо в форме предложения; удалять их нельзя, только архивировать.'),
    h('div', {class: 'scroll'}, h('table', null, h('thead', null, h('tr', null, ['Чат', 'Платформа', 'Предложений', 'Последнее', 'Заметка', ''].map(t => h('th', null, t)))), h('tbody', null, rows)))));
}
function openChat(chat) {
  const dialog = $('dialog');
  const name = h('input', {value: chat?.name ?? '', required: true}), platform = select('c-platform', Object.entries(PLATFORM), chat?.platform ?? 'telegram', ''); platform.firstChild.remove();
  const note = h('textarea', {rows: 3}, chat?.note ?? ''), archived = h('input', {type: 'checkbox', checked: chat?.archived});
  const form = h('form', {method: 'dialog'}, h('h2', null, chat ? 'Чат' : 'Новый чат'),
    h('div', {class: 'form'}, h('label', {class: 'full'}, 'Название *', name), h('label', null, 'Платформа', platform), chat ? h('label', {class: 'check'}, archived, 'В архиве') : null,
      h('label', {class: 'full'}, 'Заметка', note)),
    h('div', {class: 'dialog-actions'}, h('button', {class: 'primary', type: 'submit'}, 'Сохранить'), button('Отмена', () => dialog.close())));
  form.addEventListener('submit', guarded(async event => {
    event.preventDefault();
    const body = {name: name.value, platform: platform.value, note: note.value};
    if (chat) { body.archived = archived.checked; await api('/chats/' + chat.id, {method: 'PATCH', body}); } else await api('/chats', {method: 'POST', body});
    dialog.close(); await refreshAll(); toast('Сохранено');
  }));
  dialog.replaceChildren(form); dialog.showModal();
}

// ------------------------------------------------------------------ вкладка «Компании»
let companyQuery = '';
function renderCompanies() {
  const root = $('tab-companies');
  const list = h('div', {class: 'scroll'});
  const draw = items => list.replaceChildren(h('table', null, h('thead', null, h('tr', null, ['Компания', 'ИНН', 'Предложений', 'Последнее', ''].map(t => h('th', null, t)))),
    h('tbody', null, items.map(c => h('tr', null, h('td', null, h('b', null, c.name)), h('td', null, c.inn || '—'), h('td', null, c.offers), h('td', null, c.last_date || '—'),
      h('td', null, button('Открыть', guarded(() => openCompany(c.id)), 'text')))))));
  const input = h('input', {class: 'search', type: 'search', placeholder: 'Название или ИНН', value: companyQuery, 'aria-label': 'Поиск компании'});
  let timer = null;
  input.addEventListener('input', () => { clearTimeout(timer); timer = setTimeout(guarded(async () => { companyQuery = input.value; draw((await api('/companies?q=' + encodeURIComponent(companyQuery))).items); }), 200); });
  root.replaceChildren(h('div', {class: 'panel'}, h('h2', null, 'Компании'), h('p', {class: 'muted'}, 'Компании с одинаковым названием и разными ИНН хранятся отдельно. Объединять записи по похожим названиям автоматически нельзя.'), input), h('div', {class: 'panel'}, list));
  api('/companies?q=' + encodeURIComponent(companyQuery)).then(r => draw(r.items)).catch(e => toast(e.message, true));
}
async function openCompany(id) {
  const c = await api('/companies/' + id);
  const dialog = $('dialog');
  const name = h('input', {value: c.name, required: true}), inn = h('input', {value: c.inn, inputmode: 'numeric'}), note = h('textarea', {rows: 3}, c.note);
  const form = h('form', {method: 'dialog'}, h('h2', null, 'Компания'),
    c.same_inn.length ? h('p', {class: 'warning'}, 'Этот ИНН указан и у других записей: ' + c.same_inn.map(x => x.name).join('; ') + '. Проверьте, не дубль ли это.') : null,
    h('div', {class: 'form'}, h('label', {class: 'full'}, 'Название *', name), h('label', null, 'ИНН', inn), h('label', {class: 'full'}, 'Заметка', note)),
    h('div', {class: 'dialog-actions'}, h('button', {class: 'primary', type: 'submit'}, 'Сохранить'), button('Закрыть', () => dialog.close())),
    h('h3', {class: 'gap-top'}, `История предложений (${c.offers.length})`),
    h('div', {class: 'cards'}, c.offers.map(offerCard)));
  form.addEventListener('submit', guarded(async event => { event.preventDefault(); await api('/companies/' + id, {method: 'PATCH', body: {name: name.value, inn: inn.value, note: note.value}}); dialog.close(); await refreshAll(); toast('Сохранено'); }));
  dialog.replaceChildren(form); dialog.showModal();
}

// ------------------------------------------------------------------ вкладка «Группы»
function renderGroups() {
  const rows = state.groups.map(g => h('tr', null,
    h('td', null, h('b', null, g.name), g.builtin ? h('span', {class: 'chip'}, 'справочник') : h('span', {class: 'chip status-check'}, 'своя')),
    h('td', {class: 'muted'}, g.aliases.join(', ') || '—'), h('td', null, g.offers),
    h('td', null, button('Изменить', () => openGroup(g), 'text'), button('Объединить', () => openMerge(g), 'text'),
      button('Предложения', () => { Object.keys(state.filters).forEach(k => { state.filters[k] = ''; }); state.filters.group_id = String(g.id); switchTab('offers'); }, 'text'))));
  $('tab-groups').replaceChildren(h('div', {class: 'panel'},
    h('div', {class: 'bar'}, h('h2', {class: 'grow'}, 'Товарные группы'), button('＋ Новая группа', () => openGroup(), 'primary')),
    h('p', {class: 'muted'}, 'Группа — поисковая метка предложения. Синонимы нужны для поиска («строительные работы» найдёт группу «Работы и прочие услуги»); они не доказывают, что компания принимает любую номенклатуру группы.'),
    h('div', {class: 'scroll'}, h('table', null, h('thead', null, h('tr', null, ['Группа', 'Синонимы', 'Предложений', ''].map(t => h('th', null, t)))), h('tbody', null, rows)))));
}
function openGroup(group) {
  const dialog = $('dialog');
  const name = h('input', {value: group?.name ?? '', required: true}), aliases = h('textarea', {rows: 5}, (group?.aliases || []).join('\n'));
  const form = h('form', {method: 'dialog'}, h('h2', null, group ? 'Группа' : 'Новая группа'),
    h('div', {class: 'form'}, h('label', {class: 'full'}, 'Название *', name), h('label', {class: 'full'}, 'Синонимы (каждый с новой строки)', aliases)),
    h('div', {class: 'dialog-actions'}, h('button', {class: 'primary', type: 'submit'}, 'Сохранить'), button('Отмена', () => dialog.close())));
  form.addEventListener('submit', guarded(async event => {
    event.preventDefault();
    const body = {name: name.value, aliases: aliases.value.split('\n').map(s => s.trim()).filter(Boolean)};
    await api(group ? '/groups/' + group.id : '/groups', {method: group ? 'PATCH' : 'POST', body});
    dialog.close(); await refreshAll(); toast('Сохранено');
  }));
  dialog.replaceChildren(form); dialog.showModal();
}
function openMerge(group) {
  const dialog = $('dialog');
  const target = select('m-target', state.groups.filter(g => g.id !== group.id).map(g => [g.id, g.name]), '', 'Выберите группу');
  const form = h('form', {method: 'dialog'}, h('h2', null, `Объединить «${group.name}» с другой группой`),
    h('p', {class: 'muted'}, 'Предложения и синонимы переедут в выбранную группу, название этой группы станет её синонимом. Действие нельзя отменить.'), h('label', null, 'Куда', target),
    h('div', {class: 'dialog-actions'}, h('button', {class: 'primary', type: 'submit'}, 'Объединить'), button('Отмена', () => dialog.close())));
  form.addEventListener('submit', guarded(async event => {
    event.preventDefault();
    if (!target.value) throw new Error('Выберите группу');
    await api(`/groups/${group.id}/merge`, {method: 'POST', body: {into_id: Number(target.value)}});
    dialog.close(); await refreshAll(); toast('Группы объединены');
  }));
  dialog.replaceChildren(form); dialog.showModal();
}

// ------------------------------------------------------------------ вкладка «Данные»
function renderData() {
  const file = h('input', {type: 'file', accept: '.json,application/json'});
  const result = h('div');
  const run = (dry) => guarded(async () => {
    if (!file.files[0]) throw new Error('Выберите файл экспорта');
    const data = JSON.parse(await file.files[0].text());
    const report = await api('/import?dry_run=' + (dry ? '1' : '0'), {method: 'POST', body: data});
    const line = (title, o) => `${title}: новых ${o.created ?? 0}, уже было ${o.existing ?? 0}`;
    result.replaceChildren(h('div', {class: 'panel'}, h('b', null, dry ? 'Предпросмотр (ничего не записано)' : 'Загружено'),
      ['chats', 'companies', 'groups', 'offers'].map(k => h('div', null, line({chats: 'Чаты', companies: 'Компании', groups: 'Группы', offers: 'Предложения'}[k], {created: report.created[k], existing: report.existing[k]}))),
      report.skipped.length ? h('div', {class: 'warning'}, `Пропущено записей: ${report.skipped.length}`) : null,
      dry ? button('Загрузить в базу', run(false), 'primary gap-top') : null));
    if (!dry) { await refreshAll(); toast('Загружено'); }
  });
  $('tab-data').replaceChildren(
    h('div', {class: 'panel'}, h('h2', null, 'Помощь агента (Claude, Codex и др.)'),
      h('p', {class: 'muted'}, 'Бросьте агенту в чат файл и текст сообщения: он определит источник (чат), заполнит карточки по правилам этого проекта, покажет черновик и запишет после вашего подтверждения. Агенту нужен доступ к папке проекта и терминалу.'),
      h('div', {class: 'bar'},
        button('Скопировать промпт запуска для агента', guarded(async () => copyText((await api('/agent-prompt?kind=launch')).text)), 'primary'),
        button('Скопировать правила заполнения', guarded(async () => copyText((await api('/agent-prompt')).text))))),
    h('div', {class: 'panel'}, h('h2', null, 'Выгрузка'),
      h('p', {class: 'muted'}, 'Полный экспорт (чаты, компании, группы, предложения, ставки) в JSON формата market-base-export v1 — этот файл можно загрузить в другую такую же базу или передать на обработку. Формат описан в docs/EXPORT-FORMAT.md.'),
      h('div', {class: 'bar'}, button('Скачать JSON', () => { location.href = '/api/export.json'; }, 'primary'), button('Резервная копия базы (.db)', () => { location.href = '/api/backup'; }), button('Таблица CSV (весь архив)', () => { location.href = '/api/export.csv?include_archived=1'; }))),
    h('div', {class: 'panel'}, h('h2', null, 'Загрузка из файла экспорта'),
      h('p', {class: 'muted'}, 'Записи сопоставляются по идентификатору (uid), затем по названию чата, группы или паре «название и ИНН» компании. Существующее не перезаписывается и не дублируется. Сначала выполняется предпросмотр.'),
      h('div', {class: 'bar'}, file, button('Предпросмотр', run(true), 'secondary')), result));
}

// ------------------------------------------------------------------ вкладки и запуск
async function refreshAll() { await loadRefs(); renderOffersShell(); await loadOffers(); renderChats(); renderGroups(); if (state.tab === 'companies') renderCompanies(); }
function switchTab(name) {
  state.tab = name;
  document.querySelectorAll('#tabs button').forEach(b => b.classList.toggle('active', b.dataset.tab === name));
  document.querySelectorAll('.tab').forEach(t => { t.hidden = t.id !== 'tab-' + name; });
  if (name === 'offers') { renderOffersShell(); guarded(() => loadOffers())(); }
  if (name === 'companies') renderCompanies();
  if (name === 'chats') renderChats();
  if (name === 'groups') renderGroups();
  if (name === 'data') renderData();
}
document.querySelectorAll('#tabs button').forEach(b => b.addEventListener('click', () => switchTab(b.dataset.tab)));
guarded(async () => { await loadRefs(); switchTab('offers'); })();
