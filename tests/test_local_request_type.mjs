import assert from 'node:assert/strict';
import {createEditor} from '../local_analysis/static/editor.mjs';
import {dayQuery, exportFileName, showRequestsExport} from '../local_analysis/static/requests-export.mjs';

class Node {
  constructor(tag) { this.tagName = tag; this.children = []; this.events = {}; this.attributes = {}; this.className = ''; this.textContent = ''; this.isConnected = true; this.value = ''; this.hidden = false; }
  append(...items) { this.children.push(...items.filter(x => typeof x !== 'string')); }
  replaceChildren(...items) { this.children = items; }
  remove() {}
  click() { this.clicked = true; }
  setAttribute(key, value) { this.attributes[key] = value; }
  getAttribute(key) { return this.attributes[key] ?? null; }
  addEventListener(key, value) { this.events[key] = value; }
  querySelector() { return null; }
  querySelectorAll(selector) { const tags = selector.split(',').map(part => part.trim()); return all(this).filter(node => node !== this && tags.includes(node.tagName)); }
  fire(name) { return this.events[name]?.({target: this, preventDefault() {}}); }
}
globalThis.document = {createElement: tag => new Node(tag), addEventListener() {}, removeEventListener() {}, hidden: false, body: new Node('body')};
const all = node => [node, ...node.children.flatMap(all)];
const find = (root, test) => { const match = all(root).find(test); assert.ok(match, 'expected element'); return match; };

// The form: request type and request kind stand first, above every field group.
const task = {id: 't', chat_id: 'c', revision: 'r', message_versions: ['s'], file_versions: [], kind: null, state: 'needs_review', run_id: null};
const card = {kind: 'company', company: {name: 'ООО Тест', inn: '4826139275', kpp: null, ogrn: null}, bank: {bik: '041203602', account: '40702810705710000378', check: 'valid'},
  terms: {source_rate: '7', final_rate: null, subject: null, vat_condition: null, color: null, groups: []}, group_items: [], provenance: [], issues: []};
let position = {position_id: 'A', revision: 'r', status: 'needs_review', card, company_identity: {}, raw_claims: [], prior_card_review_required: false, client_text: null};
const patches = [];
const api = async (path, options = {}) => {
  if (path === '/product-groups') return {items: []};
  if (path === '/tasks/t') return {task, positions: [position], questions: [], links: [], ocr_documents: [], ocr_result_revision: null, source_changed: false, source_edits: [], link_candidates: []};
  if (path === '/tasks/t/history') return {items: [], next_cursor: null};
  if (path === '/chats/c/messages') return {items: [{id: 'm', source_version_id: 's', text: 'text', attachments: []}]};
  if (path === '/tasks/t/drafts/A' && options.method === 'PATCH') {
    patches.push(options.body);
    // Like the service: the saved type comes back with the next read of the task.
    if (options.body.changes.request_type) position = {...position, revision: 'r2', request_type: options.body.changes.request_type};
    return {draft: {position_id: 'A', revision: 'r2'}};
  }
  throw Error(path);
};
const open = async () => { const view = createEditor({api, onPrepare() {}, notify() {}}); await view.load(task); return view; };
const form = view => find(view.element, n => n.tagName === 'form' && n.className === 'card-form');
const select = (view, name) => find(form(view), n => n.tagName === 'select' && n.name === name);

let view = await open();
const types = find(form(view), n => n.className === 'form-types');
assert.equal(form(view).children.indexOf(types), 1, 'right under the form title');
assert.deepEqual(types.children.map(label => label.textContent), ['Тип запроса', 'Тип заявки']);
const request = select(view, 'request_type');
assert.equal(request.value, 'receive_payment', 'a request without a choice receives a payment');
assert.deepEqual(request.children.map(option => option.textContent), ['Получить оплату', 'Отправить оплату']);
// Saving without a change sends nothing about the type.
await form(view).fire('submit');
assert.equal(patches.length, 0);
view.stop();

// Choosing "send" is saved and shown first in the summary.
view = await open();
select(view, 'request_type').value = 'send_payment'; select(view, 'request_type').fire('change');
await form(view).fire('submit');
assert.equal(patches.length, 1);
assert.equal(patches[0].changes.request_type, 'send_payment');
const summary = find(view.element, n => n.className === 'card-summary');
const terms = all(summary).filter(n => n.tagName === 'dt').map(n => n.textContent);
assert.deepEqual(terms.slice(0, 2), ['Тип запроса', 'Тип заявки']);
assert.ok(all(summary).some(n => n.tagName === 'dd' && n.textContent === 'Отправить оплату'));
view.stop();

// A saved choice is shown back.
view = await open();
assert.equal(select(view, 'request_type').value, 'send_payment');
view.stop();

// The export: the local day as a UTC interval with the browser offset, and the text shown with its counts.
const query = new URL('http://x' + dayQuery('2026-11-25'));
assert.equal(query.pathname, '/requests-export');
const start = new Date(2026, 10, 25), end = new Date(2026, 10, 26);
assert.equal(query.searchParams.get('from'), start.toISOString());
assert.equal(query.searchParams.get('to'), end.toISOString());
assert.equal(query.searchParams.get('offset'), String(-start.getTimezoneOffset()));
assert.equal(exportFileName('2026-11-25'), 'заявки-2026-11-25.txt');
const box = new Node('section');
const asked = [];
const text = 'Заявки за 25.11.2026\n\n=== ПОСТУПЛЕНИЯ (получить оплату): 1 ===\n1. АЦБК\n';
const shown = await showRequestsExport(box, {api: async path => { asked.push(path); return {schema_version: 3, text, counts: {receive_payment: 1, send_payment: 0}}; }, day: '2026-11-25'});
assert.equal(shown.text, text);
assert.equal(asked.length, 1);
assert.equal(box.hidden, false);
assert.equal(find(box, n => n.tagName === 'textarea').value, text);
assert.ok(all(box).some(n => n.textContent === 'поступления: 1 · списания: 0'));
assert.deepEqual(all(box).filter(n => n.tagName === 'button').map(n => n.textContent), ['Копировать', 'Скачать .txt', 'Закрыть']);
await find(box, n => n.textContent === 'Закрыть').fire('click');
assert.equal(box.hidden, true);
// A failure is reported in place, not thrown.
const failed = await showRequestsExport(box, {api: async () => { throw new Error('нет связи'); }, day: '2026-11-25'});
assert.equal(failed, null);
assert.ok(all(box).some(n => /Не удалось выгрузить заявки: нет связи/.test(n.textContent)));
// A day with a clock change: the interval is the real local day (23 or 25 hours) and the offset is that of its start.
const zone = process.env.TZ;
process.env.TZ = 'Europe/Berlin';
const spring = new URL('http://x' + dayQuery('2025-03-30')).searchParams, autumn = new URL('http://x' + dayQuery('2025-10-26')).searchParams;
if (zone === undefined) delete process.env.TZ; else process.env.TZ = zone;
assert.deepEqual([spring.get('from'), spring.get('to'), spring.get('offset')], ['2025-03-29T23:00:00.000Z', '2025-03-30T22:00:00.000Z', '60']);
assert.deepEqual([autumn.get('from'), autumn.get('to'), autumn.get('offset')], ['2025-10-25T22:00:00.000Z', '2025-10-26T23:00:00.000Z', '120']);
console.log('request type at the top, saved and shown; export of a day built and shown passed');
