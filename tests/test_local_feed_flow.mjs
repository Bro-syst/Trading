import assert from 'node:assert/strict';
import {createFeed} from '../local_analysis/static/feed.mjs';

class Node {
  constructor(tag) {
    this.tagName = tag; this.children = []; this.dataset = {}; this.events = {}; this.attributes = {};
    this.className = ''; this.textContent = ''; this.title = ''; this.value = '';
    this.classList = {add: name => { this.className += ' ' + name; }, toggle: () => {}};
  }
  append(...items) { this.children.push(...items); }
  replaceChildren(...items) { this.children = items; }
  setAttribute(key, value) { this.attributes[key] = value; }
  addEventListener(name, handler) { this.events[name] = handler; }
  fire(name) { return this.events[name]?.({target: this}); }
}
globalThis.document = {createElement: tag => new Node(tag), visibilityState: 'visible'};
const list = node => [node, ...node.children.flatMap(list)];
const has = (root, test) => list(root).some(test);
const find = (root, test) => { const match = list(root).find(test); assert.ok(match, 'expected element'); return match; };

const idle = {archive_state: 'available', disposition: 'unprocessed', disposition_basis: null, work_state: 'idle', view: 'unviewed', manual_mark: null};
const manual = {...idle, disposition: 'processed', disposition_basis: 'manual', manual_mark: 'manual'};
const rows = [
  {id: 'm1', source_version_id: 'v1', chat_id: 'chat', text: 'Условия', author: 'Источник', sent_at: '2026-01-01T00:00:00Z', version_state: idle, attachments: []},
  {id: 'm2', source_version_id: 'v2', chat_id: 'chat', text: 'Готово руками', author: 'Источник', sent_at: '2026-01-01T00:01:00Z', version_state: manual, attachments: []},
];
let failing = false;
const tasks = [];
const api = async (path, options) => {
  if (path === '/chats?refresh=force') { if (failing) { const error = new Error('Архив недоступен. Проверьте подключение и повторите.'); error.status = 503; throw error; }
    return {items: [{id: 'chat', name: 'Источник', telegram_chat_id: '1'}]}; }
  if (path === '/chats/chat/messages') return {items: rows};
  if (path === '/chats/chat/tasks') return {items: []};
  if (path === '/tasks') return {task: {id: 'task', chat_id: 'chat', ...options.body}};
  throw Error(`unexpected ${path}`);
};
const feed = createFeed({api, onTask: (...args) => { tasks.push(args); }, notify: () => {}, initialDay: 'all'});
await feed.load('chat');
const bar = () => find(feed.element, n => n.className === 'selection-panel');
const button = text => find(feed.element, n => n.tagName === 'button' && n.textContent === text);
const pick = id => { const box = find(find(feed.element, n => n.dataset.sourceVersion === id), n => n.attributes['aria-label'] === 'Выбрать сообщение'); box.checked = true; box.fire('change'); };

// Nothing selected: the bar is a quiet hint, not a wall of disabled controls.
assert.equal(bar().dataset.empty, 'true');
assert.ok(has(bar(), n => n.className === 'selection-hint' && n.textContent.includes('«Разобрать»')));
// Parameters are a closed optional section.
const details = find(feed.element, n => n.tagName === 'details' && n.className === 'selection-params');
assert.equal(details.open, false);
assert.equal(find(details, n => n.tagName === 'summary').textContent, 'Параметры разбора · не заданы, можно не заполнять');

// One selected message: one primary action; "remove manual mark" appears only when it applies.
pick('v1');
assert.equal(bar().dataset.empty, 'false');
assert.ok(!has(bar(), n => n.className === 'selection-hint'));
assert.equal(button('Разобрать').disabled, false);
assert.ok(!has(feed.element, n => n.tagName === 'button' && n.textContent === 'Снять ручную отметку'));
const uncheck = id => { const box = find(find(feed.element, n => n.dataset.sourceVersion === id), n => n.attributes['aria-label'] === 'Выбрать сообщение'); box.checked = false; box.fire('change'); };
uncheck('v1'); pick('v2');
assert.ok(has(feed.element, n => n.tagName === 'button' && n.textContent === 'Снять ручную отметку'));
uncheck('v2'); pick('v1');

// "Разобрать" saves the selection and asks the work area to start the analysis.
await button('Разобрать').fire('click');
assert.equal(tasks.length, 1);
assert.deepEqual(tasks[0][2], {analyze: true});
assert.equal(tasks[0][0].id, 'task');
// The selection has become the task: the marks are cleared, so the next marks start a new set.
assert.equal(bar().dataset.empty, 'true');
pick('v1');

// A failed refresh is explained where it cannot scroll away, and one tap repairs it.
failing = true;
await assert.rejects(feed.refresh({quiet: true}), /Архив недоступен/);
const status = find(feed.element, n => n.className === 'sync-status');
assert.ok(has(status, n => typeof n.textContent === 'string' && n.textContent.startsWith('⚠ Лента не обновлена: Архив недоступен')));
assert.ok(has(bar(), n => n.className.includes('stale-note')));
assert.equal(button('Разобрать').disabled, true);
failing = false;
await button('Повторить').fire('click');
assert.ok(!has(feed.element, n => n.className === 'sync-status'));
assert.equal(button('Разобрать').disabled, false);
feed.stop();

// A server that does not know the day window must not break the feed: messages load, counters are unknown.
const today = new Date(2026, 0, 1, 12);
const sent = new Date(2026, 0, 1, 10).toISOString();
const oldServer = createFeed({now: () => today, notify: () => {}, onTask: () => {}, api: async path => {
  if (path === '/chats?refresh=force') return {items: [{id: 'chat', name: 'Источник', telegram_chat_id: '1', unanalysed: 9, mapping: {archive_chat_id: 'chat', target_chat_id: 7, target_name: 'Портал', revision: '1'}, unseen: 9}]};
  if (path.startsWith('/chats?refresh=force&from=')) { const error = new Error('Проверьте заполненные поля.'); error.status = 400; throw error; }
  if (path.startsWith('/chats/chat/messages')) return {items: [{...rows[0], sent_at: sent}]};
  if (path === '/chats/chat/tasks') return {items: []};
  throw Error(path);
}});
await oldServer.load('chat');
assert.ok(has(oldServer.element, n => n.dataset.sourceVersion === 'v1'));
assert.ok(has(oldServer.element, n => n.className === 'chat-scope' && n.textContent.includes('недоступны')));
assert.ok(!has(oldServer.element, n => n.className === 'sync-status'));
assert.deepEqual(list(oldServer.element).filter(n => n.className === 'pill').map(n => `${n.dataset.kind}:${n.textContent}`), ['unknown:?']);
oldServer.stop();

// With a task open on the right, "Разобрать" says it will close it, and nothing is created when the operator stays.
let leaveAnswer = false, posted = 0;
const asked = [];
const guarded = createFeed({api: async (path, options) => { if (path === '/tasks') posted++; return api(path, options); },
  onTask: (...args) => { tasks.push(args); }, notify: () => {}, initialDay: 'all',
  canLeave: id => { asked.push(id ?? null); return leaveAnswer; }, taskOpen: () => true});
await guarded.load('chat');
const guardedButton = text => find(guarded.element, n => n.tagName === 'button' && n.textContent === text);
const guardedPick = id => { const box = find(find(guarded.element, n => n.dataset.sourceVersion === id), n => n.attributes['aria-label'] === 'Выбрать сообщение'); box.checked = true; box.fire('change'); };
guardedPick('v1');
assert.ok(has(guarded.element, n => n.className === 'selection-note' && n.textContent.includes('открытая справа закроется')));
const before = tasks.length;
await guardedButton('Разобрать').fire('click');
assert.deepEqual([posted, tasks.length - before, asked], [0, 0, [null]], 'the operator stayed: no task is created');
leaveAnswer = true;
await guardedButton('Разобрать').fire('click');
assert.deepEqual([posted, tasks.length - before], [1, 1]);
guarded.stop();
console.log('analysis flow: one step to start, optional parameters, visible refresh failure, leaving the open task passed');
