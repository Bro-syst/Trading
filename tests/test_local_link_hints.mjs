import assert from 'node:assert/strict';
import {createEditor} from '../local_analysis/static/editor.mjs';
class Node {
  constructor(tag) { this.tagName=tag; this.children=[]; this.events={}; this.attributes={}; this.className=''; this.textContent=''; this.isConnected=true; }
  append(...items) { this.children.push(...items.filter(x=>typeof x !== 'string')); }
  replaceChildren(...items) { this.children=items; }
  setAttribute(k,v) { this.attributes[k]=v; }
  addEventListener(k,v) { this.events[k]=v; }
  querySelector() { return null; }
  fire(name) { return this.events[name]?.({target:this,preventDefault(){}}); }
}
globalThis.document={createElement:tag=>new Node(tag),addEventListener(){},removeEventListener(){},hidden:false};
const all=n=>[n,...n.children.flatMap(all)];
const task={id:'t',chat_id:'c',revision:'r',message_versions:['s1','s2','s3'],file_versions:['f'],run_id:null,kind:null};
const draft=id=>({position_id:id,revision:'r',status:'needs_review',card:{kind:null,company:{name:id},bank:{},group_items:[],provenance:[]},company_identity:{},raw_claims:[],prior_card_review_required:false});
const hint=(position_id,source_version_id,attachment_version_id,origin)=>({position_id,source_version_id,attachment_version_id,origin,reason:null});
const detail={task,positions:[draft('A'),draft('B')],questions:[],ocr_documents:[],source_changed:true,link_candidates_truncated:true,
 links:[{position_id:'B',source_version_id:'s1',attachment_version_id:'f',decision:'reject',role:'company'}],
 link_candidates:[hint('A','s1',null,'model'),hint('A','s1','f','model'),hint('B','s1','f','unknown'),hint('B','s3',null,'model')]};
const api=async path=>{if(path==='/tasks/t') return detail; if(path==='/product-groups') return {items:[]}; if(path==='/chats/c/messages') return {items:[{id:'m1',source_version_id:'s1',text:'one',attachments:[{version_id:'f',name:'shared.pdf'}]},{id:'m2',source_version_id:'s2',text:'two',attachments:[]},{id:'m3',source_version_id:'s3',text:'three',attachments:[]}]}; throw Error(path);};
const view=createEditor({api,onPrepare(){},notify(){}}); await view.load(task);
let panel=all(view.element).find(n=>n.className==='links-panel');
assert.ok(all(panel).some(n=>n.textContent.includes('только часть подсказок')));
assert.ok(all(panel).some(n=>n.textContent.includes('решения о связях относятся к выбранным версиям')));
const hints=panel=>all(panel).filter(n=>n.className==='link-hint').map(n=>n.textContent);
assert.deepEqual(hints(panel),['Предложение модели · Основание неизвестно · Требует решения оператора','Предложение модели · Основание неизвестно · Требует решения оператора']);
await all(view.element).find(n=>n.tagName==='button' && n.textContent.startsWith('B ·')).fire('click');
panel=all(view.element).find(n=>n.className==='links-panel');
assert.deepEqual(hints(panel),['Кандидат, происхождение неизвестно · Основание неизвестно · Есть решение оператора для этой версии','Предложение модели · Основание неизвестно · Требует решения оператора']);
const shared=all(panel).find(n=>n.className==='link-choice' && all(n).some(x=>x.textContent==='shared.pdf'));
assert.equal(all(shared).find(n=>n.tagName==='input').checked,false);
assert.equal(all(shared).find(n=>n.tagName==='select' && n.attributes['aria-label']==='Состояние невыбранной связи').value,'reject');
view.stop();
