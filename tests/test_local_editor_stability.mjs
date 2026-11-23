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
let runCalls = 0, runState = () => 'failed', revision = 'rev1', gate = null;
const api = async path => {
  if (path === '/product-groups') return {items: []};
  if (path === '/tasks/t') return detail;
  if (path === '/tasks/t/history') return {items: [], next_cursor: null};
  if (path === '/chats/c/messages') return {items: [{id: 'm', source_version_id: 's', text: 'text', attachments: []}]};
  if (path === '/tasks/t/messages') return {items: [], next_cursor: null};
  if (path === '/tasks/t/analysis/r1?refresh=force') {
    runCalls += 1;
    if (gate) await gate;
    return {task_id: 't', run_id: 'r1', state: runState(runCalls), freshness: 'current', application: 'not_applied', provider_state: 'unknown', files: [],
      error: {stage: 'openrouter', code: 'invalid_response'}, ocr_result_revision: revision};
  }
  throw Error(path);
};

// Timers: the 15 s freshness timer only records; poll timers run at once, so the schedule can be read.
const delays = [];
globalThis.setTimeout = (fn, ms, ...args) => {
  delays.push(ms);
  if (ms !== 15000) queueMicrotask(() => fn(...args));
  return {unref() {}};
};

// 1. A background check with unchanged data leaves the screen untouched; an explicit refresh rebuilds it.
let view = createEditor({api, onPrepare() {}, notify: () => {}});
await view.load(base);
await settle();
const before = [...view.element.children];
await view.refresh({background: true});
assert.deepEqual(view.element.children, before, 'unchanged data must not rebuild the screen');
assert.ok(find(view.element, n => n.className === 'run-state').textContent.startsWith('Анализ: ошибка'));
await view.refresh();
assert.notDeepEqual(view.element.children.map(n => n), before);

// 2. A rebuild keeps the sections the operator opened or closed.
const section = name => find(view.element, n => n.tagName === 'details' && n.className === name);
section('materials').open = false;
section('ocr-panel').open = true;
await view.refresh();
assert.equal(section('materials').open, false);
assert.equal(section('ocr-panel').open, true);

// 3. A background check does not flash "checking…"; an explicit one still does.
let release;
gate = new Promise(resolve => { release = resolve; });
const background = view.refresh({background: true});
await Promise.resolve();
assert.ok(find(view.element, n => n.className === 'run-state').textContent.startsWith('Анализ: ошибка'));
release(); await background; gate = null;
gate = new Promise(resolve => { release = resolve; });
const explicit = view.refresh();
await Promise.resolve();
assert.equal(find(view.element, n => n.className === 'run-state').textContent, 'Проверяется актуальность анализа…');
release(); await explicit; gate = null;
view.stop();

// 4. An unconfirmed state is retried with growing pauses and then stops; there is a way to check again.
delays.length = 0; runCalls = 0; revision = 'other';
view = createEditor({api, onPrepare() {}, notify: () => {}});
await view.load(base);
await settle();
assert.deepEqual(delays.filter(ms => ms < 15000), [2000, 4000, 8000], 'back-off schedule');
const callsAfterStop = runCalls;
await settle();
assert.equal(runCalls, callsAfterStop, 'no endless polling');
assert.ok(has(view.element, n => n.tagName === 'button' && n.textContent === 'Проверить снова'));
view.stop();

// 5. A running analysis is polled steadily until it ends.
delays.length = 0; runCalls = 0; revision = 'rev1';
runState = count => count < 4 ? 'running' : 'completed';
view = createEditor({api, onPrepare() {}, notify: () => {}});
await view.load(base);
await settle();
assert.equal(delays.filter(ms => ms === 1500).length, 2);
assert.equal(find(view.element, n => n.className === 'run-state').textContent.startsWith('Анализ: завершён'), true);
view.stop();
globalThis.setTimeout = realSetTimeout;
console.log('editor stability: background refresh, kept sections, bounded polling passed');
