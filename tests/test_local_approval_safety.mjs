import assert from 'node:assert/strict';
import {createApproval} from '../local_analysis/static/approval.mjs';
class Node {
  constructor(tag) { this.tagName=tag; this.children=[]; this.events={}; this.attributes={}; this.textContent=''; }
  append(...items) { this.children.push(...items); }
  replaceChildren(...items) { this.children=items; }
  setAttribute(k,v) { this.attributes[k]=v; }
  addEventListener(k,v) { this.events[k]=v; }
  fire(k) { return this.events[k]?.({target:this}); }
}
globalThis.document={createElement:tag=>new Node(tag)};
const storage=new Map();
globalThis.localStorage={setItem:(k,v)=>storage.set(k,v),getItem:k=>storage.get(k)??null,removeItem:k=>storage.delete(k)};
const all=n=>[n,...n.children.flatMap(all)];
const find=(root,p)=>{const n=all(root).find(p); assert.ok(n); return n;};
const hash=Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',new TextEncoder().encode('{}'))),b=>b.toString(16).padStart(2,'0')).join('');
const snapshot={id:'snapshot',hash:'hash',task_revision:'r',target:{label:'test',target_chat_id:1},positions:[{position_id:'A',card:{kind:'company'},sources:[{local_source_version_id:'source'}],files:[{local_attachment_version_id:'fv',source_version_id:'source',sha256:hash,role:'company',attach:true}]}]};
let calls=[], release; const pending=new Promise(r=>release=r);
const api=async (path,options)=>{
 calls.push({path,options});
 if(path.endsWith('/prepare')) return {schema_version:3,snapshot,blocking:[],warnings:[]};
 if(path.endsWith('/raw-preview')) return {schema_version:3,snapshot_id:'snapshot',snapshot_hash:'hash',source_version_id:'source',raw_update_json:'{}',raw_update_sha256:hash};
 if(path==='/submissions') { if(calls.filter(c=>c.path===path).length===1) throw Error('private path'); return {}; }
 if(path.startsWith('/submissions/by-key/')) { await pending; throw Error('not found'); }
 if(path.startsWith('/submissions/')) return {schema_version:3,submission:{id:JSON.parse([...storage.values()][0]).body.submission_id,state:'unknown',positions:[]}};
 throw Error(path);
};
const notices=[];
const approval=createApproval({api,notify:m=>notices.push(m)});
await approval.open({id:'task',revision:'r'},['A'],[{source_version_id:'source',attachments:[{id:'file',version_id:'fv',name:'test.pdf',received:'saved',sha256:hash}]}]);
const fileLink=find(approval.element,n=>n.textContent===' Открыть оригинал');
assert.equal(fileLink.href,'/local/v1/files/file/preview?version_id=fv');
assert.equal(fileLink.rel,'noopener noreferrer');
// One explicit confirmation: no checkbox, and nothing is sent before the click.
assert.equal(all(approval.element).filter(n=>n.tagName==='input').length,0);
assert.equal(calls.filter(c=>c.path==='/submissions').length,0);
await find(approval.element,n=>n.textContent==='Подтвердить и отправить').fire('click');
assert.ok(!notices.join(' ').includes('private path'));
const first=calls.find(c=>c.path==='/submissions').options;
const retry=find(approval.element,n=>n.textContent==='Продолжить прежнюю запись');
const ongoing=retry.fire('click'); retry.fire('click'); release(); await ongoing;
const posts=calls.filter(c=>c.path==='/submissions'); assert.equal(posts.length,2);
assert.deepEqual(posts[1].options,first);
assert.equal(calls.filter(c=>c.path.startsWith('/submissions/by-key/')).length,1);
approval.stop();
console.log('approval explicit confirmation, safe retry and mutation exclusion passed');
