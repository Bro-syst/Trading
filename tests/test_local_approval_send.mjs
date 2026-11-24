import assert from 'node:assert/strict';
import {createApproval} from '../local_analysis/static/approval.mjs';

class Node {
  constructor(tag) { this.tagName = tag; this.children = []; this.events = {}; this.attributes = {}; this.textContent = ''; this.disabled = false; }
  append(...items) { this.children.push(...items); }
  replaceChildren(...items) { this.children = items; }
  setAttribute(k, v) { this.attributes[k] = v; }
  addEventListener(k, v) { this.events[k] = v; }
  querySelectorAll(tag) { return all(this).filter(n => n !== this && n.tagName === tag); }
  fire(k) { return this.events[k]?.({target: this}); }
}
globalThis.document = {createElement: tag => new Node(tag)};
const storage = new Map();
globalThis.localStorage = {setItem: (k, v) => storage.set(k, v), getItem: k => storage.get(k) ?? null, removeItem: k => storage.delete(k)};
const all = n => [n, ...n.children.flatMap(all)];
const find = (root, p) => { const n = all(root).find(p); assert.ok(n, 'expected element'); return n; };
const text = root => all(root).map(n => n.textContent).join(' | ');
const hash = Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256', new TextEncoder().encode('{}'))), b => b.toString(16).padStart(2, '0')).join('');

let revision = 'r1';
const snapshot = rev => ({id: 'snap-' + rev, hash: 'hash', task_revision: rev, target: {label: 'test', target_chat_id: 1},
  positions: [{position_id: 'A', card: {kind: 'company', company: {name: 'ООО Тест', inn: '4826139275'}, bank: {bik: '041203602', account: '40702810705710000378'}, terms: {source_rate: null, final_rate: null}},
    client_text: null, sources: [{local_source_version_id: 'source'}], files: [], enrichment: {company_resolution: {action: rev === 'r1' ? 'unresolved' : 'create'}, dadata_assessment: null}}]});
const company = {code: 'company_resolution_required', description: 'Компания требует явного решения', blocking: true, source_refs: []};
let blockingFor = rev => rev === 'r1' ? [company] : [];
const calls = [];
const api = async (path, options = {}) => {
  calls.push(path);
  if (path.endsWith('/prepare')) { assert.equal(options.body.expected_revision, revision); return {schema_version: 3, snapshot: snapshot(revision), blocking: blockingFor(revision), warnings: []}; }
  if (path.endsWith('/raw-preview')) return {schema_version: 3, snapshot_id: 'snap-' + revision, snapshot_hash: 'hash', source_version_id: 'source', raw_update_json: '{}', raw_update_sha256: hash};
  throw Error(path);
};
const approval = createApproval({api, notify() {}});

// What the service still misses is fixed by the editor, then the snapshot is prepared again on the new revision.
const resolved = [];
const options = {currentTask: () => ({id: 't', revision}), sectionFor: code => code === 'missing_inn' ? 'form' : null, goto: section => resolved.push('goto:' + section),
  resolve: async blocking => { resolved.push(blocking.map(i => i.code).join(',')); if (blocking.length) { revision = 'r2'; return true; } return false; }};
await approval.open({id: 't', revision}, ['A'], [], options);
assert.deepEqual(calls.filter(p => p.endsWith('/prepare')).length, 2);
assert.deepEqual(resolved, ['company_resolution_required', '']);
assert.match(text(approval.element), /Отправка на сервер/);
assert.match(text(approval.element), /будет создана новая/);
assert.match(text(approval.element), /не указана \(торг\)/);
const send = find(approval.element, n => n.textContent === 'Подтвердить и отправить');
assert.equal(send.disabled, false);
assert.equal(all(approval.element).filter(n => n.tagName === 'input').length, 0, 'no consent checkbox');
// The full composition stays available but folded.
const more = find(approval.element, n => n.tagName === 'details' && n.children[0]?.textContent.startsWith('Что именно уйдёт на сервер'));
assert.equal(more.open, false);
assert.ok(all(more).some(n => n.tagName === 'summary' && n.textContent.startsWith('Полное исходное сообщение')));

// A question: nothing is sent; an answer runs and prepares again.
revision = 'r1'; calls.length = 0; resolved.length = 0;
let answered = 0;
const ask = {...options, resolve: async () => revision === 'r1' ? {question: {text: 'Выберите компанию', options: [{label: 'Создать новую компанию', run: async () => { answered += 1; revision = 'r2'; }}]}} : false};
await approval.open({id: 't', revision}, ['A'], [], ask);
assert.match(text(approval.element), /Выберите компанию/);
assert.ok(!all(approval.element).some(n => n.textContent === 'Что нужно исправить'), 'the question replaces the blocking item it answers');
assert.equal(find(approval.element, n => n.textContent === 'Подтвердить и отправить').disabled, true);
await find(approval.element, n => n.tagName === 'button' && n.textContent === 'Создать новую компанию').fire('click');
assert.equal(answered, 1);
assert.equal(find(approval.element, n => n.textContent === 'Подтвердить и отправить').disabled, false);

// Anything left is listed with a way to the place where it is fixed.
revision = 'r3'; blockingFor = () => [{code: 'missing_inn', description: 'Не указан ИНН компании', blocking: true, source_refs: []}];
await approval.open({id: 't', revision}, ['A'], [], {...options, resolve: async () => false});
const item = find(approval.element, n => n.tagName === 'li' && n.textContent === 'Не указан ИНН компании');
await find(item, n => n.textContent === 'Перейти').fire('click');
assert.deepEqual(resolved.at(-1), 'goto:form');
assert.equal(approval.element.hidden, true);
console.log('approval send: auto-fix loop, question, folded details and jump to the cause passed');
