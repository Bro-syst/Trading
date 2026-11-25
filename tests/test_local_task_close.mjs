import assert from 'node:assert/strict';
import {createEditor} from '../local_analysis/static/editor.mjs';

// Closing the open task, and which input counts as the operator's unsaved edit.
class Node {
  constructor(tag) { this.tagName = tag; this.children = []; this.events = {}; this.attributes = {}; this.className = ''; this.textContent = ''; this.isConnected = true; this.value = ''; this.hidden = false; }
  append(...items) { this.children.push(...items.filter(x => typeof x !== 'string')); }
  replaceChildren(...items) { this.children = items; }
  remove() {}
  click() {}
  setAttribute(key, value) { this.attributes[key] = value; }
  getAttribute(key) { return this.attributes[key] ?? null; }
  addEventListener(key, value) { this.events[key] = value; }
  querySelector() { return null; }
  querySelectorAll(selector) { const tags = selector.split(',').map(part => part.trim()); return all(this).filter(node => node !== this && tags.includes(node.tagName)); }
  fire(name) { return this.events[name]?.({target: this, preventDefault() {}}); }
}
globalThis.document = {createElement: tag => new Node(tag), addEventListener() {}, removeEventListener() {}, hidden: false, body: new Node('body')};
const all = node => [node, ...node.children.flatMap(all)];
const find = (root, test) => { const match = all(root).find(test); assert.ok(match, 'expected element'); return match; };

// The task's own outgoing rate fills the empty form field: a prefill, not an edit of the operator.
const makeTask = id => ({id, chat_id: 'c', revision: 'r', message_versions: ['s'], file_versions: [], kind: null, state: 'needs_review', run_id: null, final_rate: '9'});
const card = {kind: 'company', company: {name: 'ООО Тест', inn: '4826139275', kpp: null, ogrn: null}, bank: {bik: '041203602', account: '40702810705710000378', check: 'valid'},
  terms: {source_rate: '7', final_rate: null, subject: null, vat_condition: null, color: null, groups: []}, group_items: [], provenance: [], issues: []};
const position = id => ({position_id: id, revision: 'r', status: 'needs_review', card, company_identity: {}, raw_claims: [], prior_card_review_required: false, client_text: null});
const tasks = {t1: makeTask('t1'), t2: makeTask('t2'), t3: makeTask('t3')};
const api = async path => {
  if (path === '/product-groups') return {items: []};
  const match = path.match(/^\/tasks\/(t\d)(\/history)?$/);
  if (match?.[2]) return {items: [], next_cursor: null};
  if (match) return {task: tasks[match[1]], positions: match[1] === 't3' ? [] : [position('P' + match[1])], questions: [], links: [], ocr_documents: [], ocr_result_revision: null, source_changed: false, source_edits: [], link_candidates: []};
  if (path === '/chats/c/messages') return {items: [{id: 'm', source_version_id: 's', text: 'text', attachments: []}]};
  throw Error(path);
};
const closed = [];
const view = createEditor({api, onPrepare() {}, notify() {}, onClose: task => { closed.push(task.id); }});
const form = () => find(view.element, n => n.tagName === 'form' && n.className === 'card-form');
const select = name => find(form(), n => n.tagName === 'select' && n.name === name);

await view.load(tasks.t1);
// The header always offers to close the task; closing hands the task to the work area.
const close = find(view.element, n => n.tagName === 'button' && n.textContent === 'Закрыть задачу');
await close.fire('click');
assert.deepEqual(closed, ['t1']);
// The controls are icon buttons: the label stays for screen readers, the hint says what happens.
assert.match(close.className, /icon-btn icon-close/);
assert.equal(close.attributes['aria-label'], 'Закрыть задачу');
assert.match(close.title, /состояние задачи не меняется/);
const toggle = find(view.element, n => n.tagName === 'button' && n.className.includes('screen-toggle'));
assert.equal(toggle.attributes['aria-label'], 'Свернуть');
assert.match(toggle.className, /icon-collapse/);
const defer = find(view.element, n => n.tagName === 'button' && n.className.includes('task-defer'));
assert.equal(defer.attributes['aria-label'], 'Отложить задачу');
// The facts of the task are chips; an unset value is marked as empty.
const chips = all(view.element).filter(n => /\bchip\b/.test(n.className));
assert.deepEqual(chips.map(n => n.textContent), ['Тип: не определён', 'Входящая ставка: 7', 'Исходящая ставка: 9']);
assert.deepEqual(chips.map(n => n.className.includes('chip-empty')), [true, false, false]);
// A form filled only from the task parameters is not unsaved work.
assert.equal(find(form(), n => n.tagName === 'input' && n.name === 'terms.final_rate').value, '9', 'the form holds the prefill');
assert.equal(view.hasUnsaved(), false);
assert.equal(view.hasUnsaved({all: true}), false);
// The operator's choice is.
select('request_type').value = 'send_payment'; select('request_type').fire('change');
assert.equal(view.hasUnsaved(), true);
// Back to the value first shown: nothing of the operator's is left to save.
select('request_type').value = 'receive_payment'; select('request_type').fire('change');
assert.equal(view.hasUnsaved(), false);
select('request_type').value = 'send_payment'; select('request_type').fire('change');

// Another task: its own form is clean, the hidden task keeps its edit in this page.
await view.load(tasks.t2);
assert.equal(view.hasUnsaved(), false);
assert.equal(view.hasUnsaved({all: true}), true, 'a reload would lose the edit of the hidden task');
await view.load(tasks.t1);
assert.equal(view.hasUnsaved(), true, 'the edit comes back with the task');
assert.equal(select('request_type').value, 'send_payment');
// A task without a run and without drafts (the question about sending to the model was declined) says so.
const all2 = n => all(n).map(x => x.textContent).join(' | ');
await view.load(tasks.t3);
assert.match(all2(view.element), /Разбор не запущен: выбранное ещё не отправлено в модель/);
await view.load(tasks.t1);
assert.doesNotMatch(all2(view.element), /Разбор не запущен/, 'a task with drafts needs no such note');
view.stop();
console.log('closing the task and unsaved operator edits passed');
