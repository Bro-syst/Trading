import assert from 'node:assert/strict';
import {createApproval} from '../local_analysis/static/approval.mjs';

// A position rejected before anything was written says so and what to do; a saved one does not.
class Node {
  constructor(tag) { this.tagName = tag; this.children = []; this.events = {}; this.attributes = {}; this.textContent = ''; }
  append(...items) { this.children.push(...items); }
  replaceChildren(...items) { this.children = items; }
  setAttribute(k, v) { this.attributes[k] = v; }
  addEventListener(k, v) { this.events[k] = v; }
  fire(k) { return this.events[k]?.({target: this}); }
}
globalThis.document = {createElement: tag => new Node(tag)};
const storage = new Map();
globalThis.localStorage = {setItem: (k, v) => storage.set(k, v), getItem: k => storage.get(k) ?? null, removeItem: k => storage.delete(k)};
const all = n => [n, ...n.children.flatMap(all)];
const text = root => all(root).map(n => n.textContent).join(' | ');
const hash = Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256', new TextEncoder().encode('{}'))), b => b.toString(16).padStart(2, '0')).join('');
const snapshot = {id: 'snapshot', hash: 'hash', task_revision: 'r', target: {label: 'test', target_chat_id: 1},
  positions: [{position_id: 'A', card: {kind: 'company'}, sources: [{local_source_version_id: 'source'}], files: [], enrichment: {company_resolution: {action: 'create'}, dadata_assessment: null}}]};
let state = 'rejected', submissionId = null;
const position = () => ({position_id: 'A', state, server_ids: {offer_id: null, term_ids: [], company_id: null, invoice_id: null}, steps: [], markdown_state: 'not_updated', readback: null, reconciliation: null});
const api = async (path, options) => {
  if (path.endsWith('/prepare')) return {schema_version: 3, snapshot, blocking: [], warnings: []};
  if (path.endsWith('/raw-preview')) return {schema_version: 3, snapshot_id: 'snapshot', snapshot_hash: 'hash', source_version_id: 'source', raw_update_json: '{}', raw_update_sha256: hash};
  if (path === '/submissions') { submissionId = options.body.submission_id; return {schema_version: 3, submission_id: submissionId, state: 'queued'}; }
  if (path.startsWith('/submissions/')) return {schema_version: 3, submission: {id: submissionId, state: 'failed', positions: [position()]}};
  throw Error(path);
};
const approval = createApproval({api, notify() {}});
await approval.open({id: 'task', revision: 'r'}, ['A'], [{source_version_id: 'source', attachments: []}]);
await all(approval.element).find(n => n.textContent === 'Подтвердить и отправить').fire('click');
assert.match(text(approval.element), /На сервер ничего не записано\. Отправьте заявку заново/);
approval.stop();
console.log('a rejected position tells that nothing was written and to send again passed');
