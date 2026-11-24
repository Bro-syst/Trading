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
const sendButton = view => find(view.element, n => n.tagName === 'button' && n.textContent === 'Отправить на сервер');

// One request from two messages; the second one gave most values and carries the company file.
const task = {id: 't', chat_id: 'c', revision: 'r1', message_versions: ['s1', 's2'], file_versions: ['f1'], kind: null, state: 'needs_review', run_id: null};
const evidence = (field, source) => ({assertion_id: field, field, value: 'x', item_id: null, source: {type: 'message', local_source_version_id: source}});
const card = () => ({kind: 'company', company: {name: 'ООО Тест', inn: '4826139275', kpp: null, ogrn: null}, bank: {bik: '041203602', account: '40702810705710000378', check: 'valid'},
  terms: {source_rate: null, final_rate: null, groups: []}, invoice: null, group_items: [], issues: [],
  provenance: [evidence('company.name', 's2'), evidence('company.inn', 's2'), evidence('bank.bik', 's1')]});
const position = () => ({position_id: 'A', revision: 'p1', status: 'needs_review', card: card(), company_identity: {name: 'ООО Тест', inn: '4826139275', kpp: null, ogrn: null},
  raw_claims: [], prior_card_review_required: false, client_text: null, dadata_assessment: null});
let positions = [position()];
let links = [];
let uses = [];
let companies = [];
let searchFails = false;
const calls = [];
const api = async (path, options = {}) => {
  calls.push({path, method: options.method || 'GET', body: options.body});
  if (path === '/product-groups') return {items: []};
  if (path === '/tasks/t') return {task, positions, questions: [], links, ocr_documents: [], ocr_result_revision: null, source_changed: false, source_edits: [], link_candidates: []};
  if (path === '/tasks/t/history') return {items: [], next_cursor: null};
  if (path === '/chats/c/messages') return {items: [{id: 'm1', source_version_id: 's1', text: 'первое', attachments: []},
    {id: 'm2', source_version_id: 's2', text: 'второе', attachments: [{id: 'file', version_id: 'f1', name: 'карточка.pdf', received: 'saved', uses}]}]};
  if (path === '/tasks/t/messages') return {items: [], next_cursor: null};
  if (path === '/tasks/t/links/preview') return {preview_id: 'p', preview_hash: 'h'};
  if (path === '/tasks/t/links/apply') {
    const preview = calls.filter(c => c.path === '/tasks/t/links/preview').at(-1).body;
    links = preview.changes.map((change, index) => ({link_id: 'l' + index, revision: 'lr', position_id: change.position_id, source_version_id: change.source_version_id,
      attachment_version_id: change.attachment_version_id, decision: change.action, role: change.role, basis: 'user'}));
    return {};
  }
  if (path === '/tasks/t/files/f1/attachment') { uses.push({position_id: 'A', attachment: 'selected', human_review: 'unreviewed'}); return {}; }
  if (path === '/tasks/t/drafts/A' && options.method === 'PATCH') return {draft: {position_id: 'A', revision: 'p2'}};
  if (path === '/tasks/t/drafts/A/existing-companies') { if (searchFails) throw Object.assign(new Error('down'), {status: 503}); return {items: companies, next_cursor: null}; }
  if (path === '/tasks/t/drafts/A/company-check') return {};
  throw Error(path);
};
const prepared = [];
const notices = [];
const view = createEditor({api, onPrepare: (...args) => prepared.push(args), notify: value => notices.push(String(value?.message ?? value))});
await view.load(task);

// The footer says nothing is missing, and the single action is the send.
assert.equal(find(view.element, n => n.className === 'footer-note').hidden, true);
assert.ok(!all(view.element).some(n => n.tagName === 'button' && ['Подготовить к записи', 'Файл проверен'].includes(n.textContent)));
await sendButton(view).fire('click');
await new Promise(resolve => setTimeout(resolve, 0));

// Links: every message and the file of the only request, the message with most values is the primary one.
const changes = calls.find(c => c.path === '/tasks/t/links/preview').body.changes;
assert.deepEqual(changes.map(c => [c.source_version_id, c.attachment_version_id, c.role]), [['s1', null, 'supporting'], ['s2', null, 'primary'], ['s2', 'f1', 'company']]);
assert.ok(changes.every(c => c.action === 'confirm' && c.basis === 'user' && c.reason === 'Подтверждено оператором при отправке'));
// The linked file is attached without a separate "file reviewed" step.
assert.deepEqual(calls.find(c => c.path === '/tasks/t/files/f1/attachment').body, {position_id: 'A', expected_revision: 'r1', action: 'select'});
assert.ok(!calls.some(c => c.path.endsWith('/review')));
assert.equal(prepared.length, 1);
const [, ids, , options] = prepared[0];
assert.deepEqual(ids, ['A']);
assert.equal(options.currentTask().id, 't');

// A second send changes nothing that is already decided.
calls.length = 0;
await sendButton(view).fire('click');
await new Promise(resolve => setTimeout(resolve, 0));
assert.ok(!calls.some(c => c.path.includes('/links/') || c.path.endsWith('/attachment')));

// Company: none in the application → a new one; exactly one with the same details → that one.
const resolve = prepared.at(-1)[3].resolve;
const blocked = [{code: 'company_resolution_required', description: 'Компания требует явного решения', blocking: true, source_refs: []}];
calls.length = 0; companies = [];
assert.equal(await resolve(blocked, []), true);
assert.deepEqual(calls.find(c => c.method === 'PATCH').body.changes.company, {existing_id: null, expected_version: null});
calls.length = 0; companies = [{company_id: 7, company_revision: 'c7', name: 'ООО Тест', inn: '4826139275', inn_status: 'unverified', kpp: '482601001', ogrn: null}];
assert.equal(await resolve(blocked, []), true);
assert.deepEqual(calls.find(c => c.method === 'PATCH').body.changes.company, {existing_id: 7, expected_version: 'c7', kpp: '482601001'});
// Several matches, or a different name: the operator chooses, nothing is written before that.
calls.length = 0; companies = [companies[0], {...companies[0], company_id: 8, company_revision: 'c8', kpp: '482601002'}];
let outcome = await resolve(blocked, []);
assert.ok(!calls.some(c => c.method === 'PATCH'));
assert.deepEqual(outcome.question.options.map(o => o.label.split(':')[0]), ['Использовать', 'Использовать', 'Создать новую компанию']);
await outcome.question.options[1].run();
assert.deepEqual(calls.find(c => c.method === 'PATCH').body.changes.company, {existing_id: 8, expected_version: 'c8', kpp: '482601002'});
calls.length = 0; companies = [{...companies[0], name: 'ООО «Тест»'}];
outcome = await resolve(blocked, []);
assert.ok(outcome.question && !calls.some(c => c.method === 'PATCH'));
// The search is unavailable: no silent creation, the operator may retry or create knowingly.
calls.length = 0; searchFails = true;
outcome = await resolve(blocked, []);
assert.deepEqual(outcome.question.options.map(o => o.label), ['Повторить', 'Создать новую компанию']);
assert.ok(!calls.some(c => c.method === 'PATCH'));
searchFails = false;

// A stale DaData check is run again once, right before the final confirmation.
const stale = [{code: 'dadata_stale', description: 'устарела', blocking: false, source_refs: []}];
calls.length = 0;
assert.equal(await resolve([], stale), true);
assert.deepEqual(calls.find(c => c.path.endsWith('/company-check')).body, {expected_revision: 'p1'});
assert.equal(await resolve([], stale), false);
assert.equal(calls.filter(c => c.path.endsWith('/company-check')).length, 1);
// Anything else is shown in the confirmation with a way to the place where it is fixed.
assert.equal(await resolve([{code: 'missing_inn', description: 'Не указан ИНН', blocking: true, source_refs: []}], []), false);
assert.equal(options.sectionFor('missing_inn'), 'form');
assert.equal(options.sectionFor('source_link_required'), 'links');
assert.equal(options.sectionFor('prior_card_review_required'), 'prior');
view.stop();

// A task with two requests and no hint: nothing is guessed, the confirmation asks for the links.
positions = [{...position(), card: {...card(), provenance: []}}, {...position(), position_id: 'B'}];
links = []; uses.length = 0; calls.length = 0; prepared.length = 0;
const two = createEditor({api, onPrepare: (...args) => prepared.push(args), notify: value => notices.push(String(value?.message ?? value))});
await two.load(task);
await sendButton(two).fire('click');
await new Promise(resolve => setTimeout(resolve, 0));
assert.ok(!calls.some(c => c.path.includes('/links/')));
assert.equal(prepared.length, 1);
two.stop();
console.log('editor send: automatic links, files, company and DaData with questions only when ambiguous passed');
