'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const test = require('node:test');
const vm = require('node:vm');

const appSource=fs.readFileSync('web_static/app.js','utf8');
const source=appSource.split("$('password-toggle').onclick=")[0]+
 appSource.slice(appSource.indexOf('async function loadHistory()'),appSource.indexOf('\nfunction correction('))+
 appSource.slice(appSource.indexOf('async function loadReview()'),appSource.indexOf("\n$('nav-history')"))+
 appSource.slice(appSource.indexOf("$('nav-history').onclick="),appSource.indexOf('async function loadHistory()'));

function fixture() {
 const nodes = new Map();
 const posted = [];
 const requested = [];
 const role = {dataset:{role:'1',enabled:'true'}};
 const visibility={dataset:{visibility:'1',hidden:'true'}};
 const message={dataset:{message:'1'},isConnected:true};
 const root = {
  firstElementChild:null,
  set innerHTML(value){if(value==='')this.firstElementChild=null;},
  querySelectorAll:selector=>({'[data-role]':[role],'[data-visibility]':[visibility]})[selector]||[],
 };
 const get = id => {
  if(id==='modal-root') return root;
  if(!nodes.has(id))nodes.set(id,{hidden:true,innerHTML:'',textContent:'',querySelectorAll:()=>[],
   classList:{add(){},remove(){}},setAttribute(){},removeAttribute(){}});
  return nodes.get(id);
 };
 get('date').value='2026-11-19';
 get('queue').querySelectorAll=selector=>selector==='[data-message]'?[message]:[];
 let writeGate;
 let queueGate;
 let messageGate;
 let fail = false, expired = false, chats=[{id:1,name:'Local <chat>',platform:'telegram',recipient:false,hidden:false}];
 const context=vm.createContext({
  URLSearchParams,
  document:{getElementById:get},
  fetch:async (path, options)=>{
   if(expired)return {ok:false,status:401,json:async()=>({error:'Требуется вход'})};
   if(options.method==='POST'){
    posted.push([path, JSON.parse(options.body)]);
    if(writeGate)await writeGate;
    chats = [{...chats[0],recipient:true}];
    return {ok:true,json:async()=>({chat_id:1,recipient:true})};
   }
   requested.push(path);
   if(fail)throw new Error('offline');
   if(path.startsWith('/api/tasks?')){
    if(queueGate)await queueGate;
    return {ok:true,json:async()=>({tasks:[{id:1,term_id:1,company:'Ready company',status:'pending'}],coverage:'Проверена история.'})};
   }
   if(path.startsWith('/api/search?'))return {ok:true,json:async()=>({results:[]})};
   if(path.startsWith('/api/chats?'))return {ok:true,json:async()=>({chats:chats.map(chat=>({...chat,recipient:true})),past_dates:[]})};
   if(path==='/api/messages/1'){
    if(messageGate)await messageGate;
    return {ok:true,json:async()=>({chat:'Origin',text:'Original message'})};
   }
   if(path==='/api/history')return {ok:true,json:async()=>({sends:[{
    id:3,block_id:2,term_id:1,actual_text:'<Original text>',recorded_at:'2026-11-19',
    corrections:[{recorded_at:'2026-11-20',cancels:1,reason:'Wrong mark'}],
   }]})};
   if(path==='/api/review')return {ok:true,json:async()=>({
    documents:[{name:'Pending document',status:'unverified'}],
    document_issues:[{name:'Missing document',reasons:['file_unavailable']}],
   })};
   return {ok:true,json:async()=>({chats})};
  },
 });
 vm.runInContext(source+`
 globalThis.screen={state,enter,loadChats,openChat,setSessionMode,loadHistory,loadReview};
 modal=()=>{
  $('modal-root').firstElementChild={};
  return ()=>{$('modal-root').firstElementChild=null;};
 };
 restoreCardDrafts=()=>{throw new Error('unexpected SQLite draft load');};
 `,context);
 const {state,enter,loadChats,openChat,setSessionMode,loadHistory,loadReview}=context.screen;
 state.chatMode=true;
 state.csrf='csrf';
 return {
  state,enter,loadChats,openChat,setSessionMode,loadHistory,loadReview,get,posted,requested,role,visibility,message,
  expire:()=>{expired=true;},goOffline:()=>{fail=true;},goOnline:()=>{fail=false;},
  pauseWrite:()=>{let resume;writeGate=new Promise(resolve=>{resume=resolve;});return resume;},
  pauseQueue:()=>{let resume;queueGate=new Promise(resolve=>{resume=resolve;});return resume;},
  pauseMessage:()=>{let resume;messageGate=new Promise(resolve=>{resume=resolve;});return resume;},
 };
}

test('PostgreSQL login opens only the chat directory and reusable controls',async()=>{
 const f=fixture();
 await f.enter();
 assert.deepEqual(f.requested,['/api/chat-directory']);
 for(const view of ['workspace-heading','workspace-context','workspace-nav','search-view','review-view','history-view','queue']){
  assert.equal(f.get(view).hidden,true,view);
 }
 assert.equal(f.get('chats-view').hidden,false);
 assert.match(f.get('overview').innerHTML,/Local &lt;chat&gt;/);
 assert.doesNotMatch(f.get('overview').innerHTML,/data-chat=|ожидают/);
 f.get('manage-chats').onclick();
 assert.ok(f.get('modal-root').firstElementChild);
 await f.role.onclick();
 assert.deepEqual(f.posted,[['/api/recipient',{chat_id:1,enabled:true,reason:'Решение пользователя в локальном интерфейсе'}]]);
 assert.deepEqual(f.requested,['/api/chat-directory','/api/chat-directory']);
 assert.equal(f.state.chats[0].recipient,true);
 assert.ok(f.get('modal-root').firstElementChild);
});

test('PostgreSQL queue presents recipient tasks with preparation controls disabled until supported',async()=>{
 const f=fixture();
 f.setSessionMode({mode:'postgres-chats',offer_search:true,offer_queue:true});
 await f.loadChats();
 assert.match(f.get('overview').innerHTML,/data-chat="1"/);
 await f.openChat(1);
 assert.equal(f.get('queue').hidden,false);
 assert.match(f.get('queue').innerHTML,/Ready company/);
 assert.match(f.get('queue').innerHTML,/Доступные · 1/);
 assert.doesNotMatch(f.get('queue').innerHTML,/id="prepare"|data-select=/);
 assert.deepEqual(f.requested,['/api/chats?date=2026-11-19','/api/tasks?date=2026-11-19&chat_id=1','/api/search?date=2026-11-19']);

 const release=f.pauseQueue();
 const oldRequest=f.openChat(1);
 await f.loadChats();
 release();
 await oldRequest;
 assert.equal(f.get('queue').hidden,true);
 assert.equal(f.requested.filter(path=>path.startsWith('/api/search?')).length,1);
});

test('PostgreSQL opens the source from the queue and ignores the result after leaving the queue',async()=>{
 const f=fixture();
 f.setSessionMode({mode:'postgres-chats',offer_search:true,offer_queue:true});
 f.get('chats-view').hidden=false;
 await f.loadChats();
 await f.openChat(1);
 await f.message.onclick();
 assert.ok(f.get('modal-root').firstElementChild);
 f.get('modal-root').firstElementChild=null;
 const release=f.pauseMessage();
 const request=f.message.onclick();
 await f.loadChats();
 release();
 await request;
 assert.equal(f.get('modal-root').firstElementChild,null);
});

test('PostgreSQL history displays factual sends and corrections before write capabilities are enabled',async()=>{
 const f=fixture();
 f.setSessionMode({mode:'postgres-chats',offer_history:true});
 await f.enter();
 assert.equal(f.get('nav-history').hidden,false);
 f.get('history-view').hidden=false;
 await f.loadHistory();
 const rendered=f.get('history-results').innerHTML;
 assert.match(rendered,/Запись отправки № 3/);
 assert.match(rendered,/&lt;Original text&gt;/);
 assert.match(rendered,/Отметка отменена.*Wrong mark/);
 assert.doesNotMatch(rendered,/data-repeat|data-correction/);
});

test('Entering PostgreSQL history invalidates a queue request and outstanding search generations',async()=>{
 const f=fixture();
 f.setSessionMode({mode:'postgres-chats',offer_search:true,offer_queue:true,offer_history:true});
 f.get('chats-view').hidden=false;
 await f.loadChats();
 const resume=f.pauseQueue();
 const oldQueue=f.openChat(1);
 const searchGeneration=f.state.searchRequest, sourceGeneration=f.state.sourceRequest;
 await f.get('nav-history').onclick();
 resume();
 await oldQueue;
 assert.match(f.get('history-results').innerHTML,/Запись отправки № 3/);
 assert.equal(f.get('chats-view').hidden,true);
 assert.equal(f.state.searchRequest,searchGeneration+1);
 assert.equal(f.state.sourceRequest,sourceGeneration+1);
 assert.equal(f.requested.some(path=>path.startsWith('/api/search?')),false);
});

test('PostgreSQL review presents pending documents and unresolved file issues',async()=>{
 const f=fixture();
 f.setSessionMode({mode:'postgres-chats',offer_review:true});
 await f.enter();
 assert.equal(f.get('nav-review').hidden,false);
 f.get('review-view').hidden=false;
 await f.loadReview();
 const rendered=f.get('review-results').innerHTML;
 assert.match(rendered,/Pending document/);
 assert.match(rendered,/Missing document/);
 assert.match(rendered,/Файл недоступен/);
});

test('Failed refresh after a confirmed write closes the dialog and leaves a retry',async()=>{
 const f=fixture();
 await f.enter();
 f.get('manage-chats').onclick();
 f.goOffline();
 await f.role.onclick();
 assert.equal(f.posted.length,1);
 assert.equal(f.get('modal-root').firstElementChild,null);
 assert.equal(f.state.chats.length,0);
 assert.match(f.get('notice').textContent,/Нет связи/);
 assert.doesNotMatch(f.get('overview').innerHTML,/id="manage-chats"/);
 f.goOnline();
 await f.get('refresh-chats').onclick();
 assert.equal(f.state.chats[0].recipient,true);
 assert.match(f.get('overview').innerHTML,/id="manage-chats"/);
});

test('Expired PostgreSQL session closes the dialog and clears the catalog',async()=>{
 const f=fixture();
 await f.enter();
 f.get('manage-chats').onclick();
 f.expire();
 await f.role.onclick();
 assert.equal(f.state.csrf,'');
 assert.equal(f.state.chats.length,0);
 assert.equal(f.get('modal-root').firstElementChild,null);
 assert.equal(f.get('overview').innerHTML,'');
 assert.equal(f.get('app-view').hidden,true);
 assert.equal(f.get('logout').hidden,true);
 assert.equal(f.get('login-view').hidden,false);
 assert.match(f.get('notice').textContent,/Сессия истекла/);
});

test('A pending chat mutation blocks others and refreshes after manual close',async()=>{
 const f=fixture();
 await f.enter();
 f.get('manage-chats').onclick();
 const resume=f.pauseWrite();
 const saving=f.role.onclick();
 assert.equal(f.role.disabled,true);
 assert.equal(f.visibility.disabled,true);
 assert.equal(f.get('create-chat').disabled,true);
 await f.visibility.onclick();
 assert.deepEqual(f.posted.map(([path])=>path),['/api/recipient']);
 f.get('role-close').onclick();
 f.get('manage-chats').onclick();
 assert.equal(f.get('modal-root').firstElementChild,null);
 resume();
 await saving;
 assert.equal(f.get('modal-root').firstElementChild,null);
 assert.equal(f.state.chats[0].recipient,true);
 f.get('manage-chats').onclick();
 assert.ok(f.get('modal-root').firstElementChild);
 assert.equal(f.visibility.disabled,false);
});
