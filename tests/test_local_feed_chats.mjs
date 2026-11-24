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
const find = (root, test) => { const match = list(root).find(test); assert.ok(match, 'expected element'); return match; };

const chat = (id, name, extra) => ({id, name, telegram_chat_id: '-100' + id, unanalysed: 0, questions: 0, unseen: 0, ready_positions: 0,
  last_received_at: '2026-11-20T10:00:00Z', ...extra});
const mapped = {archive_chat_id: 'x', target_chat_id: 7, target_name: 'Портал', revision: '1'};
const chats = [
  chat('a', 'Mercury Finance', {mapping: mapped, unanalysed: 12, unseen: 3, last_received_at: '2026-11-23T09:00:00Z'}),
  chat('b', 'Альфа поставки', {mapping: mapped, unanalysed: 0, questions: 2, ready_positions: 1, last_received_at: '2026-11-23T11:00:00Z'}),
  chat('c', 'Бета клиенты', {unanalysed: 40, last_received_at: '2026-11-21T08:00:00Z'}),
];
const api = async path => {
  if (path === '/chats?refresh=force') return {items: chats};
  if (path.startsWith('/chats/') && path.endsWith('/tasks')) return {items: []};
  if (path.includes('/messages')) return {items: []};
  throw Error(path);
};
const feed = createFeed({api, onTask: () => {}, notify: () => {}, initialDay: 'all'});
await feed.load(null);
const names = () => list(feed.element).filter(n => n.className === 'chat-name').map(n => n.textContent);
const input = () => find(feed.element, n => n.attributes['aria-label'] === 'Поиск по чатам');
const sort = () => find(feed.element, n => n.attributes['aria-label'] === 'Порядок чатов');
const title = () => find(feed.element, n => n.className === 'section-title').textContent;

// One line per chat, no identifier; counters are short pills, details are in the tooltip.
assert.deepEqual(names(), ['Альфа поставки', 'Mercury Finance', 'Бета клиенты']);
assert.equal(title(), 'Чаты · 3');
assert.ok(!list(feed.element).some(n => n.className === 'chat-id' || (typeof n.textContent === 'string' && n.textContent.startsWith('ID -'))));
const row = name => find(feed.element, n => n.tagName === 'button' && n.className.includes('chat-item') && list(n).some(x => x.className === 'chat-name' && x.textContent === name));
const pills = name => list(row(name)).filter(n => n.className === 'pill').map(n => `${n.dataset.kind}:${n.textContent}`);
assert.deepEqual(pills('Mercury Finance'), ['new:12']);
assert.deepEqual(pills('Альфа поставки'), ['questions:2', 'ready:1']);
// A chat without a link to a portal chat is marked: nothing can be written for it.
assert.ok(!pills('Mercury Finance').includes('unmapped:⚠'));
assert.ok(pills('Бета клиенты').includes('unmapped:⚠'));
assert.match(row('Mercury Finance').title, /Необработано за все дни: 12 · Вопросы: 0 · Непросмотрено за все дни: 3/);
assert.equal(find(row('Mercury Finance'), n => n.className === 'chat-name').dataset.unseen, 'true');
assert.equal(find(row('Бета клиенты'), n => n.className === 'chat-name').dataset.unseen, undefined);

// Sorting.
sort().value = 'new'; sort().fire('change');
assert.deepEqual(names(), ['Бета клиенты', 'Mercury Finance', 'Альфа поставки']);
sort().value = 'name'; sort().fire('change');
assert.deepEqual(names(), ['Альфа поставки', 'Бета клиенты', 'Mercury Finance']);

// Search by name or number; the search field is not rebuilt while typing.
const field = input();
field.value = 'мерк'; field.fire('input');
assert.deepEqual(names(), []);
assert.ok(list(feed.element).some(n => n.textContent === 'Чаты не найдены.'));
field.value = 'merc'; field.fire('input');
assert.deepEqual(names(), ['Mercury Finance']);
assert.equal(title(), 'Чаты · 1 из 3');
assert.equal(input(), field);
field.value = '-100c'; field.fire('input');
assert.deepEqual(names(), ['Бета клиенты']);
field.value = ''; field.fire('input');
assert.equal(names().length, 3);
assert.equal(title(), 'Чаты · 3');
feed.stop();
console.log('chat list: compact rows, pills, search and sorting passed');
