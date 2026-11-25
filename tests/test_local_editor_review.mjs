import assert from 'node:assert/strict';
import {createEditor} from '../local_analysis/static/editor.mjs';

class Node {
  constructor(tag) { this.tagName = tag; this.children = []; this.events = {}; this.attributes = {}; this.className = ''; this.textContent = ''; this.isConnected = true; this.value = ""; this.disabled = false; }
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
const has = (root, test) => all(root).some(test);
const field = (root, name) => find(root, n => ['input', 'select', 'textarea'].includes(n.tagName) && n.name === name);
const sleep = () => new Promise(resolve => setTimeout(resolve, 30));

const TEXT = 'ООО «Терминал Ильинка»\nИНН 4826139275\nБИК 041203602\nР/с 40702810705710000378\nПредоплата по счету N421 от 16.11.2026\nСумма 5 540 070₽\nЦена 7,5%';
const claim = (name, value, excerpt, extra = {}) => ({name, value, source_type: 'message', reference_id: 's', excerpt, page: null, uncertain: false, dialogue_ids: [], ...extra});
const claims = [
  claim('company.name', 'ООО «Терминал Ильинка»', 'ООО «Терминал Ильинка»'),
  claim('company.inn', '4826139275', 'ИНН 4826139275'),
  claim('bank.bik', '041203602', 'БИК 041203602'),
  claim('bank.account', '40702810705710000378', 'Р/с 40702810705710000378'),
  claim('invoice.number', '421', 'счету N421'),
  claim('invoice.date', '16.11.2026', 'от 16.11.2026'),
  claim('invoice.amount', '5 540 070₽', 'Сумма 5 540 070₽'),
  claim('terms.source_rate', '7,5%', 'Цена 7,5%', {uncertain: true}),
  claim('company.kpp', '302501001', 'КПП 302501001'),
  claim('company.kpp', '302501002', 'КПП 302501002'),
];
const empty = () => ({kind: 'invoice', company: {name: null, inn: null, kpp: null, ogrn: null}, bank: {bik: null, account: null, check: 'unchecked'},
  terms: {groups: []}, invoice: {number: null, amount: null, date: null, due_date: null, currency: null, subject: null, vat: null, description: null, link_reason: null},
  group_items: [], provenance: [], issues: []});
const task = {id: 't', chat_id: 'c', revision: 'r', message_versions: ['s'], file_versions: [], kind: null, state: 'needs_review', run_id: null};
const positions = [{position_id: 'A', revision: 'r', status: 'needs_review', card: empty(), company_identity: {}, raw_claims: claims, prior_card_review_required: false, client_text: null}];
const calls = [], patches = [];
const api = async (path, options = {}) => {
  calls.push(path);
  if (path === '/product-groups') return {items: []};
  if (path === '/tasks/t') return {task, positions, questions: [], links: [], ocr_documents: [], ocr_result_revision: null, source_changed: false, source_edits: [], link_candidates: []};
  if (path === '/tasks/t/history') return {items: [], next_cursor: null};
  if (path === '/chats/c/messages') return {items: [{id: 'm', source_version_id: 's', text: TEXT, author: 'Leo', attachments: []}]};
  if (path === '/tasks/t/messages') return {items: [], next_cursor: null};
  if (path === '/tasks/t/drafts/A' && options.method === 'PATCH') { patches.push(options.body); return {draft: {position_id: 'A', revision: 'r2'}}; }
  if (path === '/tasks/t/links/preview') return {preview_id: 'p', preview_hash: 'h'};
  if (path === '/tasks/t/links/apply') return {};
  throw Error(path);
};
const prepared = [], notices = [];
const view = createEditor({api, onPrepare: (...args) => { prepared.push(args); }, notify: value => notices.push(String(value?.message ?? value))});
await view.load(task);
const form = () => find(view.element, n => n.tagName === 'form' && n.className === 'card-form');

// Recognised drafts take the whole window; the source is shown once, with the recognised fragments marked.
assert.equal(view.element.className, 'editor editor-full');
const source = find(view.element, n => n.className === 'review-source');
assert.equal(all(source).filter(n => n.className === 'material').length, 1);
const marked = all(source).filter(n => n.tagName === 'mark').map(n => n.textContent);
assert.ok(marked.includes('ИНН 4826139275') && marked.includes('Сумма 5 540 070₽'), 'fragments are marked');
assert.equal(all(view.element).filter(n => n.tagName === 'pre' && n.textContent.includes('Терминал')).length, 0, 'no repeated copies of the text');

// The form is already filled, in the formats the service accepts.
assert.equal(field(form(), 'company.name').value, 'ООО «Терминал Ильинка»');
assert.equal(field(form(), 'company.inn').value, '4826139275');
assert.equal(field(form(), 'bank.account').value, '40702810705710000378');
assert.equal(field(form(), 'invoice.amount').value, '5540070');
assert.equal(field(form(), 'invoice.date').value, '2026-11-16');
assert.equal(field(form(), 'terms.source_rate').value, '7.5');
// Two different KPP values are not guessed; the operator chooses.
assert.equal(field(form(), 'company.kpp').value, '');
const summary = find(form(), n => n.className === 'prefill-summary');
assert.equal(summary.attributes['data-tone'], 'attention');
assert.match(summary.textContent, /Из текста заполнено полей: 8\./);
assert.match(summary.textContent, /Проверьте: Входящая ставка, %, КПП\./);
assert.ok(has(form(), n => n.className === 'prefill-note uncertain' && n.textContent.startsWith('из текста · модель не уверена')));
const choices = all(form()).filter(n => n.tagName === 'button' && n.className === 'choice').map(n => n.textContent);
assert.deepEqual(choices, ['302501001', '302501002']);

// A choice fills the field; typing over a prefilled value removes its note.
await find(form(), n => n.className === 'choice' && n.textContent === '302501002').fire('click');
assert.equal(field(form(), 'company.kpp').value, '302501002');
const note = find(form(), n => n.className === 'prefill-note ok' && n.textContent.includes('БИК'));
field(form(), 'bank.bik').value = '041203603'; field(form(), 'bank.bik').fire('input');
assert.equal(note.hidden, true);

// "Prepare" saves what is on screen first; only exact, unchanged candidates keep their source link.
const prepare = find(view.element, n => n.tagName === 'button' && n.textContent === 'Отправить на сервер');
await prepare.fire('click');
await sleep();
assert.equal(patches.length, 1);
const changes = patches[0].changes;
assert.equal(changes.invoice.amount, '5540070');
assert.equal(changes.invoice.date, '2026-11-16');
assert.equal(changes.bank.bik, '041203603');
const linked = changes.provenance.map(item => item.name).sort();
assert.deepEqual(linked, ['bank.account', 'company.inn', 'company.name', 'invoice.number']);
assert.equal(prepared.length, 1);
assert.deepEqual(prepared[0][1], ['A']);
assert.equal(view.element.className, 'editor editor-full', 'the window stays; the confirmation opens over it');

// The window can be folded and opened by hand.
await find(view.element, n => n.className.includes('screen-toggle')).fire('click');
assert.equal(view.element.className, 'editor');
await find(view.element, n => n.className.includes('screen-toggle')).fire('click');
assert.equal(view.element.className, 'editor editor-full');
view.stop();

// Without the INN nothing is saved or prepared (the incoming rate is optional: the price is often negotiated); the screen says what is missing.
positions[0].raw_claims = [claim('company.name', 'ООО «Терминал Ильинка»', 'ООО «Терминал Ильинка»'), claim('bank.bik', '041203602', 'БИК 041203602'),
  claim('bank.account', '40702810705710000378', 'Р/с 40702810705710000378'), claim('terms.vat_condition', 'Без НДС', 'Без НДС'), claim('terms.company_vat', 'в т.ч. НДС 20%', 'НДС 20%')];
positions[0].card = empty();
patches.length = 0; prepared.length = 0; notices.length = 0;
const lacking = createEditor({api, onPrepare: (...args) => { prepared.push(args); }, notify: value => notices.push(String(value?.message ?? value))});
await lacking.load(task);
const lackingForm = find(lacking.element, n => n.tagName === 'form' && n.className === 'card-form');
assert.equal(field(lackingForm, 'terms.vat_condition').value, 'Без НДС');
assert.equal(field(lackingForm, 'terms.company_vat').value, 'НДС 20%');
assert.match(find(lackingForm, n => n.className === 'prefill-summary').textContent, /Обязательно заполнить: ИНН\. Не найдено в тексте: Номер счёта, Сумма счёта\./);
assert.doesNotMatch(find(lackingForm, n => n.className === 'prefill-summary').textContent, /Исходящая ставка не указана/);
assert.equal(find(lacking.element, n => n.className === 'footer-note').textContent, 'Для отправки нужны: ИНН');
await find(lacking.element, n => n.tagName === 'button' && n.textContent === 'Отправить на сервер').fire('click');
await sleep();
assert.deepEqual(notices.at(-1), 'Заполните обязательные поля: ИНН.');
assert.equal(patches.length, 0);
assert.equal(prepared.length, 0);
lacking.stop();
console.log('editor review: full window, prefilled form, conflicts, source marks and save-then-prepare passed');
