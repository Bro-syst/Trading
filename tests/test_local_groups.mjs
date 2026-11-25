import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {matchGroups, suggestGroups} from '../local_analysis/static/groups.mjs';
import {createEditor} from '../local_analysis/static/editor.mjs';

// The real dictionary, read the way web_core does: the table rows, name and words for suggestion.
const rows = readFileSync(new URL('../ТОВАРНЫЕ-ГРУППЫ.md', import.meta.url), 'utf8').split('\n')
  .filter(line => line.startsWith('| ') && (line.match(/\|/g) || []).length >= 4)
  .map(line => line.split('|').slice(1, -1).map(cell => cell.trim()))
  .filter(cells => cells[0] !== 'Группа' && !/^-+$/.test(cells[0]));
const groups = rows.map(cells => cells[0]);
const keywords = Object.fromEntries(rows.filter(cells => cells[2]).map(cells => [cells[0], cells[2].split(';').map(word => word.trim().toLowerCase().replaceAll('ё', 'е')).filter(Boolean)]));
assert.ok(groups.includes('Стройматериалы') && groups.includes('Древесные материалы') && groups.includes('Упаковка, тара и бумага'));
assert.ok(!groups.includes('Стройматериалы и древесные материалы'), 'the old combined group is gone');

// The operator's example: two groups, general words ("товар", "материалы", "сырье") decide nothing.
const purpose = 'Оплата по договору 990 от 17.06.2026 за: упаковку, услуги по упаковке, товар, материалы, бумагу, Древесные материалы, Материалы из дерева, Целлюлоза, Сырье';
const found = matchGroups(purpose, keywords);
assert.deepEqual(Object.keys(found).sort(), ['Древесные материалы', 'Упаковка, тара и бумага'].sort());
assert.deepEqual(found['Упаковка, тара и бумага'], ['упаковку', 'упаковке', 'бумагу']);
assert.deepEqual(found['Древесные материалы'], ['Древесные', 'дерева', 'Целлюлоза']);
assert.deepEqual(matchGroups('Оплата товара, материалы, сырье, продукция', keywords), {});
// Word beginnings only: "тариф" is not packaging, "стройка" is not a building material.
assert.deepEqual(matchGroups('Оплата по тарифу за услуги, стройка', keywords), {});
assert.deepEqual(matchGroups('поставка тары и щебня', keywords), {'Стройматериалы': ['щебня'], 'Упаковка, тара и бумага': ['тары']});
assert.ok(matchGroups('сухие смеси', keywords)['Стройматериалы'], 'a phrase of consecutive words matches');
assert.ok(!matchGroups('сухие, но не смеси', keywords)['Стройматериалы'], 'the words of a phrase stand together');

// Suggestion: dictionary order, the purpose first, messages only when the purpose names nothing, model claims added.
let suggestion = suggestGroups({purpose: [purpose], messages: ['металлолом'], groups, keywords});
assert.deepEqual(suggestion.map(item => item.group), groups.filter(name => ['Древесные материалы', 'Упаковка, тара и бумага'].includes(name)));
suggestion = suggestGroups({purpose: ['товар'], messages: ['Нужна оплата за металлолом'], groups, keywords});
assert.deepEqual(suggestion.map(item => item.group), ['Металлы и металлолом']);
suggestion = suggestGroups({purpose: [], claims: [{name: 'terms.groups', value: 'Хозтовары и бытовая химия', excerpt: 'реагенты'}, {name: 'terms.groups', value: 'Не из справочника'}], groups, keywords});
assert.deepEqual(suggestion, [{group: 'Хозтовары и бытовая химия', words: [], model: 'реагенты'}]);

// The form: groups are marked for a position without groups and without group decisions, with a note.
class Node {
  constructor(tag) { this.tagName = tag; this.children = []; this.events = {}; this.attributes = {}; this.className = ''; this.textContent = ''; this.isConnected = true; this.value = ''; }
  append(...items) { this.children.push(...items.filter(x => typeof x !== 'string')); }
  replaceChildren(...items) { this.children = items; }
  setAttribute(key, value) { this.attributes[key] = value; }
  getAttribute(key) { return this.attributes[key] ?? null; }
  addEventListener(key, value) { this.events[key] = value; }
  querySelector() { return null; }
  querySelectorAll(selector) { const tags = selector.split(',').map(part => part.trim()); return all(this).filter(node => node !== this && tags.includes(node.tagName)); }
  fire(name) { return this.events[name]?.({target: this, preventDefault() {}}); }
}
globalThis.document = {createElement: tag => new Node(tag), addEventListener() {}, removeEventListener() {}, hidden: false};
const all = node => [node, ...node.children.flatMap(all)];
const find = (root, test) => { const match = all(root).find(test); assert.ok(match, 'expected element'); return match; };

const task = {id: 't', chat_id: 'c', revision: 'r', message_versions: ['s'], file_versions: [], kind: null, state: 'needs_review', run_id: null};
const card = (extra = {}) => ({kind: 'company', company: {name: 'ООО Тест', inn: '4826139275', kpp: '302501001', ogrn: null}, bank: {bik: '041203602', account: '40702810705710000378', check: 'valid'},
  terms: {source_rate: '7.5', final_rate: '7.5', subject: null, payment_purpose: purpose, vat_condition: 'Без НДС', color: 'green', groups: []},
  group_items: [], provenance: [], issues: [], ...extra});
const position = card0 => ({position_id: 'A', revision: 'r', status: 'needs_review', card: card0, company_identity: {}, raw_claims: [], prior_card_review_required: false, client_text: null});
let positions, history, patches = [];
const api = async (path, options = {}) => {
  if (path === '/product-groups') return {items: groups, keywords};
  if (path === '/tasks/t') return {task, positions, questions: [], links: [], ocr_documents: [], ocr_result_revision: null, source_changed: false, source_edits: [], link_candidates: []};
  if (path === '/tasks/t/history') { if (history instanceof Error) throw history; return {items: history, next_cursor: null}; }
  if (path === '/chats/c/messages') return {items: [{id: 'm', source_version_id: 's', text: 'Компания ООО Тест, металлолом', attachments: []}]};
  if (path === '/tasks/t/drafts/A' && options.method === 'PATCH') { patches.push(options.body); return {draft: {position_id: 'A', revision: 'r2'}}; }
  throw Error(path);
};
const open = async () => { const view = createEditor({api, onPrepare() {}, notify() {}}); await view.load(task); return view; };
const form = view => find(view.element, n => n.tagName === 'form' && n.className === 'card-form');
const chipState = view => find(form(view), n => n.className === 'group-chips').children
  .map(label => ({name: label.children[1].textContent, checked: label.children[0].checked, suggested: label.className.includes('suggested')}));

positions = [position(card())]; history = [];
let view = await open();
let state = chipState(view).filter(chip => chip.checked);
assert.deepEqual(state.map(chip => chip.name), groups.filter(name => ['Древесные материалы', 'Упаковка, тара и бумага'].includes(name)));
assert.ok(state.every(chip => chip.suggested));
const note = find(form(view), n => n.className === 'group-note').textContent;
assert.match(note, /Отмечено автоматически: /);
assert.match(note, /Упаковка, тара и бумага \(«упаковку», «упаковке», «бумагу»\)/);
assert.match(note, /Проверьте и сохраните/);
// Saving sends the suggested groups like groups chosen by hand.
await form(view).fire('submit');
assert.equal(patches.length, 1);
assert.deepEqual(patches[0].changes.terms.groups, state.map(chip => chip.name));
assert.equal(patches[0].changes.group_items.length, 2);
view.stop();

// Nothing is marked when the position already has groups, when the operator decided about groups, or when the history is unknown.
positions = [position(card({group_items: [{item_id: 'g', value: 'Хозтовары и бытовая химия'}], terms: {...card().terms, groups: ['Хозтовары и бытовая химия']}}))]; history = [];
view = await open();
assert.deepEqual(chipState(view).filter(chip => chip.checked).map(chip => chip.name), ['Хозтовары и бытовая химия']);
assert.ok(!all(form(view)).some(n => n.className === 'group-note'));
view.stop();
positions = [position(card())];
history = [{task_revision: 'r', decisions: [{position_id: 'A', subject: {type: 'field', field: 'terms.groups', item_id: 'g', outcome: 'clear', value: null}}]}];
view = await open();
assert.deepEqual(chipState(view).filter(chip => chip.checked), []);
view.stop();
history = new Error('history unavailable');
view = await open();
assert.deepEqual(chipState(view).filter(chip => chip.checked), []);
view.stop();

// With no purpose the message of a single request is read.
positions = [position(card({terms: {...card().terms, payment_purpose: null}}))]; history = [];
view = await open();
assert.deepEqual(chipState(view).filter(chip => chip.checked).map(chip => chip.name), ['Металлы и металлолом']);
view.stop();

// The groups come right after the price and terms, not below the rare fields.
positions = [position(card())]; history = [];
view = await open();
const legends = all(form(view)).filter(n => n.tagName === 'legend').map(n => n.textContent);
assert.equal(legends[legends.indexOf('Цена и условия для клиента') + 1], 'Товарные группы', legends.join(' / '));
view.stop();

// A saved position without groups says so in its summary, and "Изменить" opens the chips.
positions = [position(card())]; history = [{task_revision: 'r', decisions: [{position_id: 'A', subject: {field: 'terms.groups'}}]}];
view = await open();
await form(view).fire('submit');
const summaryBox = find(view.element, n => n.className === 'card-summary');
assert.ok(all(summaryBox).some(n => /Товарные группы: не выбраны/.test(n.textContent)));
await find(summaryBox, n => n.tagName === 'button' && n.textContent === 'Изменить').fire('click');
assert.equal(chipState(view).length, groups.length);
view.stop();

// A dictionary that failed to load can be loaded again from the form, without reopening the task.
let failCatalog = true;
const flaky = async (path, options) => {
  if (path === '/product-groups' && failCatalog) throw Error('temporarily unavailable');
  return api(path, options);
};
positions = [position(card())]; history = [];
const flakyNotices = [];
view = createEditor({api: flaky, onPrepare() {}, notify: value => flakyNotices.push(String(value))}); await view.load(task);
const retry = () => find(form(view), n => n.tagName === 'button' && n.textContent === 'Загрузить заново');
assert.ok(all(form(view)).some(n => n.textContent === 'Справочник товарных групп не загрузился.'));
await retry().fire('click');
assert.deepEqual(flakyNotices, ['Справочник товарных групп по-прежнему недоступен']);
failCatalog = false;
await retry().fire('click');
assert.equal(chipState(view).length, groups.length);
view.stop();
console.log('product groups: dictionary words, general words ignored, form suggestion and its limits passed');
