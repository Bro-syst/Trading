import assert from 'node:assert/strict';
import {createFeed} from '../local_analysis/static/feed.mjs';

// «Пересечение задач» belongs to the selection that was sent: a changed selection or another chat starts without it.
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
const rows = ['m1', 'm2'].map((id, n) => ({id, source_version_id: 'v' + (n + 1), chat_id: 'chat', text: 'Условия ' + id, author: 'Источник', sent_at: '2026-01-01T00:0' + n + ':00Z', version_state: idle, attachments: []}));
let overlapping = true;
const tasks = [];
const api = async (path, options) => {
  if (path === '/chats?refresh=force') return {items: [{id: 'chat', name: 'Источник', telegram_chat_id: '1'}, {id: 'other', name: 'Другой', telegram_chat_id: '2'}]};
  if (path === '/chats/chat/messages') return {items: rows};
  if (path === '/chats/other/messages') return {items: []};
  if (path === '/chats/chat/tasks' || path === '/chats/other/tasks') return {items: []};
  if (path === '/tasks') {
    if (overlapping && options.body.message_versions.includes('v1')) {
      const error = new Error('overlap'); error.status = 409; error.code = 'overlap'; error.fields = {conflicting_task_ids: ['task-1']}; throw error;
    }
    return {task: {id: 'new', chat_id: 'chat', ...options.body}};
  }
  throw Error(`unexpected ${path}`);
};
const feed = createFeed({api, onTask: (...args) => { tasks.push(args); }, notify: () => {}, initialDay: 'all'});
await feed.load('chat');
const button = text => find(feed.element, n => n.tagName === 'button' && n.textContent === text);
const box = id => find(find(feed.element, n => n.dataset.sourceVersion === id), n => n.attributes['aria-label'] === 'Выбрать сообщение');
const pick = id => { box(id).checked = true; box(id).fire('change'); };
const unpick = id => { box(id).checked = false; box(id).fire('change'); };
const overlapShown = () => has(feed.element, n => n.tagName === 'button' && n.textContent === 'Отложить задачу task-1');

// The message is already in a task: «Разобрать» is blocked until the operator resolves it.
pick('v1');
await button('Разобрать').fire('click');
assert.equal(overlapShown(), true);
assert.equal(button('Разобрать').disabled, true);

// Another message is chosen: that old answer says nothing about it, the button works again.
unpick('v1'); pick('v2');
assert.equal(overlapShown(), false, 'the overlap of the previous selection is gone');
assert.equal(button('Разобрать').disabled, false);
await button('Разобрать').fire('click');
assert.equal(tasks.length, 1);
assert.deepEqual(tasks[0][0].message_versions, ['v2']);

// Choosing the same message again asks the server again and shows the overlap again.
pick('v1');
await button('Разобрать').fire('click');
assert.equal(overlapShown(), true);

// Another chat starts without the overlap of the first one.
await feed.load('other');
assert.equal(overlapShown(), false);
console.log('stale overlap after a changed selection passed');
