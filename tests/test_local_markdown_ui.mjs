import assert from 'node:assert/strict';
import {createApproval} from '../local_analysis/static/approval.mjs';
class Node {
 constructor(tag) { this.tagName=tag; this.children=[]; this.events={}; this.attributes={}; this.textContent=''; }
 append(...items) { this.children.push(...items); }
 replaceChildren(...items) { this.children=items; }
 setAttribute(k,v) { this.attributes[k]=v; }
 addEventListener(k,v) { this.events[k]=v; }
 fire(k) { return this.events[k]?.({target:this,preventDefault(){}}); }
}
globalThis.document={createElement:tag=>new Node(tag)};
globalThis.localStorage={getItem:()=>null,removeItem:()=>{}};
const all=n=>[n,...n.children.flatMap(all)];
const find=(root,p)=>{const n=all(root).find(p); assert.ok(n); return n;};
let updated=false, calls=[];
const api=async (path,opts)=>{
 calls.push({path,opts});
 if(path.endsWith('/markdown-status')) {updated=true; return {schema_version:3};}
 return {schema_version:3,submission:{id:'s',state:'completed',positions:[{position_id:'A',state:'saved',readback:{},reconciliation:{comparison:{status:'match'}},markdown_state:updated?'updated':'not_updated',source_edits:[{message_id:'m',source_version_id:'old',current_source_version_id:'new',edited_at:null,current_text:'Новый текст'}]}]}};
};
const approval=createApproval({api});
await approval.openSubmission({id:'task'},'s');
assert.ok(all(approval.element).some(n=>n.textContent.includes('Исходное сообщение отредактировано')));
const disclosure=find(approval.element,n=>n.tagName==='details' && all(n).some(c=>c.textContent==='Актуальный текст исходника'));
assert.equal(disclosure.open,false);
assert.ok(all(disclosure).some(n=>n.textContent==='Новый текст'));
const form=find(approval.element,n=>n.tagName==='form');
const inputs=all(form).filter(n=>n.tagName==='input');
inputs[0].value='journal entry'; inputs[1].value='manual update'; inputs[2].checked=true;
form.fire('submit');
await new Promise(resolve=>setTimeout(resolve,0));
const post=calls.find(c=>c.path.endsWith('/markdown-status'));
assert.deepEqual(post.opts.body,{action:'confirm_updated',source_ref:'journal entry',reason:'manual update'});
assert.ok(post.opts.key);
assert.ok(all(approval.element).some(n=>n.textContent==='Обновлён оператором'));
approval.stop();
console.log('markdown confirmation and status passed');
