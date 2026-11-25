import assert from 'node:assert/strict';
import {copyText, createFeed} from '../local_analysis/static/feed.mjs';

class Node {
  constructor(tag) {
    this.tagName = tag; this.children = []; this.dataset = {}; this.events = {}; this.attributes = {};
    this.className = ''; this.textContent = ''; this.title = '';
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
const sleep = () => new Promise(resolve => setTimeout(resolve, 15));

const base = {archive_state: 'available', disposition: 'unprocessed', disposition_basis: null, work_state: 'idle', view: 'unviewed', manual_mark: null};
const states = {
  fresh: base,
  hidden: {...base, disposition: 'processed', disposition_basis: 'not_offer', manual_mark: 'not_offer'},
  recorded: {...base, disposition: 'processed', disposition_basis: 'resolved_positions', view: 'viewed'},
  work: {...base, work_state: 'in_progress'},
  manual: {...base, disposition: 'processed', disposition_basis: 'manual', manual_mark: 'manual'},
};
const row = (i, stateName, text) => ({id: `m${i}`, source_version_id: `v${i}`, chat_id: 'chat', text, author: 'Источник',
  sent_at: '2026-01-01T00:00:00Z', version_state: states[stateName], attachments: []});
const rows = [row(1, 'fresh', 'Условия по компании'), row(2, 'hidden', 'Привет, как дела?'), row(3, 'recorded', 'Записано'),
  row(4, 'work', 'В работе'), row(5, 'manual', 'Разобрано руками'), row(6, 'fresh', 'Добрый день')];
const requests = [];
const api = async (path, options) => {
  if (path === '/chats?refresh=force') return {items: [{id: 'chat', name: 'Источник', telegram_chat_id: '1'}]};
  if (path === '/chats/chat/messages') return {items: rows};
  if (path === '/chats/chat/tasks') return {items: []};
  if (path === '/chats/chat/messages/disposition') {
    requests.push(options.body);
    for (const item of options.body.messages) {
      const target = rows.find(r => r.id === item.message_id);
      assert.equal(target.source_version_id, item.expected_source_version_id);
      target.version_state = options.body.action === 'not_offer' ? states.hidden : options.body.action === 'reopen' ? states.fresh : states.manual;
    }
    return {items: []};
  }
  throw Error(`unexpected ${path}`);
};
const feed = createFeed({api, onTask: () => {}, notify: () => {}, initialDay: 'all'});
await feed.load('chat');
const shown = () => rows.filter(r => has(feed.element, n => n.dataset.sourceVersion === r.source_version_id)).map(r => r.source_version_id);
const chip = label => find(feed.element, n => n.tagName === 'button' && n.textContent === label);
const count = label => find(chip(label), n => n.className === 'chip-count').textContent;
const card = id => find(feed.element, n => n.dataset.sourceVersion === id);
const cardButton = (id, text) => find(card(id), n => n.tagName === 'button' && n.textContent === text);
const toast = () => find(feed.element, n => n.className === 'toast');

// "All" shows processed and unprocessed messages but not the hidden ones; counters add up per category.
assert.deepEqual(shown(), ['v1', 'v3', 'v4', 'v5', 'v6']);
assert.deepEqual(['Все', 'Требуют обработки', 'В работе', 'Обработанные', 'Скрытые'].map(count), ['5', '2', '1', '2', '1']);
assert.ok(has(feed.element, n => n.textContent === 'Скрыто как не относящиеся к заявкам: 1. '));
assert.equal(find(card('v3'), n => n.className === 'status').dataset.tone, 'ok');
assert.match(find(card('v3'), n => n.className === 'status').title, /записаны/);

// Each filter shows exactly its category; hidden messages are a thin line with one way back.
await chip('Требуют обработки').fire('click');
assert.deepEqual(shown(), ['v1', 'v6']);
await chip('В работе').fire('click');
assert.deepEqual(shown(), ['v4']);
await chip('Обработанные').fire('click');
assert.deepEqual(shown(), ['v3', 'v5']);
await chip('Скрытые').fire('click');
assert.deepEqual(shown(), ['v2']);
assert.ok(card('v2').className.includes('message-hidden'));
assert.ok(!has(card('v2'), n => n.attributes['aria-label'] === 'Выбрать сообщение'));

// Quick actions depend on the state: hide only for new messages, "return" only for manual marks.
await chip('Все').fire('click');
assert.ok(has(card('v1'), n => n.tagName === 'button' && n.textContent === 'Скрыть'));
assert.ok(!has(card('v3'), n => n.tagName === 'button' && n.textContent === 'Скрыть'));
assert.ok(!has(card('v4'), n => n.tagName === 'button' && n.textContent === 'Скрыть'));
assert.ok(has(card('v5'), n => n.tagName === 'button' && n.textContent === 'Вернуть в обработку'));
assert.ok(!has(card('v3'), n => n.tagName === 'button' && n.textContent === 'Отметить просмотренным'));
assert.ok(has(card('v1'), n => n.tagName === 'button' && n.textContent === 'Отметить просмотренным'));

// "Copy" puts the origin on the first line and the text unchanged below it, with nothing saved or sent.
const copied = [];
Object.defineProperty(globalThis.navigator, 'clipboard', {configurable: true, value: {writeText: async text => { copied.push(text); }}});
const before = requests.length;
const copyButton = cardButton('v1', 'Копировать');
await copyButton.fire('click');
assert.equal(copied.length, 1);
const [first, ...rest] = copied[0].split('\n');
assert.match(first, /^«Источник» — Источник, \d\d\.\d\d\.\d{4} \d\d:\d\d:$/);
assert.equal(rest.join('\n'), 'Условия по компании');
assert.equal(copyButton.textContent, 'Скопировано');
assert.equal(requests.length, before);
assert.equal(copyText({text: 'Строка 1\nСтрока 2', author: 'Kancev', sent_at: null, attachments: [{name: 'карточка.pdf'}, {name: null}]}, 'Treasury /11.26'),
  '«Treasury /11.26» — Kancev, Время неизвестно · файлы: карточка.pdf, без названия:\nСтрока 1\nСтрока 2');
assert.equal(copyText({text: '', author: null, sent_at: null, attachments: []}, null), '«Чат без названия» — автор неизвестен, Время неизвестно:\n(сообщение без текста)');

// One tap hides a message, a selected one leaves the selection, and the undo brings it back.
const pick = find(card('v6'), n => n.attributes['aria-label'] === 'Выбрать сообщение');
pick.checked = true; pick.fire('change');
assert.equal(find(feed.element, n => n.className === 'selection-count').textContent, 'Выбрано: 0 файлов · 1 сообщений');
await cardButton('v6', 'Скрыть').fire('click');
assert.deepEqual(requests.at(-1), {action: 'not_offer', messages: [{message_id: 'm6', expected_source_version_id: 'v6'}], reason: null});
assert.deepEqual(shown(), ['v1', 'v3', 'v4', 'v5']);
assert.equal(find(feed.element, n => n.className === 'selection-count').textContent, 'Выбрано: 0 файлов · 0 сообщений');
assert.equal(toast().hidden, false);
assert.ok(has(toast(), n => n.textContent === 'Сообщение скрыто: не относится к заявкам.'));
assert.equal(count('Скрытые'), '2');
find(toast(), n => n.tagName === 'button' && n.textContent === 'Вернуть').fire('click');
await sleep();
assert.equal(requests.at(-1).action, 'reopen');
assert.deepEqual(shown(), ['v1', 'v3', 'v4', 'v5', 'v6']);
assert.equal(toast().hidden, true);

// A message hidden by mistake is restored from the "Hidden" list.
await cardButton('v1', 'Скрыть').fire('click');
assert.deepEqual(shown(), ['v3', 'v4', 'v5', 'v6']);
await chip('Скрытые').fire('click');
assert.deepEqual(shown(), ['v1', 'v2']);
await cardButton('v2', 'Вернуть').fire('click');
assert.equal(requests.at(-1).action, 'reopen');
assert.deepEqual(shown(), ['v1']);
await chip('Все').fire('click');
assert.deepEqual(shown(), ['v2', 'v3', 'v4', 'v5', 'v6']);

// Several selected messages can be hidden together and restored with one undo.
for (const id of ['v2', 'v6']) {
  const box = find(card(id), n => n.attributes['aria-label'] === 'Выбрать сообщение');
  box.checked = true; box.fire('change');
}
await find(feed.element, n => n.tagName === 'button' && n.textContent === 'Не относится к заявкам').fire('click');
assert.equal(requests.at(-1).messages.length, 2);
assert.ok(has(toast(), n => n.textContent === 'Скрыто сообщений: 2. Они не относятся к заявкам.'));
find(toast(), n => n.tagName === 'button' && n.textContent === 'Вернуть').fire('click');
await sleep();
assert.equal(requests.at(-1).messages.length, 2);
assert.equal(requests.at(-1).action, 'reopen');
// The selection bar has its own slot (the right column on a wide screen), not the scrolling feed panel.
const panelNode = find(feed.element, n => n.className === 'feed-panel');
assert.ok(!has(panelNode, n => n.className === 'selection-panel'));
assert.ok(has(feed.selectionElement, n => n.className === 'selection-panel'));
feed.dockSelection();
assert.ok(has(feed.element, n => n === feed.selectionElement));
feed.stop();
console.log('feed visibility: categories, filters with counters, quick hide with undo and restore passed');
