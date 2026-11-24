import assert from 'node:assert/strict';
import {createEditor} from '../local_analysis/static/editor.mjs';

class Node {
  constructor(tag) { this.tagName = tag; this.children = []; this.events = {}; this.attributes = {}; this.className = ''; this.textContent = ''; this.isConnected = true; this.value = ''; }
  append(...items) { this.children.push(...items.filter(x => typeof x !== 'string')); }
  replaceChildren(...items) { this.children = items; }
  setAttribute(key, value) { this.attributes[key] = value; }
  getAttribute(key) { return this.attributes[key] ?? null; }
  addEventListener(key, value) { this.events[key] = value; }
  querySelector() { return null; }
  querySelectorAll(selector) { const tags = selector.split(',').map(part => part.trim()); return all(this).filter(node => node !== this && tags.includes(node.tagName)); }
  fire(name) { return this.events[name]?.({target: this, preventDefault() {}}); }
}
globalThis.document = {createElement: tag => new Node(tag), addEventListener() {}, removeEventListener() {}, hidden: false};
const all = node => [node, ...node.children.flatMap(all)];
const find = (root, test) => { const match = all(root).find(test); assert.ok(match, 'expected element'); return match; };
const field = (root, name) => find(root, n => ['input', 'select', 'textarea'].includes(n.tagName) && n.name === name);

const task = {id: 't', chat_id: 'c', revision: 'r', message_versions: ['s'], file_versions: [], kind: null, state: 'needs_review', run_id: null};
const card = (extra = {}) => ({kind: 'invoice', company: {name: 'ООО Тест', inn: '4826139275', kpp: '302501001', ogrn: null}, bank: {bik: '041203602', account: '40702810705710000378', check: 'valid'},
  terms: {source_rate: '7.5', final_rate: '7.5', subject: 'перевалка груза', vat_condition: 'Без НДС', color: 'green', delivery_days_min: null, delivery_day_type: null, groups: []},
  invoice: {number: '421', amount: '5540070', date: null, due_date: null, currency: null, subject: null, vat: null, description: null, link_reason: null},
  group_items: [], provenance: [], issues: [], ...extra});
const position = card0 => ({position_id: 'A', revision: 'r', status: 'needs_review', card: card0, company_identity: {}, raw_claims: [], prior_card_review_required: false, client_text: null});
let positions = [position(card())];
const patches = [];
const api = async (path, options = {}) => {
  if (path === '/product-groups') return {items: ['Металлы и металлолом', 'Запчасти и шины']};
  if (path === '/tasks/t') return {task, positions, questions: [], links: [], ocr_documents: [], ocr_result_revision: null, source_changed: false, source_edits: [], link_candidates: []};
  if (path === '/tasks/t/history') return {items: [], next_cursor: null};
  if (path === '/chats/c/messages') return {items: [{id: 'm', source_version_id: 's', text: 'text', attachments: []}]};
  if (path === '/tasks/t/messages') return {items: [], next_cursor: null};
  if (path === '/tasks/t/drafts/A' && options.method === 'PATCH') { patches.push(options.body); return {draft: {position_id: 'A', revision: 'r2'}}; }
  if (path === '/tasks/t/links/preview') return {preview_id: 'p', preview_hash: 'h'};
  if (path === '/tasks/t/links/apply') return {};
  throw Error(path);
};

const notices = [];
const prepared = [];
const open = () => createEditor({api, onPrepare: (...args) => prepared.push(args), notify: value => notices.push(String(value?.message ?? value))});
const form = view => find(view.element, n => n.tagName === 'form' && n.className === 'card-form');
const summary = view => all(view.element).find(n => n.className === 'card-summary');
const text = node => all(node).map(n => n.textContent).join(' | ');

// A request without a rate is normal: nothing is marked as required for it and the header says so.
const noRate = () => card({kind: 'company', terms: {source_rate: null, final_rate: null, subject: null, vat_condition: null, color: null, delivery_days_min: null, delivery_day_type: null, groups: []}, invoice: undefined});
positions = [position(noRate())];
let view = open();
await view.load(task);
assert.ok(!all(form(view)).some(n => n.tagName === 'label' && n.className === 'field required' && /Входящая ставка/.test(n.children[0].textContent)));
assert.match(text(find(view.element, n => n.className === 'editor-header') ), /входящая ставка: не указана/);
assert.doesNotMatch(find(view.element, n => n.className === 'footer-note' || n.className === 'editor-footer').textContent, /Входящая ставка/);
// "Prepare" is not refused for the missing rate.
await find(view.element, n => n.tagName === 'button' && n.textContent === 'Отправить на сервер').fire('click');
await new Promise(resolve => setTimeout(resolve, 0));
assert.equal(prepared.length, 1, 'a position without a rate goes to the final review');
assert.ok(!notices.some(message => /обязательные/.test(message)));

// Product groups are chips in one wrapping container; choosing one marks the form as changed.
const chips = find(form(view), n => n.className === 'group-chips');
assert.deepEqual(chips.children.map(n => n.className), ['group-chip', 'group-chip']);
assert.equal(all(form(view)).filter(n => n.className === 'group-choice').length, 0, 'no vertical checkbox list any more');
view.stop();

// The header shows the rates saved in the open position.
positions = [position(card())];
view = open(); await view.load(task);
assert.match(text(find(view.element, n => n.className === 'editor-header')), /входящая ставка: 7\.5 · исходящая ставка: 7\.5/);

// Saving folds the form into a summary with a button to edit it again.
patches.length = 0; notices.length = 0;
field(form(view), 'terms.subject').value = 'металл'; field(form(view), 'terms.subject').fire('input');
await form(view).fire('submit');
assert.equal(patches.length, 1);
assert.ok(summary(view), 'the saved form is folded into a summary');
assert.ok(!all(view.element).some(n => n.tagName === 'form' && n.className === 'card-form'), 'the form is closed');
assert.match(text(summary(view)), /Сохранено/);
assert.match(text(summary(view)), /ООО Тест/);
assert.match(text(summary(view)), /7\.5 %/);
assert.ok(notices.includes('Изменения сохранены'));
// "Edit" opens the full form again with the same values.
await find(summary(view), n => n.tagName === 'button' && n.textContent === 'Изменить').fire('click');
assert.ok(!summary(view));
assert.equal(field(form(view), 'company.inn').value, '4826139275');
view.stop();

// A save with nothing changed folds the form as well.
patches.length = 0; notices.length = 0;
positions = [position(card())];
view = open(); await view.load(task);
await form(view).fire('submit');
assert.equal(patches.length, 0);
assert.ok(summary(view));
assert.deepEqual(notices, ['Изменений нет']);
view.stop();

// While a required field is empty the saved form stays open, and the missing field is named.
positions = [position(card({company: {name: 'ООО Тест', inn: null, kpp: null, ogrn: null}}))];
patches.length = 0;
view = open(); await view.load(task);
field(form(view), 'terms.subject').value = 'металл'; field(form(view), 'terms.subject').fire('input');
await form(view).fire('submit');
assert.equal(patches.length, 1);
assert.ok(!summary(view), 'an incomplete form is not folded');
assert.ok(form(view));
view.stop();
// The notes about what is still missing follow the typing.
positions = [position(card({company: {name: 'ООО Тест', inn: null, kpp: null, ogrn: null}}))];
view = open(); await view.load(task);
const footerNote = () => find(view.element, n => n.className === 'footer-note');
const summaryLine = () => find(form(view), n => n.className === 'prefill-summary');
assert.match(footerNote().textContent, /ИНН/);
assert.match(summaryLine().textContent, /Обязательно заполнить: ИНН/);
field(form(view), 'company.inn').value = '4826139275'; field(form(view), 'company.inn').fire('input');
assert.equal(footerNote().hidden, true, 'nothing is missing any more');
assert.ok(summaryLine().hidden || !/ИНН/.test(summaryLine().textContent));
view.stop();
console.log('editor summary: optional rate, group chips, header rates and fold-after-save passed');
