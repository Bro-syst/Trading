import assert from 'node:assert/strict';
import {createFeed} from '../local_analysis/static/feed.mjs';

class Node {
  constructor(tag) {
    this.tagName = tag;
    this.children = [];
    this.dataset = {};
    this.events = {};
    this.attributes = {};
    this.className = '';
    this.classList = {add: name => { this.className += ' ' + name; },
      toggle: (name, enabled) => { if (enabled) this.className += ' ' + name; }};
    this.textContent = '';
  }
  append(...items) { this.children.push(...items); }
  replaceChildren(...items) { this.children = items; }
  setAttribute(key, value) { this.attributes[key] = value; }
  addEventListener(name, handler) { this.events[name] = handler; }
  fire(name) { return this.events[name]?.({target: this}); }
}
globalThis.document = {createElement: tag => new Node(tag)};

const list = node => [node, ...node.children.flatMap(list)];
const find = (root, test) => {
  const match = list(root).find(test);
  assert.ok(match, 'expected element');
  return match;
};
const state = {archive_state:'available', disposition:'unprocessed', disposition_basis:null, work_state:'idle'};
const source = i => ({id:`m${i}`, source_version_id:`v${i}`, chat_id:'chat',
  text:`Text ${i}`, author:'Источник', sent_at:'2026-01-01T00:00:00Z', version_state:state, attachments:[]});
const rows = [source(1), source(2), source(3), source(4)];
rows[0].attachments = [{id:'file', version_id:'file-v', name:'a.pdf', received:'saved', uses:[]}];
const calls = [];
const api = async (path, options) => {
  calls.push({path, options});
  if (path === '/chats?refresh=force') return {items:[{id:'chat', name:'Источник', telegram_chat_id:'1'}]};
  if (path === '/chats/chat/messages') return {items:rows};
  if (path === '/chats/chat/tasks') return {items:[]};
  if (path.startsWith('/target-chats')) return {items:[{id:7,name:'Целевой чат',platform:'telegram'}]};
  if (path === '/mappings') return {mapping:{archive_chat_id:'chat',target_chat_id:7,target_name:'Целевой чат',revision:'1'}};
  if (path === '/tasks') return {task:{id:'task', chat_id:'chat', ...options.body}};
  throw Error(`unexpected ${path}`);
};
let task;
const navigations = [];
const view = createFeed({api, onTask: value => { task = value; }, notify: () => {}, onNavigate: id => navigations.push(id), initialDay: 'all'});
await view.load('chat');
assert.deepEqual(navigations, []);
await find(view.element, node => node.tagName === 'button' && node.className.includes('chat-item')).fire('click');
assert.deepEqual(navigations, ['chat']);
await find(view.element, node => node.tagName === 'button' && node.textContent === 'Привязать').fire('click');
const mappingSelect = find(view.element, node => node.attributes['aria-label'] === 'Чат приложения');
mappingSelect.value = '7';
const mappingBox = find(view.element, node => node.className === 'mapping-box');
const mappingReason = find(find(mappingBox, node => node.tagName === 'label' && node.children.some(child => child.textContent === 'Причина выбора')), node => node.tagName === 'input');
mappingReason.value = 'Выбор источника';
await find(view.element, node => node.tagName === 'button' && node.textContent === 'Сохранить привязку').fire('click');
assert.equal(calls.find(call => call.path === '/mappings').options.body.target_chat_id, 7);
for (const id of ['v2', 'v3', 'v4']) {
  const article = find(view.element, node => node.dataset.sourceVersion === id);
  const check = find(article, node => node.attributes['aria-label'] === 'Выбрать сообщение');
  check.checked = true;
  check.fire('change');
}
const fileCheckbox = find(view.element, node => node.attributes['aria-label'] === 'Выбрать файл a.pdf');
fileCheckbox.checked = true;
fileCheckbox.fire('change');
assert.equal(find(view.element, node => node.className === 'selection-count').textContent, 'Выбрано: 1 файлов · 3 сообщений');
const rateField = label => find(find(view.element, node => node.tagName === 'label' && list(node).some(x => x.textContent === label)), node => node.tagName === 'input');
const sourceRate = rateField('Входящая ставка, %'), markup = rateField('Наценка, п.п.'), finalRate = rateField('Исходящая ставка, %');
sourceRate.value = '0.1'; sourceRate.fire('input'); markup.value = '0.2'; markup.fire('input');
assert.equal(finalRate.value, '0.3');
finalRate.value = '0.4'; finalRate.fire('input');
assert.match(find(view.element, node => node.className === 'rate-difference').textContent, /не совпадает/);
markup.value = '-1'; markup.fire('input'); assert.equal(finalRate.value, '0.4');
assert.match(find(view.element, node => node.className === 'rate-difference').textContent, /отрицательной/);
finalRate.value = ''; finalRate.fire('input'); markup.value = '0.2'; markup.fire('input');
assert.equal(finalRate.value, '0.3');
await find(view.element, node => node.tagName === 'button' && node.textContent === 'Разобрать').fire('click');
assert.ok(task);
const body = calls.find(call => call.path === '/tasks').options.body;
assert.deepEqual(body.message_versions, ['v2', 'v3', 'v4', 'v1']);
assert.deepEqual(body.file_versions, ['file-v']);
assert.equal(new Set(body.message_versions).size, 4);
assert.equal(body.kind, null);
assert.equal(body.final_rate, '0.3');
console.log('feed selection, attachment parent and task creation passed');
rows[1].version_state = {archive_state:'available', disposition:'unprocessed', work_state:'unknown'};
await view.refresh();
const unknown = find(view.element, node => node.dataset.sourceVersion === 'v2');
assert.equal(find(unknown, node => node.className === 'status').textContent, 'Состояние неизвестно');
assert.equal(find(view.element, node => node.tagName === 'button' && node.textContent === 'Обработано').disabled, true);
assert.equal(find(view.element, node => node.tagName === 'button' && node.textContent === 'Не относится к заявкам').disabled, true);

const firstPage = [source(1), source(2)];
const secondPage = [source(3)];
const pagedApi = async path => {
  if (path === '/chats?refresh=force') return {items:[{id:'chat', name:'Источник'}]};
  if (path === '/chats/chat/messages') return {items:firstPage, next_cursor:'page2'};
  if (path === '/chats/chat/messages?cursor=page2') return {items:secondPage, next_cursor:null};
  if (path === '/chats/chat/tasks') return {items:[]};
  throw Error(path);
};
const paged = createFeed({api:pagedApi, onTask:() => {}, notify:message => { throw Error(message); }, initialDay:'all'});
await paged.load('chat');
let firstVisible = find(paged.element, node => node.dataset.sourceVersion === 'v1');
let firstCheck = find(firstVisible, node => node.attributes['aria-label'] === 'Выбрать сообщение');
firstCheck.checked = true;
firstCheck.fire('change');
const boundary = find(paged.element, node => node.dataset.sourceVersion === 'v2');
assert.equal(find(boundary, node => node.attributes['aria-label'] === 'Выбрать сообщение').disabled, true);
await find(paged.element, node => node.tagName === 'button' && node.textContent === 'Показать ещё сообщения').fire('click');
firstVisible = find(paged.element, node => node.dataset.sourceVersion === 'v1');
firstCheck = find(firstVisible, node => node.attributes['aria-label'] === 'Выбрать сообщение');
assert.equal(firstCheck.checked, true);
assert.ok(find(paged.element, node => node.dataset.sourceVersion === 'v3'));
console.log('pagination preserves selection and avoids guessing page-boundary versions');

const oldVersion = {...source(8), id:'same', source_version_id:'old'};
const newVersion = {...source(9), id:'same', source_version_id:'new'};
const versionApi = async path => {
  if (path === '/chats?refresh=force') return {items:[{id:'chat',name:'Чат'}]};
  if (path === '/chats/chat/messages') return {items:[oldVersion],next_cursor:'next'};
  if (path === '/chats/chat/messages?cursor=next') return {items:[newVersion],next_cursor:null};
  if (path === '/chats/chat/tasks') return {items:[]};
  throw Error(path);
};
const versions = createFeed({api:versionApi,onTask:() => {},notify:message => { throw Error(message); },initialDay:'all'});
await versions.load('chat');
assert.equal(find(find(versions.element, node => node.dataset.sourceVersion === 'old'),
  node => node.attributes['aria-label'] === 'Выбрать сообщение').disabled, true);
await find(versions.element, node => node.tagName === 'button' && node.textContent === 'Показать ещё сообщения').fire('click');
assert.equal(find(find(versions.element, node => node.dataset.sourceVersion === 'old'),
  node => node.attributes['aria-label'] === 'Выбрать сообщение').disabled, true);
assert.equal(find(find(versions.element, node => node.dataset.sourceVersion === 'new'),
  node => node.attributes['aria-label'] === 'Выбрать сообщение').disabled, false);
assert.equal(list(versions.element).filter(node => node.className === 'message-versions').length, 1);
assert.ok(list(versions.element).some(node => node.tagName === 'summary' && node.textContent === 'Другие версии'));

oldVersion.is_current = false; newVersion.is_current = true; newVersion.is_edited = true; newVersion.edited_at = '2026-01-02T00:00:00Z';
await versions.refresh();
assert.ok(list(versions.element).some(node => node.textContent.startsWith('Отредактировано')));
newVersion.version_state = {archive_state:'available', disposition:'processed', work_state:'idle'};
await versions.refresh();
await find(versions.element, node => node.tagName === 'button' && node.textContent === 'Требуют обработки').fire('click');
assert.ok(!list(versions.element).some(node => node.dataset.sourceVersion === 'old' || node.dataset.sourceVersion === 'new'));
await find(versions.element, node => node.tagName === 'button' && node.textContent === 'Все').fire('click');
oldVersion.problems = ['source_order_ambiguous']; newVersion.problems = ['source_order_ambiguous']; newVersion.is_current = false;
await versions.refresh();
assert.ok(list(versions.element).some(node => node.tagName === 'summary' && node.textContent === 'Версии сообщения'));
assert.equal(find(find(versions.element, node => node.dataset.sourceVersion === 'new'), node => node.attributes['aria-label'] === 'Выбрать сообщение').disabled, true);
