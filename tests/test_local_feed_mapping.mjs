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
const targetPaths = [];
let targets = {error: new Error('Целевой сервер недоступен. Проверьте подключение.')};
let gate = null;
const saved = [];
const api = async (path, options = {}) => {
  if (path === '/mappings') { saved.push(options.body); return {schema_version: 3, mapping: {revision: '1'}}; }
  if (path === '/chats?refresh=force') { if (gate) await gate; return {items: [{id: 'chat', name: 'Источник', telegram_chat_id: '1'}]}; }
  if (path === '/chats/chat/messages') return {items: [row]};
  if (path === '/chats/chat/tasks') return {items: []};
  if (path === '/mappings/history') return {items: [], next_cursor: null};
  if (path.startsWith('/target-chats')) { targetPaths.push(path); if (targets.error) throw targets.error; return {items: targets.items, next_cursor: targets.cursor || null}; }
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
assert.deepEqual(targetPaths.at(-1), '/target-chats?query=%D0%98%D1%81%D1%82%D0%BE%D1%87%D0%BD%D0%B8%D0%BA');
assert.ok(has(feed.element, n => n.className.startsWith('warning') && n.textContent.startsWith('В портале нет чата с названием «Источник». Создайте его в портале (платформа Telegram)')));
// "Show all chats" drops the name filter; a name typed by hand is sent as the query.
await button(feed, 'Показать все чаты').fire('click');
assert.equal(targetPaths.at(-1), '/target-chats');
assert.ok(has(feed.element, n => n.className.startsWith('warning') && n.textContent.startsWith('На сервере нет чатов')));
assert.ok(!hasButton(feed, 'Показать все чаты'));
const searchLabel = find(feed.element, n => n.tagName === 'label' && has(n, x => x.textContent === 'Поиск чата по названию'));
const searchInput = find(searchLabel, n => n.tagName === 'input');
searchInput.value = 'Целевой';
await button(feed, 'Найти').fire('click');
assert.equal(targetPaths.at(-1), '/target-chats?query=%D0%A6%D0%B5%D0%BB%D0%B5%D0%B2%D0%BE%D0%B9');
assert.ok(!has(feed.element, n => n.tagName === 'select' && n.attributes['aria-label'] === 'Чат приложения'));
assert.equal(button(feed, 'Сохранить привязку').disabled, true);
await button(feed, 'Отмена').fire('click');
assert.ok(hasButton(feed, 'Привязать'));
assert.ok(!hasButton(feed, 'Сохранить привязку'));

// Only Telegram chats of the portal can be chosen; the others stay visible but disabled, with the reason.
targets = {items: [{id: 7, name: 'Целевой чат', platform: 'telegram'}, {id: 8, name: 'Целевой WA', platform: 'whatsapp'},
  {id: 9, name: 'Целевой без платформы', platform: 'unknown'}], cursor: 'next'};
await button(feed, 'Привязать').fire('click');
const options = list(find(feed.element, n => n.tagName === 'select' && n.attributes['aria-label'] === 'Чат приложения')).filter(n => n.tagName === 'option');
assert.deepEqual(options.map(n => n.disabled === true), [false, false, true, true]);
assert.match(options[2].textContent, /запись невозможна для этой платформы/);
assert.match(options[3].textContent, /платформа не указана, запись невозможна/);
// The next page keeps the same name filter, because the cursor is bound to it.
targets = {items: [], cursor: null};
await button(feed, 'Показать ещё чаты').fire('click');
assert.ok(targetPaths.at(-1).startsWith('/target-chats?query=') && targetPaths.at(-1).includes('cursor=next'));
await button(feed, 'Отмена').fire('click');
targets = {items: [{id: 7, name: 'Целевой чат', platform: 'telegram'}]};

// A chat is all a mapping needs: no reason is asked, a fixed one is sent for the server record.
targets = {items: [{id: 7, name: 'Целевой чат', platform: 'telegram'}]};
await button(feed, 'Привязать').fire('click');
const select = find(feed.element, n => n.attributes['aria-label'] === 'Чат приложения');
assert.ok(!has(feed.element, n => n.textContent === 'Причина выбора'));
assert.equal(button(feed, 'Сохранить привязку').disabled, true);
select.value = '7'; select.fire('change');
assert.equal(button(feed, 'Сохранить привязку').disabled, false);
await button(feed, 'Сохранить привязку').fire('click');
assert.equal(saved.at(-1).reason, 'Привязка чата оператором');
assert.equal(saved.at(-1).target_chat_id, 7);

// The chosen chat does not leak into the form of another chat.
await feed.navigate('chat');
assert.ok(!hasButton(feed, 'Сохранить привязку'));
await button(feed, 'Привязать').fire('click');
assert.equal(button(feed, 'Сохранить привязку').disabled, true);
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

// A newly created UI restores an uncertain mapping from server state, and only
// retries when the operator clicks, using the original request and key.
const original = {archive_chat_id:'chat',target_chat_id:7,expected_revision:null,reason:'Синтетика'};
let pendingMapping = {key:'original-key',body:original}, writes=[];
const recoveryApi = async (path, options={}) => {
  if (path === '/chats?refresh=force') return {items:[{id:'chat',name:'WA',source:'whatsapp',source_chat_id:'123@g.us',pending_mapping:pendingMapping}]};
  if (path === '/chats/chat/messages') return {items:[row]};
  if (path === '/chats/chat/tasks') return {items:[]};
  if (path === '/mappings') { writes.push(options); pendingMapping=null; return {mapping:{}}; }
  throw Error(`unexpected ${path}`);
};
const restored = createFeed({api:recoveryApi,onTask:()=>{},notify:()=>{},initialDay:'all'});
await restored.load('chat');
assert.equal(writes.length,0);
assert.ok(hasButton(restored,'Проверить привязку'));
assert.ok(!hasButton(restored,'Привязать'));
await button(restored,'Проверить привязку').fire('click');
assert.equal(writes.length,1);
assert.equal(writes[0].key,'original-key');
assert.deepEqual(writes[0].body,original);
restored.stop();

// A detached restore is reconciled read-only instead of replaying a write.
let restorePending = {key:'restored-key',body:original,restore:true}, restoreCalls=[];
const restoreApi = async (path, options={}) => {
  if (path === '/chats?refresh=force') return {items:[{id:'chat',name:'WA',source:'whatsapp',source_chat_id:'123@g.us',pending_mapping:restorePending}]};
  if (path === '/chats/chat/messages') return {items:[row]};
  if (path === '/chats/chat/tasks') return {items:[]};
  if (path === '/mappings/reconcile-restore') { restoreCalls.push({path,...options}); restorePending=null; return {mapping:{}}; }
  throw Error(`unexpected ${path}`);
};
const restoreFeed = createFeed({api:restoreApi,onTask:()=>{},notify:()=>{},initialDay:'all'});
await restoreFeed.load('chat');
assert.equal(restoreCalls.length,0);
await button(restoreFeed,'Проверить привязку').fire('click');
assert.deepEqual(restoreCalls[0].body,{key:'restored-key'});
assert.equal(restoreCalls[0].path,'/mappings/reconcile-restore');
restoreFeed.stop();

const warningApi = async path => {
  if (path === '/chats?refresh=force') return {items:[],archive_problems:['archive_event_unreadable']};
  throw Error(`unexpected ${path}`);
};
const damagedFeed = createFeed({api:warningApi,onTask:()=>{},notify:()=>{},initialDay:'all'});
await damagedFeed.load(null);
assert.ok(text(damagedFeed,'Часть событий архива повреждена или недоступна. Их влияние неизвестно; обработка заблокирована.'));
damagedFeed.stop();
