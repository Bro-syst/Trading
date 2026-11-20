'use strict';
const assert = require('node:assert/strict');
const { webcrypto } = require('node:crypto');
const fs = require('node:fs');
const test = require('node:test');
const vm = require('node:vm');

const script = fs.readFileSync('web_static/app.js','utf8').split("document.addEventListener('click'")[0];

function fixture({edit=false, storage=new Map(), csrf='token', authenticated=true, lifecycle=false, preview=false}={}) {
 const requested = [];
 const nodes = new Map();
 const dialogs = [];
 const gates = new Map();
 const message = {dataset:{message:'4'},isConnected:true};
 const writes = [], lifecycleWrites = [];
 let lifecycleResult={term_id:1,active:false};
 let writeResult = {status:409, data:{error:'конфликт'}};
 const control = (name, value='') => ({dataset:name?{clientField:name}:{},value,disabled:false,hidden:false,
     isConnected:true,matches:selector=>selector==='[data-card-save]'&&!name});
 const fields=[control('subject','Детали'),control('final_rate'),control('delivery','__unchanged')];
 const vat=control(), withdraw=control(), save=control(), refresh=control(), status=control(), error=control();
 const controls={'[data-vat-select]':vat,'[data-card-save]':save,'[data-card-refresh]':refresh,
                 '[data-card-status]':status,'[data-card-error]':error};
 const editor={dataset:{cardEdit:'1'},isConnected:true,querySelector:key=>key==='[data-offer-withdraw]'&&lifecycle?withdraw:controls[key]||null,
   querySelectorAll:key=>key==='[data-client-field]'?fields:key.includes(', ')?[...fields,vat,save]:[],
 };
 const get = id => {
  if(!nodes.has(id))nodes.set(id,{hidden:true,value:'',innerHTML:'',textContent:'',
    addEventListener(type,fn){if(type==='click')this.onclick=fn;},setAttribute(){},removeAttribute(){},classList:{add(){},remove(){},contains(){return false;}},
    querySelectorAll(selector){if(id!=='search-results')return [];return selector==='[data-message]'?[message]:selector==='[data-card-edit]'&&edit?[editor]:[];},click(){return this.onclick?.();}});
  return nodes.get(id);
 };
 get('search-type').value='all';
 let card={term_id:1,version:'old-version',company:'Тест <компания>',message_id:4,date:'2026-11-19',terms:{category:'Детали'},
             public_text:{preview:'Условия <по заявке>'},documents:[{id:5,intact:true,name:'Закрытый файл'},
              {id:6,intact:true,share_url:'https://public.example/public/documents/token',name:'Открытый файл'}]};
 const context=vm.createContext({
  URLSearchParams,TextEncoder,crypto:webcrypto,window:{confirm:()=>true},
  sessionStorage:{getItem:key=>storage.get(key)||null,setItem:(key,value)=>storage.set(key,value),
                  removeItem:key=>storage.delete(key)},
  document:{getElementById:get,querySelectorAll:key=>edit&&key==='[data-card-edit]'?[editor]:[]},
  fetch:async (path, options)=>{
   requested.push([path,options.method||'GET']);
   const key=path.split('?')[0];
   if(key==='/api/terms/1/lifecycle')lifecycleWrites.push(JSON.parse(options.body));
   const gate=gates.get(key);
   if(gate){
    gates.delete(key);
    gate.begin();
    await gate.promise;
   }
   if(key==='/api/terms/1/lifecycle'){
    return {ok:true,status:200,json:async()=>lifecycleResult};
   }
   if(key==='/api/terms/1/card'){
    writes.push(JSON.parse(options.body));
    return {ok:writeResult.status===200,status:writeResult.status,json:async()=>writeResult.data};
   }
   const values={
    '/api/session':{authenticated,csrf:authenticated?csrf:null,mode:'postgres-chats',offer_search:true,offer_common_preview:preview,offer_edit:edit,offer_lifecycle:lifecycle},
    '/api/product-groups':{groups:['Тест']},'/api/vat-options':{values:['не указан','НДС 10%']},
    '/api/sources':{sources:[{id:2,name:'Тестовый чат',count:1,platform:'telegram'}]},
    '/api/search':{results:[card]},'/api/common-preview':{text:'Текст для клиента',term_ids:[1]},'/api/chat-directory':{chats:[]},
    '/api/logout':{authenticated:false},
    '/api/messages/4':{chat:'Чат',platform:'telegram',date:'2026-11-19',text:'Исходник'},
   };
   assert.ok(values[key],path);
   return {ok:true,json:async()=>values[key]};
  },
 });
 vm.runInContext(script+'\nglobalThis.screen={state,boot,search};',context);
 if(!edit)vm.runInContext('restoreCardDrafts=()=>{throw new Error("Unexpected draft read");};',context);
 context.recordDialog=(...args)=>dialogs.push(args);
 vm.runInContext("modal=recordDialog;", context);
 function pause(key){
  let finish, fail, begin;
  const promise=new Promise((resolve,reject)=>{finish=resolve;fail=reject;});
  const started=new Promise(resolve=>{begin=resolve;});
  gates.set(key,{promise,begin});
  return {started,finish,fail:()=>fail(new Error('late failure'))};
 }
 return {context,get,requested,dialogs,message,pause,fields,vat,save,refresh,error,writes,storage,withdraw,lifecycleWrites,
         setLifecycleResult:result=>{lifecycleResult=result;},
         replaceCard:changes=>{card={...card,...changes};},setWriteResult:result=>{writeResult=result;}};
}

test('PostgreSQL search loads the shared read-only cards and can switch to the chat directory', async () => {
 const {context,get,requested}=fixture();
 await context.screen.boot();
 assert.equal(context.screen.state.offerSearch,true);
 assert.deepEqual(requested.map(([path,method])=>[path.split('?')[0],method]),[
  ['/api/session','GET'],['/api/product-groups','GET'],['/api/vat-options','GET'],['/api/sources','GET'],['/api/search','GET'],
 ]);
 for(const id of ['workspace-heading','workspace-nav','search-view'])assert.equal(get(id).hidden,false,id);
 for(const id of ['nav-history','nav-review','create-offer','withdrawn-offers','chats-view'])assert.equal(get(id).hidden,true,id);
 const html=get('search-results').innerHTML;
 assert.match(html,/Тест &lt;компания&gt;/);
 assert.match(html,/readonly aria-label="Текст для клиента"/);
 assert.match(html,/Условия &lt;по заявке&gt;/);
 assert.match(html,/data-message="4"/);
 assert.match(html,/Закрытый файл/);
 assert.match(html,/href="https:\/\/public\.example\/public\/documents\/token"/);
 assert.doesNotMatch(html,/source-select-all|data-source-select|source-common-preview|source-to-recipient|data-card-edit|data-card-save|data-public-text|data-file-share|data-file-upload|href="\/api\/documents/);

 get('date').value='2026-11-20';
 get('source-filter').value='2';
 await get('date').onchange();
 const [search]=requested.at(-1);
 assert.match(search,/date=2026-11-20/);
 assert.match(search,/source_chat_id=2/);
 await get('nav-chats').onclick();
 assert.equal(get('search-view').hidden,true);
 assert.equal(get('chats-view').hidden,false);
 assert.deepEqual(requested.at(-1),['/api/chat-directory','GET']);
 await get('logout').onclick();
 assert.equal(get('search-results').innerHTML,'');
 assert.equal(context.screen.state.searchResults,null);
 assert.equal(get('login-view').hidden,false);
});

test('Leaving PostgreSQL search invalidates delayed sources and search responses', async () => {
 const {context,get,requested,pause}=fixture();
 await context.screen.boot();
 const sources=pause('/api/sources');
 const refresh=get('refresh-sources').onclick();
 await get('nav-chats').onclick();
 const count=requested.length;
 sources.finish();
 await refresh;
 assert.equal(requested.length,count,'stale source metadata did not start a search');

 const search=pause('/api/search');
 const navigate=get('nav-search').onclick();
 await search.started;
 assert.equal(requested.at(-1)[0].split('?')[0],'/api/search');
 await get('nav-chats').onclick();
 search.finish();
 await navigate;
 assert.equal(context.screen.state.searchResults,null);
 assert.equal(get('notice').textContent,'');
});

test('Late PostgreSQL source dialog success and errors do not cross views, dates, or disconnected cards', async () => {
 const {context,get,dialogs,message,pause}=fixture();
 await context.screen.boot();
 await message.onclick();
 assert.equal(dialogs.length,1);
 const source=pause('/api/messages/4');
 const open=message.onclick();
 await get('nav-chats').onclick();
 source.finish();
 await open;
 assert.equal(dialogs.length,1);

 await get('nav-search').onclick();
 const wrongDate=pause('/api/messages/4');
 const reject=message.onclick();
 get('date').value='2026-11-20';
 await get('date').onchange();
 wrongDate.fail();
 await reject;
 assert.equal(get('notice').textContent,'');

 const detached=pause('/api/messages/4');
 const outdated=message.onclick();
 message.isConnected=false;
 detached.finish();
 await outdated;
 assert.equal(dialogs.length,1);
});

test('PostgreSQL editor persists only the enabled four fields through conflict, reload, and explicit retry', async () => {
 const page=fixture({edit:true});
 const {context,get,fields,vat,save,refresh,error,writes,storage}=page;
 await context.screen.boot();
 get('date').value='2026-11-19';
 await get('date').onchange();
 const html=get('search-results').innerHTML;
 assert.match(html,/data-client-field="subject".*data-client-field="final_rate".*data-client-field="delivery"/);
 assert.match(html,/data-vat-select/);
 assert.match(html,/data-card-save="1" disabled/);
 assert.doesNotMatch(html,/data-client-field="(?:bik|account)"|data-offer-withdraw|data-company-field|data-comment-text|data-invoice-field|data-source-rate|data-markup|data-review|data-file-upload|data-file-share|data-source-select/);
 for(const [field,value] of [[fields[0],'  Запчасти  '],[fields[1],'15,5'],[fields[2],'Через день']]){
  field.value=value;field.oninput();
 }
 vat.value='НДС 10%';vat.onchange({target:vat});
 assert.equal(save.disabled,false);
 await save.onclick();
 assert.equal(writes.length,1);
 assert.deepEqual(writes[0],{date:'2026-11-19',version:'old-version',public_revision:null,comment_revision:null,review_revision:null,
  changes:{client_fields:{subject:'Запчасти',final_rate:'15,5',delivery:'Через день'},vat_condition:'НДС 10%'}});
 assert.equal(save.disabled,true);
 assert.equal(refresh.hidden,false);
 assert.match(error.textContent,/конфликт/);
 assert.equal(storage.has('trading-card-drafts'),false);
 assert.equal(storage.has('trading-pg-card-drafts'),true);
 await save.onclick();
 assert.equal(writes.length,1,'blocked save did not retry');

 const reload=fixture({edit:true,storage});
 reload.replaceCard({version:'new-version',client_fields:{subject:'Условия сервера',delivery:'Следующий день'}});
 await reload.context.screen.boot();
 assert.match(reload.get('search-results').innerHTML,/value="  Запчасти  "/);
 assert.match(reload.get('search-results').innerHTML,/data-card-save="1" disabled/);
 await reload.refresh.onclick();
 assert.match(reload.get('search-results').innerHTML,/назначение — Условия сервера/);
 assert.match(reload.get('search-results').innerHTML,/выдача — Следующий день/);
 assert.doesNotMatch(reload.get('search-results').innerHTML,/data-card-save="1" disabled/);
 reload.setWriteResult({status:200,data:{item:{term_id:1,version:'saved-version'}}});
 await reload.save.onclick();
 assert.deepEqual(reload.writes,[{...writes[0],version:'new-version'}]);
 assert.equal(storage.has('trading-pg-card-drafts'),false);
 assert.match(reload.get('notice').textContent,/Изменения карточки сохранены/);
});

test('PostgreSQL delayed save completion and refresh failure stay out of other views',async()=>{
 const page=fixture({edit:true});
 await page.context.screen.boot();
 page.get('date').value='2026-11-19';
 await page.get('date').onchange();
 page.setWriteResult({status:200,data:{item:{term_id:1,version:'saved-version'}}});
 const change=value=>{page.fields[0].value=value;page.fields[0].oninput();};
 change('Редакция при переходе');
 const gate=page.pause('/api/terms/1/card');
 const pending=page.save.onclick();
 await gate.started;
 await page.get('nav-chats').onclick();
 const chatRequests=page.requested.length;
 gate.finish();
 await pending;
 assert.equal(page.requested.length,chatRequests,'save completion did not reload hidden search');
 assert.equal(page.get('notice').textContent,'');
 assert.equal(page.storage.has('trading-pg-card-drafts'),false);

 await page.get('nav-search').onclick();
 change('Редакция с обрывом refresh');
 const refresh=page.pause('/api/search');
 const saving=page.save.onclick();
 await refresh.started;
 await page.get('nav-chats').onclick();
 refresh.fail();
 await saving;
 assert.equal(page.get('notice').textContent,'');
});

test('PostgreSQL logout cancels UI effects of a pending save, and unauthenticated boot discards only PG drafts',async()=>{
 const page=fixture({edit:true});
 await page.context.screen.boot();
 page.fields[0].value='Несохранённое';page.fields[0].oninput();
 const gate=page.pause('/api/terms/1/card');
 const pending=page.save.onclick();
 await gate.started;
 await page.get('logout').onclick();
 gate.finish();
 await pending;
 assert.equal(page.context.screen.state.cardSaved.size,0);
 assert.equal(page.context.screen.state.cardConflicts.size,0);
 assert.equal(page.context.screen.state.cardSaving.size,0);
 assert.equal(page.get('search-results').innerHTML,'');
 assert.equal(page.storage.has('trading-pg-card-drafts'),false);

 const storage=new Map([['trading-pg-card-drafts','saved'],['trading-card-drafts','legacy']]);
 const unauthenticated=fixture({edit:true,storage,authenticated:false});
 await unauthenticated.context.screen.boot();
 assert.equal(unauthenticated.get('login-view').hidden,false);
 assert.equal(storage.has('trading-pg-card-drafts'),false);
 assert.equal(storage.get('trading-card-drafts'),'legacy');
});


function fullEditorFixture({enabled=true, publicText=false, lifecycle=false}={}) {
 const contextNodes=new Map();
 const requests=[], writes=[], textWrites=[], reopenWrites=[];
 const reopen={dataset:{reopen:'5'}};
 let reopenResult, withdrawnGate;
 const publicButton={dataset:{publicText:'1'}};
 let saveText;
 let modalOpen=false, modalHTML='', createResults=[], directoryGate;
 const subgroup={value:'Детали'};
 const dialog={querySelector:()=>({}),querySelectorAll:selector=>selector==='[data-reopen]'?[reopen]:[subgroup]};
 const backdrop={};
 const get=id=>{
  if(!contextNodes.has(id))contextNodes.set(id,{hidden:true,value:'',textContent:'',innerHTML:'',
    setAttribute(){},removeAttribute(){},classList:{add(){},remove(){},contains(){return false;}},querySelectorAll(){return [];}});
  return contextNodes.get(id);
 };
 get('modal-root').querySelector=selector=>modalOpen?(selector==='.modal'?dialog:backdrop):null;
 get('search-results').querySelectorAll=selector=>publicText&&selector==='[data-public-text]'?[publicButton]:[];
 get('search-type').value='all';
 let item={term_id:1,date:'2026-11-19',version:'current',company:'Компания',offer_type:'invoice',
             invoice:{id:1,number:'A'},public_text:{preview:'Условия',text:'Исходный текст',revision:3},message_id:7};
 const context=vm.createContext({
  URLSearchParams,TextEncoder,crypto:webcrypto,
  document:{getElementById:get,querySelectorAll:()=>[]},
  fetch:async(path,options)=>{
   const [route]=path.split('?');
   requests.push([route,options.method||'GET']);
   if(route==='/api/offers/create'){
    writes.push(JSON.parse(options.body));
    const outcome=createResults.shift();
    assert.ok(outcome,'Expected a mocked create response');
    return await outcome();
   }
   if(route==='/api/terms/1/public-text'){
    const payload=JSON.parse(options.body);
    textWrites.push(payload);
    return await saveText(payload);
   }
   if(route==='/api/terms/5/lifecycle'){
    reopenWrites.push(JSON.parse(options.body));
    return await reopenResult();
   }
   if(route==='/api/withdrawn'&&withdrawnGate){
    const gate=withdrawnGate;
    withdrawnGate=undefined;
    gate.begin();
    await gate.promise;
   }
   if(route==='/api/chat-directory'&&directoryGate){
    const gate=directoryGate;
    directoryGate=undefined;
    gate.begin();
    await gate.promise;
   }
   const payloads={
    '/api/session':{mode:'postgres-chats',authenticated:true,csrf:'session',offer_search:true,
                    offer_edit:true,offer_full_edit:enabled,offer_create:enabled,offer_public_text:publicText,offer_lifecycle:lifecycle},
    '/api/product-groups':{groups:['Детали']},'/api/vat-options':{values:['не указан','НДС 10%']},
    '/api/sources':{sources:[]},'/api/search':{results:[item]},'/api/logout':{authenticated:false},
    '/api/withdrawn':{items:[{term_id:5,company:'Снятая',version:'withdrawn-1',reopenable:true},
                             {term_id:6,company:'Заменённая',version:'withdrawn-2',reopenable:false}]},
    '/api/chat-directory':{chats:[{id:2,name:'Пустой источник',platform:'telegram'},
                                 {id:3,name:'Скрытый чат',hidden:true}]},
    '/api/companies':{companies:[{id:4,name:'Существующая компания',inn:'7707083893'}]},
   };
   assert.ok(payloads[route],route);
   return {ok:true,json:async()=>payloads[route]};
  },
 });
 context.openModal=(_title,body)=>{
  modalOpen=true;modalHTML=body;
  return ()=>{modalOpen=false;};
 };
 vm.runInContext(script+'\nmodal=openModal;globalThis.screen={state,boot};',context);
 const setResults=(...results)=>{createResults=results;};
 async function openForm(){
  await get('create-offer').onclick();
  get('new-source').value='2';
  get('new-type').value='invoice';
  get('new-type').onchange();
  get('new-vat').value='НДС 10%';
  get('new-company').value='Существующая';
  await get('new-find-company').onclick();
  get('new-existing-company').value='4';
  get('new-existing-company').onchange();
  get('new-invoice-number').value='B-02';
  get('new-invoice-amount').value='12,50';
  get('new-bik').value='044525225';
  get('new-account').value='40702810200044525225';
 }
 const submit=()=>get('new-offer-form').onsubmit({preventDefault(){}});
 const created=()=>({ok:true,status:200,json:async()=>({term_id:2,item:{term_id:2,version:'created'}})});
 function delay(){
  let finish, begin;
  const request=new Promise(resolve=>{finish=(result=created())=>resolve(result);});
  const started=new Promise(resolve=>{begin=resolve;});
  setResults(()=>{begin();return request;});
  return {finish,started};
 }
 function delayDirectory(){
  let finish, begin;
  const promise=new Promise(resolve=>{finish=resolve;});
  const started=new Promise(resolve=>{begin=resolve;});
  directoryGate={begin,promise};
  return {finish,started};
 }
 return {context,get,requests,writes,setResults,openForm,submit,created,delay,delayDirectory,
         getModalHTML:()=>modalHTML,publicButton,textWrites,reopen,reopenWrites,
         setReopenResult:response=>{reopenResult=response;},
         deferWithdrawn:()=>{
          let begin,finish;
          const promise=new Promise(resolve=>{finish=resolve;});
          const started=new Promise(resolve=>{begin=resolve;});
          withdrawnGate={begin,promise};
          return {started,finish};
         },
         setTextResult:response=>{saveText=response;},
         replaceCard:changes=>{item={...item,...changes};}};
}

test('Full PostgreSQL capability exposes existing editable sections and manual creation uses available chat sources',async()=>{
 const disabled=fullEditorFixture({enabled:false});
 await disabled.context.screen.boot();
 assert.equal(disabled.get('create-offer').hidden,true);
 await disabled.get('create-offer').onclick();
 assert.ok(!disabled.requests.some(([path])=>path==='/api/chat-directory'));

 const page=fullEditorFixture();
 await page.context.screen.boot();
 assert.equal(page.get('create-offer').hidden,false);
 const card=page.get('search-results').innerHTML;
 for(const marker of ['data-offer-type','data-company-vat','data-company-field','data-invoice-field',
                       'data-source-rate','data-markup','data-client-field="bik"','data-client-field="account"',
                       'data-review','data-comment-text','data-classification-editor','data-vat-select','data-card-save']){
  assert.ok(card.includes(marker),marker);
 }
 assert.doesNotMatch(card,/data-offer-withdraw|data-public-text|data-source-select|data-file-upload|data-file-share/);

 await page.openForm();
 assert.match(page.getModalHTML(), /Пустой источник · Telegram/);
 assert.doesNotMatch(page.getModalHTML(), /Скрытый чат|id="new-files"/);
 assert.equal(page.get('new-invoice').hidden,false);
 page.setResults(()=>Promise.reject(new Error('Connection lost')),page.created);
 await page.submit();
 assert.match(page.get('new-status').textContent,/Результат неизвестен/);
 await page.submit();
 assert.equal(page.writes.length,2);
 assert.deepEqual(page.writes[0],page.writes[1]);
 assert.match(page.writes[0].operation_id,/^[a-f0-9]{32}$/);
 assert.deepEqual(page.writes[0].company,{id:4,name:'Существующая компания',inn:'7707083893'});
 assert.deepEqual(page.writes[0].groups,['Детали']);
 assert.equal(page.writes[0].chat_id,2);
 assert.equal(page.writes[0].invoice.amount,'12,50');
 assert.equal(page.requests.some(([route])=>route==='/api/chats'||route.startsWith('/api/terms/')),false);
 assert.match(page.get('notice').textContent,/Предложение создано/);
});

test('Pending PostgreSQL creation does not overwrite another view or an expired session',async()=>{
 for(const destination of ['chats','logout','expired']){
  const page=fullEditorFixture();
  await page.context.screen.boot();
  await page.openForm();
  const gate=page.delay();
  const pending=page.submit();
  await gate.started;
  if(destination==='chats')await page.get('nav-chats').onclick();
  else if(destination==='logout')await page.get('logout').onclick();
  const count=page.requests.length;
  if(destination==='expired')gate.finish({ok:false,status:401,json:async()=>({error:'Требуется вход'})});
  else gate.finish();
  await pending;
  assert.equal(page.requests.length,count);
  if(destination!=='chats')assert.equal(page.get('login-view').hidden,false);
  assert.equal(page.context.screen.state.createPending,false);
  assert.doesNotMatch(page.get('notice').textContent,/Предложение создано/);
 }
});


test('PostgreSQL create discards a competing open and submits only once until the response',async()=>{
 const page=fullEditorFixture();
 await page.context.screen.boot();
 const directory=page.delayDirectory();
 const pendingOpen=page.get('create-offer').onclick();
 await directory.started;
 assert.equal(page.get('create-offer').disabled,true);
 await page.get('create-offer').onclick();
 assert.equal(page.requests.filter(([path])=>path==='/api/chat-directory').length,1);
 const closeOther=page.context.openModal('Другое окно','Не заменять');
 directory.finish();
 await pendingOpen;
 assert.equal(page.getModalHTML(),'Не заменять');
 assert.equal(page.get('create-offer').disabled,false);
 await page.get('create-offer').onclick();
 assert.equal(page.requests.filter(([path])=>path==='/api/chat-directory').length,1);

 closeOther();
 await page.openForm();
 const request=page.delay();
 const pending=page.submit();
 await request.started;
 assert.equal(page.get('new-submit').disabled,true);
 await page.get('create-offer').onclick();
 await page.submit();
 assert.equal(page.requests.filter(([path])=>path==='/api/chat-directory').length,2);
 assert.equal(page.writes.length,1);
 request.finish();
 await pending;
 assert.equal(page.writes.length,1);
 assert.match(page.get('notice').textContent,/Предложение создано/);
});


test('PostgreSQL public text keeps the editor input and requires explicit re-save after conflict',async()=>{
 const page=fullEditorFixture({publicText:true});
 await page.context.screen.boot();
 page.get('date').value='2026-11-19';
 await page.get('date').onchange();
 assert.match(page.get('search-results').innerHTML,/data-public-text="1"/);
 assert.doesNotMatch(page.get('search-results').innerHTML,/data-file-upload|data-file-share|data-source-select/);
 page.publicButton.onclick();
 assert.match(page.getModalHTML(),/Текст для клиента/);
 const editor=page.get('public-text'),save=page.get('public-save'),refresh=page.get('public-refresh');
 editor.value='Моя редакция <текста>';
 page.setTextResult(async()=>({ok:false,status:409,json:async()=>({error:'Версия изменилась'})}));
 await save.onclick();
 assert.deepEqual(page.textWrites,[{date:'2026-11-19',version:'current',revision:3,text:editor.value}]);
 assert.match(page.get('public-status').textContent,/ваш ввод сохранён/);
 assert.equal(save.disabled,true);
 assert.equal(refresh.hidden,false);
 await save.onclick();
 assert.equal(page.textWrites.length,1);

 const updatedText={revision:4,text:'Текущий текст сервера',preview:'Текущий текст сервера',stale:false,
                    warnings:[],generated_signal:false};
 page.replaceCard({version:'changed',public_text:updatedText});
 await refresh.onclick();
 assert.equal(editor.value,'Моя редакция <текста>');
 assert.match(page.get('public-details').innerHTML,/Текущий текст сервера/);
 assert.equal(save.disabled,false);

 page.setTextResult(async payload=>{
  const public_text={...updatedText,revision:payload.revision+1,text:payload.text,preview:payload.text};
  page.replaceCard({public_text});
  return {ok:true,status:200,json:async()=>({term_id:1,version:'changed',...public_text})};
 });
 await save.onclick();
 assert.deepEqual(page.textWrites[1],{...page.textWrites[0],version:'changed',revision:4});
 assert.match(page.get('public-status').textContent,/Текст сохранён/);
 assert.match(page.get('search-results').innerHTML,/Моя редакция &lt;текста&gt;/);
 editor.value='Вторая редакция';
 await save.onclick();
 assert.deepEqual(page.textWrites[2],{...page.textWrites[1],text:'Вторая редакция',revision:5});
});

test('PostgreSQL public text treats a partial reply as unknown and ignores a later reply after expiry',async()=>{
 const page=fullEditorFixture({publicText:true});
 await page.context.screen.boot();
 page.publicButton.onclick();
 const editor=page.get('public-text'),save=page.get('public-save');
 editor.value='Черновик';
 page.setTextResult(async()=>({ok:true,status:200,json:async()=>({term_id:1})}));
 await save.onclick();
 assert.match(page.get('public-status').textContent,/Результат записи неизвестен/);
 assert.equal(editor.value,'Черновик');
 assert.equal(save.disabled,true);
 await page.get('public-refresh').onclick();

 let finish, begin;
 const started=new Promise(resolve=>{begin=resolve;});
 page.setTextResult(()=>{begin();return new Promise(resolve=>{finish=resolve;});});
 const pending=save.onclick();
 await started;
 assert.equal(editor.readOnly,true);
 await save.onclick();
 assert.equal(page.textWrites.length,2);
 const before=page.get('public-status').textContent;
 finish({ok:false,status:401,json:async()=>({error:'Требуется вход'})});
 await pending;
 assert.equal(editor.readOnly,false);
 assert.equal(page.get('login-view').hidden,false);
 assert.equal(page.get('app-view').hidden,true);
 assert.equal(page.get('public-status').textContent,before);
 assert.equal(page.get('search-results').innerHTML,'');
});


test('PostgreSQL withdrawal sends all active revisions and a lost response blocks repetition',async()=>{
 const page=fixture({edit:true,lifecycle:true});
 page.replaceCard({public_text:{revision:3},client_comment:{revision:4},operator_review:{revision:5}});
 await page.context.screen.boot();
 page.get('date').value='2026-11-19';
 await page.get('date').onchange();
 assert.equal(page.get('withdrawn-offers').hidden,false);
 assert.match(page.get('search-results').innerHTML,/data-offer-withdraw/);
 page.fields[0].value='Несохранённое назначение';page.fields[0].oninput();
 await page.withdraw.onclick();
 assert.equal(page.lifecycleWrites.length,0);
 assert.match(page.error.textContent,/сохраните или отмените/);
 page.fields[0].value='Детали';page.fields[0].oninput();
 const gate=page.pause('/api/terms/1/lifecycle');
 const pending=page.withdraw.onclick();
 await gate.started;
 assert.equal(page.fields[0].disabled,true);
 await page.withdraw.onclick();
 const requested=page.requested.filter(([path])=>path==='/api/terms/1/lifecycle');
 assert.equal(requested.length,1);
 assert.deepEqual(page.lifecycleWrites,[{date:'2026-11-19',version:'old-version',action:'withdraw',
  reason:'Снято пользователем в кабинете',public_revision:3,comment_revision:4,review_revision:5}]);
 gate.fail();
 await pending;
 assert.equal(page.withdraw.disabled,true);
 assert.equal(page.fields[0].disabled,false);
 assert.match(page.error.textContent,/Результат записи неизвестен.*Обновите список/);
});

test('PostgreSQL removed list reopens only allowed items and no late response replaces another view',async()=>{
 const page=fullEditorFixture({lifecycle:true});
 await page.context.screen.boot();
 page.get('date').value='2026-11-19';
 await page.get('date').onchange();
 assert.equal(page.get('withdrawn-offers').hidden,false);
 await page.get('withdrawn-offers').onclick();
 assert.match(page.getModalHTML(),/data-reopen="5"/);
 assert.doesNotMatch(page.getModalHTML(),/data-reopen="6"/);
 page.setReopenResult(async()=>({ok:false,status:409,json:async()=>({error:'Версия изменилась'})}));
 await page.reopen.onclick();
 assert.equal(page.reopen.disabled,true);
 assert.match(page.get('withdrawn-status').textContent,/Закройте и обновите список снятых/);
 await page.reopen.onclick();
 assert.equal(page.reopenWrites.length,1);
 assert.deepEqual(page.reopenWrites[0],{date:'2026-11-19',version:'withdrawn-1',action:'reopen',
   reason:'Восстановлено пользователем в кабинете',public_revision:null,comment_revision:null,review_revision:null});

 await page.get('withdrawn-close').onclick();
 const refreshed=page.deferWithdrawn();
 const loading=page.get('withdrawn-offers').onclick();
 await refreshed.started;
 await page.get('nav-chats').onclick();
 refreshed.finish();
 await loading;
 assert.equal(page.get('modal-root').querySelector('.modal'),null);
});



test('PostgreSQL lifecycle treats a different term or active flag as unknown',async()=>{
 for(const result of [{term_id:99,active:false},{term_id:1,active:true}]){
  const page=fixture({edit:true,lifecycle:true});
  await page.context.screen.boot();
  page.setLifecycleResult(result);
  const before=page.requested.length;
  await page.withdraw.onclick();
  assert.equal(page.requested.length,before+1);
  assert.equal(page.withdraw.disabled,true);
  assert.match(page.error.textContent,/Результат записи неизвестен/);
 }

 for(const result of [{term_id:6,active:true},{term_id:5,active:false}]){
  const page=fullEditorFixture({lifecycle:true});
  await page.context.screen.boot();
  await page.get('withdrawn-offers').onclick();
  page.setReopenResult(async()=>({ok:true,status:200,json:async()=>result}));
  const before=page.requests.length;
  await page.reopen.onclick();
  assert.equal(page.requests.length,before+1);
  assert.equal(page.reopen.disabled,true);
  assert.match(page.get('withdrawn-status').textContent,/Результат записи неизвестен/);
  assert.ok(page.get('modal-root').querySelector('.modal'));
 }
});

function pgFilesFixture({download=true, share=true, upload=true}={}) {
 const calls=[], notices=[];
 const nodes=new Map(), get=id=>{
  if(!nodes.has(id))nodes.set(id,{value:id==='date'?'2026-11-19':'',hidden:false,textContent:'',
                               classList:{contains:()=>false}});
  return nodes.get(id);
 };
 const control=(extra={})=>({disabled:false,dataset:{},...extra});
 const files=[{name:'Счёт 1.pdf',size:3,data:'YWJj'},{name:'Счёт 2.pdf',size:3,data:'ZGVm'}];
 let first,second,input,button,status,section;
 function resetControls(){
  if(section)section.isConnected=false;
  first=control({checked:true,dataset:{fileShare:'5'}});
  second=control({checked:false,dataset:{fileShare:'6'}});
  input=control({files});button=control();status={textContent:''};
  section={dataset:{files:'1'},isConnected:true,
   querySelector:key=>({'[data-file-input]':upload?input:null,'[data-file-upload]':upload?button:null,'.file-status':status}[key]),
   querySelectorAll:key=>key==='[data-file-share]'&&share?[first,second]:[],
  };
 }
 resetControls();
 const item={term_id:1,version:'version-1',date:'2026-11-19',documents:[
  {id:5,name:'Внутренний счёт',intact:true,status:'verified',classification:'invoice',share_selected:true,share_url:null},
  {id:6,name:'Компания',intact:true,status:'unverified',classification:'company',share_selected:false,share_url:null},
 ]};
 let respond;
 const context=vm.createContext({
  document:{getElementById:get},
  root:{querySelectorAll:key=>key==='[data-files]'?[section]:[]},
  item,flags:{download,share,upload},capture:message=>notices.push(message),
  FileReader:class{readAsDataURL(file){this.result='data:application/pdf;base64,'+file.data;this.onload();}},
  fetch:async(path,options)=>{
   calls.push([path,JSON.parse(options.body)]);
   return await respond();
  },
 });
 vm.runInContext(script+`
 state.offerSearch=true;
 state.offerFileDownload=flags.download;state.offerFileShare=flags.share;state.offerFileUpload=flags.upload;
 state.csrf='test-session';state.searchResults={results:[item]};refreshCards=async()=>true;savedNotice=capture;notice=capture;
 bindOfferFiles([item],root);
 globalThis.output=offerFiles(item,true);
 `,context);
 return {context,calls,notices, get first(){return first;}, get second(){return second;},
  get button(){return button;}, get status(){return status;}, respond:func=>{respond=func;},
  rerender({fresh=false}={}){
   resetControls();
   if(fresh)vm.runInContext('acceptSearchResults({results:[item]});',context);
   vm.runInContext('bindOfferFiles([item],root);',context);
  },
 };
}

test('PostgreSQL internal file download is independent of a share URL and upload capability',()=>{
 const downloadOnly=pgFilesFixture({share:false,upload:false});
 assert.match(downloadOnly.context.output,/href="\/api\/documents\/5" download/);
 assert.match(downloadOnly.context.output,/Внутренний счёт/);
 assert.doesNotMatch(downloadOnly.context.output,/data-file-share|data-file-upload/);
 const shareOnly=pgFilesFixture({download:false,upload:false});
 assert.match(shareOnly.context.output,/data-file-share="5" checked/);
 assert.doesNotMatch(shareOnly.context.output,/href="\/api\/documents/);
});

test('PostgreSQL file revoke validates the response and blocks a blind repeat',async()=>{
 const page=pgFilesFixture();
 page.respond(async()=>({ok:true,status:200,json:async()=>({term_id:1,document_id:6,selected:false,url:null})}));
 page.first.checked=false;
 await page.first.onchange();
 assert.deepEqual(page.calls,[['/api/terms/1/documents/5/share',{selected:false}]]);
 assert.equal(page.first.checked,true);
 assert.equal(page.first.disabled,true);
 assert.equal(page.button.disabled,true);
 assert.match(page.status.textContent,/Результат записи неизвестен.*Обновите список/);
 assert.deepEqual(page.notices,[]);
 await page.first.onchange();
 assert.equal(page.calls.length,1);
});

test('PostgreSQL uploads multiple files exactly once while waiting for the response',async()=>{
 const page=pgFilesFixture();
 let finish, begin;
 const waiting=new Promise(resolve=>{finish=resolve;});
 const started=new Promise(resolve=>{begin=resolve;});
 page.respond(async()=>{begin();return await waiting;});
 const uploading=page.button.onclick();
 await started;
 await page.button.onclick();
 await page.second.onchange();
 assert.deepEqual(page.calls,[['/api/terms/1/documents',{
  date:'2026-11-19',version:'version-1',files:[
   {name:'Счёт 1.pdf',data:'YWJj'},{name:'Счёт 2.pdf',data:'ZGVm'},
  ],
 }]]);
 finish({ok:true,status:200,json:async()=>({version:'v2',documents:[{document_id:8},{document_id:9}]})});
 await uploading;
 assert.match(page.notices[0],/Загружено файлов: 2/);
});


test('PostgreSQL upload rejects nonpositive and duplicate document IDs',async()=>{
 for(const documents of [
  [{document_id:0},{document_id:8}],
  [{document_id:-2},{document_id:8}],
  [{document_id:8},{document_id:8}],
  [null,{document_id:8}],
 ]){
  const page=pgFilesFixture();
  page.respond(async()=>({ok:true,status:200,json:async()=>({version:'version-2',documents})}));
  await page.button.onclick();
  assert.equal(page.button.disabled,true);
  assert.match(page.status.textContent,/Результат записи неизвестен.*Обновите список/);
  assert.deepEqual(page.notices,[]);
 }
});

test('PostgreSQL upload stays blocked on a rerender until a fresh result is available',async()=>{
 const page=pgFilesFixture();
 let finish, begin;
 const waiting=new Promise(resolve=>{finish=resolve;});
 const started=new Promise(resolve=>{begin=resolve;});
 page.respond(async()=>{begin();return await waiting;});
 const uploading=page.button.onclick();
 await started;
 page.rerender();
 assert.equal(page.button.disabled,true);
 assert.match(page.status.textContent,/Загружаем/);
 await page.button.onclick();
 assert.equal(page.calls.length,1);

 finish({ok:true,status:200,json:async()=>({version:'version-2',documents:[{document_id:8},{document_id:8}]})});
 await uploading;
 page.rerender();
 assert.equal(page.button.disabled,true);
 assert.match(page.status.textContent,/Обновите список/);
 await page.button.onclick();
 assert.equal(page.calls.length,1);

 page.rerender({fresh:true});
 assert.equal(page.button.disabled,false);
 page.respond(async()=>({ok:true,status:200,json:async()=>({version:'version-2',documents:[{document_id:8},{document_id:9}]})}));
 await page.button.onclick();
 assert.equal(page.calls.length,2);
 assert.match(page.notices.at(-1),/Загружено файлов: 2/);
});

test('PostgreSQL common preview enables selection without enabling recipient actions', async () => {
 const f=fixture({preview:true});
 const {boot,state}=f.context.screen;
 await boot();
 assert.match(f.get('search-results').innerHTML,/data-source-select="1"/);
 assert.match(f.get('search-results').innerHTML,/id="source-common-preview"/);
 assert.doesNotMatch(f.get('search-results').innerHTML,/id="source-to-recipient"/);
 await f.get('source-select-all').click();
 assert.equal(state.searchSelected.size,1);
});
