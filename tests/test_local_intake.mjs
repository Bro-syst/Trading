import assert from 'node:assert/strict';
import {createIntake, isManualChat, manualName, sortOutFiles} from '../local_analysis/static/intake.mjs';
import {createFeed} from '../local_analysis/static/feed.mjs';

class Node {
  constructor(tag) {
    this.tagName = tag; this.children = []; this.dataset = {}; this.events = {}; this.attributes = {};
    this.className = ''; this.textContent = ''; this.value = ''; this.hidden = false; this.files = [];
    this.classes = new Set();
    this.classList = {add: name => { this.className += ' ' + name; }, toggle: (name, on) => { on ? this.classes.add(name) : this.classes.delete(name); }};
  }
  append(...items) { this.children.push(...items); }
  replaceChildren(...items) { this.children = items; }
  setAttribute(key, value) { this.attributes[key] = value; }
  addEventListener(name, handler) { this.events[name] = handler; }
  get lastChild() { return this.children.at(-1); }
  click() { this.clicked = true; }
  fire(name, event = {}) { return this.events[name]?.({target: this, preventDefault() { event.prevented = true; }, stopPropagation() { event.stopped = true; }, ...event}); }
}
const documentListeners = {};
globalThis.document = {createElement: tag => new Node(tag), visibilityState: 'visible',
  addEventListener: (name, handler) => { documentListeners[name] = handler; }, removeEventListener: name => { delete documentListeners[name]; }};
const list = node => [node, ...node.children.flatMap(list)];
const find = (root, test) => { const match = list(root).find(test); assert.ok(match, 'expected element'); return match; };
const has = (root, test) => list(root).some(test);
const button = (root, label) => find(root, n => n.tagName === 'button' && n.textContent === label);
const sleep = () => new Promise(resolve => setTimeout(resolve, 20));
const pdf = {name: 'Счёт.pdf', size: 2048, type: 'application/pdf'};
const png = {name: 'image.png', size: 4096, type: 'image/png'};

// Which chats and files the intake accepts.
assert.equal(isManualChat({telegram_chat_id: '-8000000000000000'}), true);
assert.equal(isManualChat({telegram_chat_id: '-8000000000000007'}), true);
assert.equal(isManualChat({telegram_chat_id: '-1001234567890'}), false);
assert.equal(isManualChat({telegram_chat_id: '42'}), false);
assert.equal(isManualChat({telegram_chat_id: 'x'}), false);
assert.equal(isManualChat(null), false);
assert.equal(manualName({name: 'WhatsApp · ООО Ромашка'}), 'ООО Ромашка');
const sorted = sortOutFiles([pdf, {name: 'virus.exe', size: 10, type: ''}, {name: 'empty.pdf', size: 0, type: ''},
  {name: 'huge.pdf', size: 21 * 1024 * 1024, type: ''}, {name: 'photo.JPEG', size: 5, type: ''}, {name: 'clip', size: 5, type: 'image/png'}]);
assert.deepEqual(sorted.accepted.map(f => f.name), ['Счёт.pdf', 'photo.JPEG', 'clip']);
assert.equal(sorted.skipped.length, 3);
assert.match(sorted.skipped[0], /virus\.exe: нужен PDF, PNG или JPEG/);
assert.equal(sortOutFiles([pdf], new Array(20).fill(pdf)).accepted.length, 0);

function build(activeChat, extra = {}) {
  const calls = [], added = [], notices = [], toasts = [];
  const intake = createIntake({
    api: async (path, options = {}) => {
      calls.push({path, ...options});
      if (extra.fail && path === '/manual/messages') throw Object.assign(new Error('Добавьте текст или файл.'), {status: 422});
      if (path === '/manual/uploads') return {schema_version: 3, upload: {upload_id: 'u' + calls.length, name: options.name}};
      return {schema_version: 3, chat: {id: 'new-chat', telegram_chat_id: '-8000000000000001', name: 'Ромашка'}, messages: [{message_id: 'm1'}]};
    },
    notify: value => notices.push(value?.message ?? value), toast: text => toasts.push(text),
    chats: () => [{id: 'wa', name: 'WhatsApp · Ромашка', telegram_chat_id: '-8000000000000000'}, {id: 'tg', name: 'Telegram', telegram_chat_id: '-1001'}],
    active: () => activeChat, onAdded: async result => { added.push(result); },
  });
  return {intake, calls, added, notices, toasts};
}
const field = (intake, label) => find(intake.element, n => n.attributes['aria-label'] === label);

// A drop on a Telegram chat opens the form: the files wait for a chat name.
{
  const {intake, calls, added, toasts} = build({id: 'tg', name: 'Telegram', telegram_chat_id: '-1001'});
  assert.equal(intake.element.hidden, true);
  assert.equal(await intake.take({files: [pdf, png], text: 'Условия'}), true);
  assert.equal(intake.element.hidden, false);
  assert.equal(calls.length, 0);
  assert.equal(list(intake.element).filter(n => n.className === 'intake-file-name').length, 2);
  assert.equal(button(intake.element, 'Добавить в ленту').disabled, true);
  assert.equal(find(intake.element, n => n.className === 'intake-status').textContent, 'Укажите чат WhatsApp и нажмите «Добавить в ленту».');
  assert.deepEqual(list(find(intake.element, n => n.tagName === 'datalist')).filter(n => n.tagName === 'option').map(n => n.value), ['Ромашка']);
  const name = field(intake, 'Название чата WhatsApp');
  name.value = 'Ромашка'; name.fire('input');
  assert.equal(field(intake, 'Текст сообщения').value, 'Условия');
  await button(intake.element, 'Добавить в ленту').fire('click');
  assert.deepEqual(calls.map(c => c.path), ['/manual/uploads', '/manual/uploads', '/manual/messages']);
  assert.equal(calls[0].raw, pdf);
  assert.equal(calls[0].name, 'Счёт.pdf');
  assert.equal(calls[0].validate, false);
  assert.deepEqual(calls[2].body, {chat: {name: 'Ромашка'}, text: 'Условия', author: null, uploads: ['u1', 'u2']});
  assert.ok(calls[2].key);
  assert.equal(added.length, 1);
  assert.equal(intake.element.hidden, true);
  assert.deepEqual(toasts, ['Загрузка файла 1 из 2: Счёт.pdf', 'Загрузка файла 2 из 2: image.png']);
}

// A drop on an open WhatsApp chat goes straight into it, without the form.
{
  const {intake, calls, added} = build({id: 'wa', name: 'WhatsApp · Ромашка', telegram_chat_id: '-8000000000000000'});
  await intake.take({files: [pdf], text: ''});
  assert.equal(intake.element.hidden, true);
  assert.deepEqual(calls.map(c => c.path), ['/manual/uploads', '/manual/messages']);
  assert.deepEqual(calls[1].body, {chat: {id: '-8000000000000000'}, text: null, author: null, uploads: ['u1']});
  assert.equal(added.length, 1);
  await intake.take({files: [], text: 'Привет, вот условия'});
  assert.deepEqual(calls.at(-1).body, {chat: {id: '-8000000000000000'}, text: 'Привет, вот условия', author: null, uploads: []});
  // Unsupported files are reported and never sent.
  const {intake: other, calls: otherCalls, notices} = build({id: 'wa', name: 'WhatsApp · Ромашка', telegram_chat_id: '-8000000000000000'});
  await other.take({files: [{name: 'notes.docx', size: 10, type: ''}], text: ''});
  assert.equal(otherCalls.length, 0);
  assert.match(notices[0], /notes\.docx: нужен PDF, PNG или JPEG/);
}

// A failed save keeps the form and the files, and says why.
{
  const {intake, added} = build(null, {fail: true});
  await intake.take({files: [], text: 'Текст'});
  field(intake, 'Название чата WhatsApp').value = 'Ромашка';
  field(intake, 'Название чата WhatsApp').fire('input');
  await button(intake.element, 'Добавить в ленту').fire('click');
  assert.equal(added.length, 0);
  assert.equal(find(intake.element, n => n.className === 'intake-status').textContent, 'Добавьте текст или файл.');
  assert.equal(intake.element.hidden, false);
  assert.equal(field(intake, 'Текст сообщения').value, 'Текст');
  assert.equal(button(intake.element, 'Добавить в ленту').disabled, false);
}

// Inside the feed: drop and paste reach the intake only where they should.
async function feedScenario(telegramId, name, manualIntake = () => true) {
  const requests = [];
  const rows = [];
  const api = async (path, options = {}) => {
    requests.push(path);
    if (path === '/chats?refresh=force') return {items: [{id: 'chat', name, telegram_chat_id: telegramId}]};
    if (path === '/chats/chat/messages') return {items: rows};
    if (path === '/chats/chat/tasks') return {items: []};
    if (path === '/manual/uploads') return {upload: {upload_id: 'u1'}};
    if (path === '/manual/messages') return {chat: {id: 'chat', telegram_chat_id: telegramId, name: 'Ромашка'}, messages: [{message_id: 'm'}]};
    throw Error(`unexpected ${path}`);
  };
  const navigations = [];
  const feed = createFeed({api, onTask: () => {}, notify: () => {}, onNavigate: id => navigations.push(id), initialDay: 'all', manualIntake});
  await feed.load('chat');
  requests.length = 0;
  return {feed, requests, navigations};
}
{
  const {feed, requests, navigations} = await feedScenario('-8000000000000000', 'WhatsApp · Ромашка');
  assert.ok(has(feed.element, n => n.textContent.startsWith('Чат WhatsApp: сообщения добавлены вручную')));
  const dropped = {prevented: false};
  feed.element.fire('dragenter', {dataTransfer: {types: ['Files']}});
  assert.ok(feed.element.classes.has('dropping'));
  feed.element.fire('drop', {dataTransfer: {types: ['Files'], files: [pdf]}, prevented: false, ...dropped});
  assert.ok(!feed.element.classes.has('dropping'));
  await sleep();
  assert.deepEqual(requests.slice(0, 2), ['/manual/uploads', '/manual/messages']);
  assert.deepEqual(navigations, ['chat']);
  assert.ok(requests.includes('/chats?refresh=force'));
  assert.ok(has(feed.element, n => n.textContent === 'Добавлено сообщений: 1. Чат: Ромашка.'));

  // Text pasted outside any field becomes a message; inside a field it is left alone.
  requests.length = 0;
  const paste = {clipboardData: {files: [], getData: () => 'Вставленный текст'}, target: new Node('body')};
  documentListeners.paste({...paste, target: new Node('TEXTAREA'), preventDefault() { throw Error('must not intercept'); }});
  await sleep();
  assert.equal(requests.length, 0);
  let intercepted = false;
  documentListeners.paste({...paste, preventDefault() { intercepted = true; }});
  await sleep();
  assert.equal(intercepted, true);
  assert.equal(requests[0], '/manual/messages');
  feed.stop();
  assert.equal(documentListeners.paste, undefined);
}
{
  const {feed, requests} = await feedScenario('-1001234567890', 'Telegram chat');
  assert.ok(has(feed.element, n => n.textContent === 'ID чата Telegram: -1001234567890'));
  documentListeners.paste({clipboardData: {files: [], getData: () => 'текст'}, target: new Node('body'), preventDefault() { throw Error('must not intercept'); }});
  await sleep();
  assert.equal(requests.length, 0);
  // Files dropped here still must not open in the browser; they wait in the form for a WhatsApp chat name.
  let prevented = false;
  feed.element.fire('drop', {dataTransfer: {types: ['Files'], files: [pdf]}, preventDefault() { prevented = true; }});
  await sleep();
  assert.equal(prevented, true);
  assert.equal(requests.length, 0);
  assert.equal(find(feed.element, n => n.className === 'intake').hidden, false);
  feed.stop();
}
// WAHA mode has no manual intake: no button, a drop only keeps the browser on the page, paste is not taken.
{
  const {feed, requests} = await feedScenario('-8000000000000000', 'WhatsApp · Ромашка', () => false);
  assert.equal(find(feed.element, n => n.tagName === 'button' && n.className.includes('intake-toggle')).hidden, true);
  let prevented = false;
  feed.element.fire('drop', {dataTransfer: {types: ['Files'], files: [pdf]}, preventDefault() { prevented = true; }});
  await sleep();
  assert.equal(prevented, true);
  assert.equal(requests.length, 0);
  assert.equal(find(feed.element, n => n.className === 'intake').hidden, true);
  documentListeners.paste({clipboardData: {files: [], getData: () => 'текст'}, target: new Node('body'), preventDefault() { throw Error('must not intercept'); }});
  await sleep();
  assert.equal(requests.length, 0);
  feed.stop();
}
console.log('intake: file filtering, form, quick drop and paste, failure handling passed');
