import assert from 'node:assert/strict';
import {createFeed} from '../local_analysis/static/feed.mjs';
class Node {
  constructor(tag) { this.tagName=tag; this.children=[]; this.dataset={}; this.events={}; this.attributes={}; this.className=''; this.textContent=''; this.classList={add:()=>{},toggle:()=>{}}; }
  append(...items) { this.children.push(...items); }
  replaceChildren(...items) { this.children=items; }
  setAttribute(k,v) { this.attributes[k]=v; }
  addEventListener(k,v) { this.events[k]=v; }
  fire(k) { return this.events[k]?.({target:this}); }
}
globalThis.document={createElement:tag=>new Node(tag),visibilityState:'visible'};
const all=n=>[n,...n.children.flatMap(all)];
const find=(root,p)=>{const n=all(root).find(p); assert.ok(n); return n;};
const files=Array.from({length:21},(_,i)=>({id:`f${i}`,version_id:`fv${i}`,name:`${i}.pdf`,received:'saved'}));
const row={id:'m',source_version_id:'v',chat_id:'a',text:'text',attachments:files,version_state:{archive_state:'available',disposition:'unprocessed',work_state:'idle',disposition_basis:null}};
let delayed, calls=[]; const notices=[];
const api=async (path,opts)=>{
  calls.push({path,opts});
  if(path==='/chats?refresh=force') return {items:[{id:'a',name:'A'},{id:'b',name:'B'}]};
  if(path==='/chats/a/messages') return delayed ? await delayed : {items:[row]};
  if(path==='/chats/b/messages') return {items:[]};
  if(path.endsWith('/tasks')) return {items:[]};
  if(path.endsWith('/disposition')) return {};
  throw Error(path);
};
const feed=createFeed({api,onTask:()=>{},notify:m=>notices.push(m),initialDay:'all'});
await feed.load('a');
for(let i=0;i<21;i++) {const c=find(feed.element,n=>n.attributes['aria-label']===`Выбрать файл ${i}.pdf`); c.checked=true; c.fire('change');}
assert.match(notices.at(-1),/20 файлов/);
assert.match(find(feed.element,n=>n.className==='selection-count').textContent,/20 файлов/);
const message=find(feed.element,n=>n.attributes['aria-label']==='Выбрать сообщение'); message.checked=true; message.fire('change');
const mark=find(feed.element,n=>n.tagName==='button'&&n.textContent==='Обработано'); assert.equal(mark.disabled,false); await mark.fire('click');
assert.equal(calls.find(c=>c.path.endsWith('/disposition')).opts.body.action,'mark_processed');
let resolve; delayed=new Promise(r=>{resolve=r;});
const old=feed.refresh();
await Promise.resolve();
await feed.load('b');
resolve({items:[row]}); await old;
assert.equal(all(feed.element).some(n=>n.dataset.sourceVersion==='v'),false);
delayed=null;
await feed.load('a');
row.problems=['source_order_ambiguous'];
await feed.refresh();
const ambiguous=find(feed.element,n=>n.dataset.sourceVersion==='v');
assert.equal(find(ambiguous,n=>n.attributes['aria-label']==='Выбрать сообщение').disabled,true);
assert.match(find(ambiguous,n=>n.className==='warning').textContent,/Порядок версий/);
assert.ok(find(ambiguous,n=>n.tagName==='button' && n.textContent==='Задачи сообщения'));
feed.stop();
console.log('feed limit, manual marking and stale navigation response passed');
