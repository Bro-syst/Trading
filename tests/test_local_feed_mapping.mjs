import assert from 'node:assert/strict';
import {createFeed} from '../local_analysis/static/feed.mjs';

class Node {
  constructor(tag) {
    this.tagName = tag; this.children = []; this.dataset = {}; this.events = {}; this.attributes = {};
    this.className = ''; this.textContent = '';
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
const button = (feed, text) => find(feed.element, n => n.tagName === 'button' && n.textContent === text);
const hasButton = (feed, text) => has(feed.element, n => n.tagName === 'button' && n.textContent === text);
const text = (feed, value) => has(feed.element, n => n.textContent === value);

const state = {archive_state: 'available', disposition: 'unprocessed', disposition_basis: null, work_state: 'idle'};
const row = {id: 'm1', source_version_id: 'v1', chat_id: 'chat', text: 'Text', author: 'Источник',
  sent_at: '2026-01-01T00:00:00Z', version_state: state, attachments: []};
let targets = {error: new Error('Целевой сервер недоступен. Проверьте подключение.')};
let gate = null;
const api = async path => {
  if (path === '/chats?refresh=force') { if (gate) await gate; return {items: [{id: 'chat', name: 'Источник', telegram_chat_id: '1'}]}; }
  if (path === '/chats/chat/messages') return {items: [row]};
  if (path === '/chats/chat/tasks') return {items: []};
  if (path === '/mappings/history') return {items: [], next_cursor: null};
  if (path === '/target-chats') { if (targets.error) throw targets.error; return {items: targets.items}; }
  throw Error(`unexpected ${path}`);
};
const feed = createFeed({api, onTask: () => {}, notify: () => {}, initialDay: 'all'});
await feed.load('chat');

// The form opens even if the server cannot be read, shows why, and can be closed and retried.
await button(feed, 'Привязать').fire('click');
assert.ok(text(feed, 'Целевой сервер недоступен. Проверьте подключение.'));
assert.ok(hasButton(feed, 'Повторить загрузку'));
assert.ok(hasButton(feed, 'Отмена'));
assert.ok(!hasButton(feed, 'Привязать'));
targets = {items: []};
await button(feed, 'Повторить загрузку').fire('click');
assert.ok(has(feed.element, n => n.className.startsWith('warning') && n.textContent.startsWith('На сервере нет чатов')));
assert.ok(!has(feed.element, n => n.tagName === 'select' && n.attributes['aria-label'] === 'Чат приложения'));
assert.equal(button(feed, 'Сохранить привязку').disabled, true);
await button(feed, 'Отмена').fire('click');
assert.ok(hasButton(feed, 'Привязать'));
assert.ok(!hasButton(feed, 'Сохранить привязку'));

// Saving is possible only with a chosen chat and a reason.
targets = {items: [{id: 7, name: 'Целевой чат', platform: 'telegram'}]};
await button(feed, 'Привязать').fire('click');
const select = find(feed.element, n => n.attributes['aria-label'] === 'Чат приложения');
const reasonLabel = find(feed.element, n => n.tagName === 'label' && has(n, x => x.textContent === 'Причина выбора'));
const reason = find(reasonLabel, n => n.tagName === 'input');
assert.equal(reason.placeholder, 'Например: основной чат этого источника');
assert.equal(button(feed, 'Сохранить привязку').disabled, true);
select.value = '7'; select.fire('change');
assert.equal(button(feed, 'Сохранить привязку').disabled, true);
reason.value = 'Основной чат'; reason.fire('input');
assert.equal(button(feed, 'Сохранить привязку').disabled, false);
reason.value = '   '; reason.fire('input');
assert.equal(button(feed, 'Сохранить привязку').disabled, true);

// The typed reason belongs to one chat and does not leak into another.
await feed.navigate('chat');
assert.ok(!hasButton(feed, 'Сохранить привязку'));
await button(feed, 'Привязать').fire('click');
const freshReason = find(find(feed.element, n => n.tagName === 'label' && has(n, x => x.textContent === 'Причина выбора')), n => n.tagName === 'input');
assert.equal(freshReason.value, '');
await button(feed, 'Отмена').fire('click');

// History opens and closes.
await button(feed, 'История привязки').fire('click');
assert.ok(text(feed, 'Записей истории нет.'));
await button(feed, 'Скрыть историю').fire('click');
assert.ok(!text(feed, 'Записей истории нет.'));
assert.ok(hasButton(feed, 'История привязки'));

// The periodic (quiet) refresh does not flash "state unknown"; the manual one does.
const statusText = () => find(feed.element, n => n.className === 'status').textContent;
assert.equal(statusText(), 'Не обработано');
let release; gate = new Promise(resolve => { release = resolve; });
const quiet = feed.refresh({quiet: true});
await Promise.resolve();
assert.equal(statusText(), 'Не обработано');
release(); await quiet; gate = null;
assert.ok(has(feed.element, n => n.className.includes('updated-at') && n.textContent.startsWith('Обновлено ')));
gate = new Promise(resolve => { release = resolve; });
const manual = feed.refresh();
await Promise.resolve();
assert.equal(statusText(), 'Состояние не подтверждено');
assert.ok(hasButton(feed, 'Обновление…'));
release(); await manual; gate = null;
assert.equal(statusText(), 'Не обработано');
feed.stop();
console.log('feed mapping dead ends, history toggle, save guard and quiet refresh passed');
