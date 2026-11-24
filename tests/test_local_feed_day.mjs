import assert from 'node:assert/strict';
import {createFeed} from '../local_analysis/static/feed.mjs';

class Node {
  constructor(tag) {
    this.tagName = tag; this.children = []; this.dataset = {}; this.events = {}; this.attributes = {};
    this.className = ''; this.textContent = '';
    this.classList = {add: name => { this.className += ' ' + name; },
      toggle: (name, enabled) => { if (enabled) this.className += ' ' + name; }};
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
const has = (root, test) => list(root).some(test);
const sleep = () => new Promise(resolve => setTimeout(resolve, 15));

const state = {archive_state: 'available', disposition: 'unprocessed', disposition_basis: null, work_state: 'idle'};
// Local wall-clock times: the day filter must follow the browser's calendar, not UTC.
const at = (month, day, hour, minute = 0) => new Date(2026, month - 1, day, hour, minute).toISOString();
const row = (i, sentAt) => ({id: `m${i}`, source_version_id: `v${i}`, chat_id: 'chat', text: `Text ${i}`,
  author: 'Источник', sent_at: sentAt, version_state: state, attachments: []});
const rows = [row(1, at(11, 22, 12)), row(2, at(11, 23, 0, 30)), row(3, at(11, 23, 10)), row(4, at(11, 24, 9))];
let clock = new Date(2026, 10, 23, 12);
const messagePaths = [];
const chatPaths = [];
const notices = [];
const api = async path => {
  if (path.startsWith('/chats?refresh=force')) {
    chatPaths.push(path);
    // The counters depend on the window the browser asked for.
    const counted = new URL(path, 'http://local').searchParams.has('from');
    return {items: [{id: 'chat', name: 'Источник', telegram_chat_id: '-1004386628221', mapping: {archive_chat_id: 'chat', target_chat_id: 7, target_name: 'Портал', revision: '1'}, unanalysed: counted ? 2 : 7, unseen: counted ? 1 : 4}]};
  }
  if (path.startsWith('/chats/chat/messages')) { messagePaths.push(path); return {items: rows}; }
  if (path === '/chats/chat/tasks') return {items: []};
  throw Error(`unexpected ${path}`);
};
const visible = feed => rows.filter(r => has(feed.element, n => n.dataset.sourceVersion === r.source_version_id)).map(r => r.source_version_id);
const button = (feed, text) => find(feed.element, n => n.tagName === 'button' && n.textContent === text);
const settingsSelect = feed => find(feed.element, n => n.tagName === 'select' && has(n, o => o.textContent === 'Свой день'));

const feed = createFeed({api, onTask: () => {}, notify: message => notices.push(message), now: () => clock});
await feed.load('chat');
// Default: the current local day; neighbouring UTC days are requested and narrowed in the browser.
assert.equal(messagePaths.at(-1), '/chats/chat/messages?from=2026-11-22&to=2026-11-24');
assert.deepEqual(visible(feed), ['v2', 'v3']);
assert.ok(has(feed.element, n => n.textContent === 'ID чата Telegram: -1004386628221'));
assert.ok(!has(feed.element, n => n.className === 'chat-id'));
// The chat counters follow the day: the browser sends the exact local day as a UTC interval.
const dayWindow = (year, month, date) => `from=${encodeURIComponent(new Date(year, month, date).toISOString())}&to=${encodeURIComponent(new Date(year, month, date + 1).toISOString())}`;
assert.equal(chatPaths.at(-1), '/chats?refresh=force&' + dayWindow(2026, 10, 23));
const pillOf = () => find(feed.element, n => n.tagName === 'button' && n.className.includes('chat-item')).children[1].children.map(n => `${n.dataset.kind}:${n.textContent}`);
assert.deepEqual(pillOf(), ['new:2']);
assert.ok(has(feed.element, n => n.className === 'chat-scope' && n.textContent === 'Счётчики: за 23.11.2026'));
assert.match(find(feed.element, n => n.tagName === 'button' && n.className.includes('chat-item')).title, /Необработано за 23\.11\.2026: 2 · .*Непросмотрено за 23\.11\.2026: 1/);
assert.ok(button(feed, 'Сегодня').className.includes('active'));

// A selection does not survive a change of day.
const check = find(find(feed.element, n => n.dataset.sourceVersion === 'v3'), n => n.attributes['aria-label'] === 'Выбрать сообщение');
check.checked = true; check.fire('change');
await button(feed, 'Все дни').fire('click'); await sleep();
assert.equal(messagePaths.at(-1), '/chats/chat/messages');
assert.deepEqual(visible(feed), ['v1', 'v2', 'v3', 'v4']);
assert.equal(chatPaths.at(-1), '/chats?refresh=force');
assert.deepEqual(pillOf(), ['new:7']);
assert.ok(has(feed.element, n => n.className === 'chat-scope' && n.textContent === 'Счётчики: за все дни'));
assert.match(notices.at(-1), /Выбор сброшен/);
assert.equal(find(feed.element, n => n.className === 'selection-count').textContent, 'Выбрано: 0 файлов · 0 сообщений');

// A chosen shared day applies to every chat.
const dayInput = find(feed.element, n => n.attributes['aria-label'] === 'День для всех чатов');
dayInput.value = '2026-11-22'; dayInput.fire('change'); await sleep();
assert.equal(messagePaths.at(-1), '/chats/chat/messages?from=2026-11-21&to=2026-11-23');
assert.deepEqual(visible(feed), ['v1']);
dayInput.value = ''; dayInput.fire('change'); await sleep();
assert.deepEqual(visible(feed), ['v2', 'v3']);

// The chat can override the shared day without changing it.
let select = settingsSelect(feed);
select.value = 'all'; select.fire('change'); await sleep();
assert.deepEqual(visible(feed), ['v1', 'v2', 'v3', 'v4']);
// The chat with its own day is counted for that day while the others keep the shared one.
assert.deepEqual(pillOf().slice(0, 1), ['new:7']);
assert.ok(chatPaths.slice(-2).includes('/chats?refresh=force'));
assert.ok(has(feed.element, n => n.className === 'chat-scope' && n.textContent === 'Счётчики: за 23.11.2026 · свой день у чатов: 1'));
assert.ok(has(feed.element, n => n.className === 'chat-own-day' && n.title === 'Свой день: все дни'));
assert.ok(has(feed.element, n => n.tagName === 'summary' && n.textContent === 'Настройки чата · все дни (свой день)'));
select = settingsSelect(feed);
select.value = 'day'; select.fire('change'); await sleep();
assert.equal(messagePaths.at(-1), '/chats/chat/messages?from=2026-11-22&to=2026-11-24');
select = settingsSelect(feed);
select.value = 'inherit'; select.fire('change'); await sleep();
assert.ok(!has(feed.element, n => n.className === 'chat-own-day'));
assert.deepEqual(visible(feed), ['v2', 'v3']);

// "Today" follows the calendar: the next refresh after midnight moves to the new day.
clock = new Date(2026, 10, 24, 0, 5);
await feed.refresh();
assert.equal(messagePaths.at(-1), '/chats/chat/messages?from=2026-11-23&to=2026-11-25');
assert.deepEqual(visible(feed), ['v4']);
feed.stop();

// Following pages keep the day range that the cursor was issued for.
const paths = [];
const pagedApi = async path => {
  paths.push(path);
  if (path.startsWith('/chats?refresh=force')) return {items: [{id: 'chat', name: 'Источник'}]};
  if (path === '/chats/chat/messages?from=2026-11-22&to=2026-11-24') return {items: [rows[2]], next_cursor: 'page2='};
  if (path === '/chats/chat/messages?from=2026-11-22&to=2026-11-24&cursor=page2%3D') return {items: [rows[1]], next_cursor: null};
  if (path === '/chats/chat/tasks') return {items: []};
  throw Error(path);
};
clock = new Date(2026, 10, 23, 12);
const paged = createFeed({api: pagedApi, onTask: () => {}, notify: message => { throw Error(message); }, now: () => clock});
await paged.load('chat');
await button(paged, 'Показать ещё сообщения').fire('click');
assert.ok(paths.includes('/chats/chat/messages?from=2026-11-22&to=2026-11-24&cursor=page2%3D'));
assert.deepEqual(visible(paged), ['v2', 'v3']);
paged.stop();
// Message card: one status row; the receipt time is shown only when it differs from the sending time.
const sent = at(11, 23, 10);
const plain = {...row(5, sent), received_at: new Date(new Date(sent).valueOf() + 20000).toISOString()};
const late = {...row(6, sent), received_at: new Date(new Date(sent).valueOf() + 600000).toISOString(),
  version_state: {...state, disposition: 'processed', disposition_basis: 'resolved_positions'}};
const noReceipt = row(7, sent);
const cardApi = async path => {
  if (path === '/chats?refresh=force') return {items: [{id: 'chat', name: 'Источник'}]};
  if (path.startsWith('/chats/chat/messages')) return {items: [plain, late, noReceipt]};
  return {items: []};
};
const cards = createFeed({api: cardApi, onTask: () => {}, notify: () => {}, initialDay: 'all'});
await cards.load('chat');
const card = id => find(cards.element, n => n.dataset.sourceVersion === id);
const receipt = id => has(card(id), n => typeof n.textContent === 'string' && n.textContent.startsWith('Получено'));
assert.equal(receipt('v5'), false);
assert.equal(receipt('v6'), true);
assert.equal(receipt('v7'), false);
const tone = id => find(card(id), n => n.className === 'status').dataset.tone;
assert.equal(tone('v5'), 'idle');
assert.equal(tone('v6'), 'ok');
assert.equal(find(card('v5'), n => n.className === 'message-info').children[0].className, 'status');
cards.stop();
console.log('feed day filter: default today, shared day, per-chat override, midnight rollover and paging passed');
