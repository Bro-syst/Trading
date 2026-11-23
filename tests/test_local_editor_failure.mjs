import assert from 'node:assert/strict';
import {createEditor} from '../local_analysis/static/editor.mjs';

class Node {
  constructor(tag) { this.tagName = tag; this.children = []; this.events = {}; this.attributes = {}; this.className = ''; this.textContent = ''; this.isConnected = true; }
  append(...items) { this.children.push(...items.filter(x => typeof x !== 'string')); }
  replaceChildren(...items) { this.children = items; }
  setAttribute(key, value) { this.attributes[key] = value; }
  getAttribute(key) { return this.attributes[key] ?? null; }
  addEventListener(key, value) { this.events[key] = value; }
  querySelector(selector) { return selector.startsWith('.') ? all(this).find(node => node !== this && node.className === selector.slice(1)) ?? null : null; }
  querySelectorAll(selector) {
    const tags = selector.split(',').map(part => part.trim());
    return all(this).filter(node => node !== this && tags.includes(node.tagName));
  }
  fire(name) { return this.events[name]?.({target: this, preventDefault() {}}); }
}
globalThis.document = {createElement: tag => new Node(tag), addEventListener() {}, removeEventListener() {}, hidden: false};
const all = node => [node, ...node.children.flatMap(all)];
const find = (root, test) => { const match = all(root).find(test); assert.ok(match, 'expected element'); return match; };
const has = (root, test) => all(root).some(test);
const realSetTimeout = globalThis.setTimeout;
const settle = () => new Promise(resolve => realSetTimeout(resolve, 60));


const base = {id: 't', chat_id: 'c', revision: 'r', message_versions: ['s'], file_versions: [], kind: null, state: 'needs_review', run_id: 'r1'};
const detail = {task: base, positions: [], questions: [], links: [], ocr_documents: [], ocr_result_revision: 'rev1', source_changed: false, source_edits: [], link_candidates: []};
const failureCalls = [];
let failure = {run_id: 'r1', at: '2026-11-23T19:32:46Z', code: 'internal_error', http_status: 200,
  detail: 'не удалось загрузить проверку ответа (jsonschema): ModuleNotFoundError', content: '{"reply":"Из сообщения извлечены реквизиты"}'};
const api = async (path, options) => {
  if (path === '/product-groups') return {items: []};
  if (path === '/tasks/t') return detail;
  if (path === '/tasks/t/history') return {items: [], next_cursor: null};
  if (path === '/chats/c/messages') return {items: [{id: 'm', source_version_id: 's', text: 'text', attachments: []}]};
  if (path === '/tasks/t/messages') return {items: [], next_cursor: null};
  if (path === '/tasks/t/analysis/r1?refresh=force') {
    return {task_id: 't', run_id: 'r1', state: 'failed', freshness: 'current', application: 'not_applied', provider_state: 'unknown', files: [],
      error: {stage: 'openrouter', code: 'internal_error'}, ocr_result_revision: 'rev1'};
  }
  if (path === '/tasks/t/analysis-failure/r1') { failureCalls.push(options); return {schema_version: 3, failure}; }
  throw Error(path);
};

// A failed run shows the saved reason next to the status and keeps the model's answer one click away.
const view = createEditor({api, onPrepare() {}, notify: () => {}});
await view.load(base);
await settle();
assert.ok(has(view.element, n => n.textContent === 'Ошибка анализа: внутренняя ошибка'));
assert.equal(failureCalls.length, 1);
assert.equal(failureCalls[0].validate, false);
assert.equal(find(view.element, n => n.className === 'warning failure-detail').textContent,
  'Причина: не удалось загрузить проверку ответа (jsonschema): ModuleNotFoundError (HTTP 200)');
const raw = find(view.element, n => n.tagName === 'details' && n.className === 'failure-raw');
assert.equal(find(raw, n => n.tagName === 'summary').textContent, 'Ответ модели (не применён)');
assert.equal(find(raw, n => n.tagName === 'pre').textContent, '{"reply":"Из сообщения извлечены реквизиты"}');
// Redrawing does not ask the local service again.
await view.refresh();
assert.equal(failureCalls.length, 1);
// A run without a saved reason (older state) shows only the generic line.
failure = null;
const plain = createEditor({api: async (path, options) => path.includes('analysis-failure') ? {schema_version: 3, failure: null} : api(path, options), onPrepare() {}, notify: () => {}});
await plain.load(base);
await settle();
assert.ok(!has(plain.element, n => n.className === 'warning failure-detail'));
view.stop?.(); plain.stop?.();
console.log('editor failure: saved reason and model answer are shown once per run');
