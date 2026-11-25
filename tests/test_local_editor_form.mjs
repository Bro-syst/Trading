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
  if (path === '/product-groups') return {items: []};
  if (path === '/tasks/t') return {task, positions, questions: [], links: [], ocr_documents: [], ocr_result_revision: null, source_changed: false, source_edits: [], link_candidates: []};
  if (path === '/tasks/t/history') return {items: [], next_cursor: null};
  if (path === '/chats/c/messages') return {items: [{id: 'm', source_version_id: 's', text: 'text', attachments: []}]};
  if (path === '/tasks/t/messages') return {items: [], next_cursor: null};
  if (path === '/tasks/t/drafts/A' && options.method === 'PATCH') { patches.push(options.body); return {draft: {position_id: 'A', revision: 'r2'}}; }
  throw Error(path);
};
let view = createEditor({api, onPrepare() {}, notify: () => {}});
await view.load(task);
const form = () => find(view.element, n => n.tagName === 'form' && n.className === 'card-form');

// Every server field is still editable exactly once; the invoice link reason is no longer asked.
const names = all(form()).filter(n => ['input', 'select', 'textarea'].includes(n.tagName) && n.name).map(n => n.name);
assert.equal(names.length, new Set(names).size, 'no field twice');
assert.equal(names.length, 34);
assert.ok(names.includes('request_type'), 'the request type is editable');
assert.ok(!names.includes('invoice.link_reason'));
for (const key of ['company.name', 'company.inn', 'bank.bik', 'bank.account', 'terms.final_rate', 'terms.subject', 'terms.delivery_original', 'terms.vat_condition', 'terms.company_vat', 'terms.color', 'invoice.number', 'invoice.amount', 'client_text']) assert.ok(names.includes(key), key);

// The main sections, product groups right after the price and terms; everything rare is folded.
const legends = all(form()).filter(n => n.tagName === 'legend').map(n => n.textContent);
assert.deepEqual(legends.slice(0, 6), ['Компания', 'Реквизиты для оплаты', 'Цена и условия для клиента', 'Товарные группы', 'Счёт', 'Текст для клиента']);
const extra = find(form(), n => n.tagName === 'details' && n.className === 'form-extra');
assert.equal(extra.open, false, 'empty rare fields stay folded');
const mainKeys = ['company.name', 'company.inn', 'company.kpp', 'company.ogrn', 'bank.bik', 'bank.account', 'terms.source_rate', 'terms.source_rate_original', 'terms.markup_pp', 'terms.final_rate', 'terms.subject', 'terms.delivery_original', 'terms.vat_condition', 'terms.company_vat', 'terms.color', 'invoice.number', 'invoice.amount', 'client_text'];
assert.deepEqual(names.filter(name => all(extra).some(n => n.name === name)).sort().length, 15);
assert.equal(mainKeys.filter(key => all(extra).some(n => n.name === key)).length, 0, 'the main fields are not folded');

// The VAT fields offer the portal's own list, with an empty "do not change" choice first.
for (const key of ['terms.vat_condition', 'terms.company_vat']) {
  const vat = field(form(), key);
  assert.equal(vat.tagName, 'select', key);
  assert.deepEqual(vat.children.map(n => n.value), ['', 'НДС 22%', 'НДС 20%', 'НДС 10%', 'НДС 7%', 'НДС 5%', 'НДС 0%', 'Безотчёт', 'Без НДС', 'не указан']);
  assert.equal(vat.children[0].textContent, 'Не менять / не указан');
}
// Required fields are marked; the incoming rate sits with the other rates, in front of the folded part.
const requiredLabels = all(form()).filter(n => n.tagName === 'label' && n.className === 'field required').map(n => n.children[0].textContent);
assert.deepEqual(requiredLabels, ['Название компании *', 'ИНН *', 'БИК *', 'Расчётный счёт *']);

// Fixed vocabularies are lists.
const colour = field(form(), 'terms.color');
assert.equal(colour.tagName, 'select');
assert.deepEqual(colour.children.map(n => n.value), ['', 'green', 'yellow']);
assert.equal(field(form(), 'terms.delivery_day_type').tagName, 'select');
// The delivery term is the card's list, and an old free-text value stays visible instead of being lost.
const delivery = field(form(), 'terms.delivery_original');
assert.equal(delivery.tagName, 'select');
assert.deepEqual(all(delivery).filter(n => n.tagName === 'option').map(n => n.value), ['', 'День в день', 'Следующий день', 'Через день', '3 - 4 дня']);

// A value in a rare field opens the fold; the invoice block follows the type.
positions = [position(card({terms: {...card().terms, delivery_days_min: '2', color: 'Зелёный'}}))];
view.stop(); view = createEditor({api, onPrepare() {}, notify: () => {}}); await view.load(task);
assert.equal(find(form(), n => n.tagName === 'details' && n.className === 'form-extra').open, true);
assert.deepEqual(field(form(), 'terms.color').children.map(n => n.value), ['', 'green', 'yellow', 'Зелёный'], 'an unknown stored value is kept');
const invoiceBox = find(form(), n => n.tagName === 'fieldset' && all(n).some(x => x.textContent === 'Счёт'));
assert.equal(invoiceBox.hidden, false);
const kind = find(form(), n => n.tagName === 'select' && n.children.some(o => o.value === 'invoice'));
kind.value = 'company'; kind.fire('change');
assert.equal(invoiceBox.hidden, true);
kind.value = 'invoice'; kind.fire('change');
assert.equal(invoiceBox.hidden, false);

// Saving an invoice change sends a fixed audit reason without asking for one.
field(form(), 'invoice.number').value = '422'; field(form(), 'invoice.number').fire('input');
await form().fire('submit');
assert.equal(patches.length, 1);
assert.equal(patches[0].changes.invoice.number, '422');
assert.equal(patches[0].changes.invoice.link_reason, 'Счёт указан оператором при ручном вводе');
view.stop();
console.log('editor form: grouped fields, folded rare ones, choices and invoice block passed');
