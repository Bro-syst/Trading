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
const find=(n,p)=>{const item=all(n).find(p); assert.ok(item); return item;};
const task={id:'t',chat_id:'c',revision:'r',message_versions:['s'],file_versions:[],run_id:null,kind:null};
const draft=id=>({position_id:id,revision:'r',status:'needs_review',card:{kind:null,company:{name:id},bank:{},group_items:[],provenance:[]},company_identity:{},raw_claims:[],prior_card_review_required:false});
const detail={task,positions:[draft('A'),draft('B')],questions:[{id:'qa',position_ids:['A'],text:'Вопрос A',state:'open',blocking:false},{id:'qb',position_ids:['B'],text:'Вопрос B',state:'open',blocking:true,blocking_issue:{code:'bank_mismatch',description:'БИК и счёт не совпадают',blocking:true,source_refs:['s']}}],links:[],ocr_documents:[],source_changed:false};
detail.questions.push({id:'legacy',position_ids:['A'],text:'Старый вопрос',state:'open',blocking:true});
detail.questions.push({id:'task-question',position_ids:[],text:'Вопрос задачи',state:'open',blocking:true,blocking_issue:{code:'task',description:'Причина задачи',blocking:true,source_refs:[]}});
const calls=[]; const notices=[]; let questionConflict=false;
const api=async(path,opts={})=>{ calls.push({path,opts}); if(path==='/tasks/t/questions/q0/transition' && questionConflict) { const e=new Error('conflict'); e.status=409; throw e; } if(path==='/tasks/t/history') return {items:[],next_cursor:null}; if(path.startsWith('/tasks/t/claim-composition')) { const page2=path.includes('cursor=next'); return {task_id:'t',task_revision:'r',source_version_id:'s',component_fingerprint:'hash',members:[{chat_id:page2?'other':'c',message_id:page2?'m2':'m',source_version_id:page2?'other':'s',selected:!page2}],problems:[],next_cursor:page2?null:'next'}; } if(path==='/product-groups') return {items:[]}; if(path==='/tasks/t') return detail; if(path==='/chats/c/messages') return {items:[{id:'m',source_version_id:'s',text:'text',attachments:[]}]}; if(path==='/tasks/t/messages' && opts.method==='POST') return {run_id:null}; if(path==='/tasks/t/drafts/A' && opts.method==='PATCH') return {}; if(path==='/tasks/t/links/preview') return {preview_id:'p',preview_hash:'h'}; if(path==='/tasks/t/links/apply') return {};  if(path==='/tasks/t/messages') return {items:[{role:'user',text:'первый',position_ids:['A'],question_ids:[]}],next_cursor:'next'}; if(path==='/tasks/t/messages?cursor=next') return {items:[{role:'agent',text:'второй',position_ids:['B'],question_ids:['qb']}],next_cursor:null}; throw Error(path); };
const view=createEditor({api,onPrepare(){},notify:e=>notices.push(String(e))});
await view.load(task);
const claim=find(view.element,n=>n.className==='claim-composition');
find(claim,n=>n.tagName==='select').value='s';
await find(claim,n=>n.tagName==='button'&&n.textContent==='Показать состав').fire('click');
assert.ok(all(claim).some(n=>n.textContent.includes('Не выбран') && n.textContent.includes('other')));
let panel=find(view.element,n=>n.className==='dialogue');
let questionRows=all(panel).filter(n=>n.className==='question');
assert.ok(!all(questionRows[0]).some(n=>n.textContent.includes('Причина блокировки')));
assert.ok(all(questionRows[1]).some(n=>n.textContent==='Причина блокировки: БИК и счёт не совпадают'));
assert.ok(all(questionRows[1]).some(n=>n.textContent.includes('независимую проверку') && n.textContent.includes('не исправляет данные')));
assert.ok(all(questionRows[2]).some(n=>n.textContent.includes('Старый вопрос') && n.textContent.includes('блокирует запись')));
assert.ok(!all(questionRows[2]).some(n=>n.textContent.includes('Причина блокировки')));
assert.ok(!all(questionRows[3]).some(n=>n.textContent.includes('Причина блокировки')));
let scope=find(panel,n=>n.tagName==='fieldset');
let checks=all(scope).filter(n=>n.tagName==='input'); checks[0].checked=false; checks[0].fire('change'); checks[1].checked=true; checks[1].fire('change');
let qrows=all(panel).filter(n=>n.className==='question'); let qcheck=find(qrows[1],n=>n.tagName==='input'); qcheck.checked=true; qcheck.fire('change');
let input=find(panel,n=>n.tagName==='textarea'); input.value='Только B'; input.fire('input');
await view.refresh(); panel=find(view.element,n=>n.className==='dialogue');
await find(panel,n=>n.tagName==='button'&&n.textContent==='Отправить уточнение').fire('click');
assert.deepEqual(calls.find(c=>c.path==='/tasks/t/messages').opts.body,{expected_revision:'r',text:'Только B',position_ids:['B'],question_ids:['qb']});
panel=find(view.element,n=>n.className==='dialogue'); scope=find(panel,n=>n.tagName==='fieldset'); checks=all(scope).filter(n=>n.tagName==='input'); checks[1].checked=false; checks[1].fire('change'); input=find(panel,n=>n.tagName==='textarea'); input.value='Общее'; input.fire('input');
await find(panel,n=>n.tagName==='button'&&n.textContent==='Отправить уточнение').fire('click');
assert.deepEqual(calls.filter(c=>c.path==='/tasks/t/messages').at(-1).opts.body.position_ids,[]);
panel=find(view.element,n=>n.className==='dialogue');
await find(panel,n=>n.tagName==='button'&&n.textContent==='Показать историю диалога').fire('click');
assert.ok(all(panel).some(n=>n.textContent.includes('второй') && n.textContent.includes('Вопрос B')));
view.stop();
detail.positions=[]; detail.questions=[{id:'q0',position_ids:[],source_refs:['s'],text:'Вопрос без позиции',state:'open',blocking:true}];
const empty=createEditor({api,onPrepare(){},notify:e=>notices.push(String(e))}); await empty.load(task);
panel=find(empty.element,n=>n.className==='dialogue');
assert.ok(all(panel).some(n=>n.textContent.includes('Вопрос без позиции') && n.textContent.includes('источники: text')));
assert.ok(!all(panel).some(n=>n.textContent.includes('Причина блокировки')));
qcheck=find(find(panel,n=>n.className==='question'),n=>n.tagName==='input'); qcheck.checked=true; qcheck.fire('change');
input=find(panel,n=>n.tagName==='textarea'); input.value='Ответ'; input.fire('input');
questionConflict=true; await find(panel,n=>n.tagName==='button'&&n.textContent==='Отметить отвеченным').fire('click'); questionConflict=false;
panel=find(empty.element,n=>n.className==='dialogue'); assert.equal(find(panel,n=>n.tagName==='textarea').value,'Ответ'); assert.ok(calls.some(c=>c.path==='/tasks/t/history'));
await find(panel,n=>n.tagName==='button'&&n.textContent==='Отправить уточнение').fire('click');
assert.deepEqual(calls.filter(c=>c.path==='/tasks/t/messages').at(-1).opts.body.position_ids,[]);
assert.deepEqual(calls.filter(c=>c.path==='/tasks/t/messages').at(-1).opts.body.question_ids,['q0']);
empty.stop();
detail.positions=[draft('A')]; Object.assign(detail.positions[0].card,{company:{name:'A',inn:'4826139275'},terms:{source_rate:'7.5',final_rate:'7.5',groups:[]},
  bank:{bik:'123456789',account:'40700000000000000008',check:'invalid',decision:null}}); detail.questions=[];
let prepared=0;
const bank=createEditor({api,onPrepare(){prepared+=1;},notify:e=>notices.push(String(e))}); await bank.load(task);
// A mismatching key is information: no form to fill, only a note; it never stops the record.
const review=find(bank.element,n=>n.className==='bank-review');
assert.ok(all(review).some(n=>n.textContent.includes('Ключ счёта не совпадает') && n.textContent.includes('Запись не блокируется')));
assert.ok(!all(review).some(n=>['textarea','input'].includes(n.tagName)));
const note=find(bank.element,n=>n.className.startsWith('hint bank-note'));
assert.equal(note.className,'hint bank-note warn');
// "Send" records the decision automatically, links the message, then goes on.
await find(bank.element,n=>n.tagName==='button'&&n.textContent==='Отправить на сервер').fire('click');
const decision=calls.find(c=>c.path==='/tasks/t/drafts/A' && c.opts.method==='PATCH').opts.body;
assert.equal(decision.changes.bank.decision.kind,'mismatch_reviewed'); assert.equal(decision.changes.bank.decision.account,'40700000000000000008');
assert.equal(decision.changes.bank.decision.actor_ref,'local-operator'); assert.equal(decision.reason,decision.changes.bank.decision.reason);
assert.ok(decision.changes.bank.decision.source.length>0);
assert.equal(prepared,1);
// The only message of a one-request task becomes its primary source, confirmed by the send.
const linked=calls.find(c=>c.path==='/tasks/t/links/preview').opts.body.changes;
assert.deepEqual(linked.map(c=>[c.source_version_id,c.attachment_version_id,c.role,c.action,c.basis]),[['s',null,'primary','confirm','user']]);
assert.ok(calls.findIndex(c=>c.opts.method==='PATCH')<calls.findIndex(c=>c.path==='/tasks/t/links/preview'));
bank.stop(); console.log('editor dialogue scope and bank review passed');
detail.source_changed=true; detail.source_edits=[{message_id:'m',source_version_id:'s',current_source_version_id:'new',edited_at:null,current_text:'Новый текст'}];
const edited=createEditor({api,onPrepare(){},notify:e=>notices.push(String(e))}); await edited.load(task);
assert.ok(all(edited.element).some(n=>n.textContent==='Актуальный текст: Новый текст'));
assert.ok(all(edited.element).some(n=>n.textContent==='Обновить состав задачи'));
edited.stop();
detail.source_changed=false; detail.source_edits=[]; detail.positions=[draft('A'),draft('B')]; detail.questions=[];
const testScope={target_instance_ref:'instance',chat_id:4,mapping_revision:'m'};
detail.positions.forEach(p=>p.prior_card_scope=testScope);
Object.assign(detail.positions[0], {prior_card_review_required:true,prior_card_review_reason:'lost_position_id'});
let releaseSearch; let searchBody;
const priorApi=async(path,opts={})=>{
  if(path.endsWith('/prior-cards/search')) { searchBody=opts.body; return await new Promise(resolve=>{releaseSearch=resolve;}); }
  return api(path,opts);
};
const prior=createEditor({api:priorApi,onPrepare(){},notify:e=>notices.push(String(e))}); await prior.load(task);
const recoveredPanel=find(prior.element,n=>n.className==='prior-cards');
assert.equal(recoveredPanel.open,true);
assert.ok(all(recoveredPanel).some(n=>n.textContent.includes('черновик восстановлен после утраты UUID')));
let priorPanel=find(prior.element,n=>n.className==='prior-cards');
let mode=find(priorPanel,n=>n.tagName==='select'); mode.value='by_term'; mode.fire('change');
let term=find(priorPanel,n=>n.placeholder==='ID варианта'); term.value='42'; term.fire('input');
let pendingSearch=find(priorPanel,n=>n.tagName==='button'&&n.textContent==='Найти карточку').fire('click');
assert.deepEqual(searchBody.filter,{kind:'by_term',term_id:42});
await find(prior.element,n=>n.tagName==='button'&&n.textContent.includes('B')).fire('click');
releaseSearch({scope:testScope,result:{items:[{ref:{term_id:42,offer_id:5,message_id:6},state:'active',source_rate:'01',source_rate_status:'valid',chat_id:4}],next_cursor:null}}); await pendingSearch;
assert.ok(!all(prior.element).some(n=>n.textContent.includes('ID варианта: 42')));
await find(prior.element,n=>n.tagName==='button'&&n.textContent.includes('A')).fire('click');
priorPanel=find(prior.element,n=>n.className==='prior-cards');
assert.equal(find(priorPanel,n=>n.placeholder==='ID варианта').value,'42');
assert.equal(find(priorPanel,n=>n.tagName==='select').value,'by_term');
prior.stop();
const file={id:'file-id',version_id:'file-v',name:'second.pdf',received:'saved'};
const raw={name:'company.name',value:'Acme',source_type:'file',reference_id:'file-v',excerpt:'Acme fragment',page:2,uncertain:false,dialogue_ids:[]};
detail.positions=[draft('A')]; detail.positions[0].raw_claims=[raw]; detail.positions[0].card.company.name=null;
const evidenceApi=async(path,opts={})=>{
  if(path==='/chats/c/messages') return {items:[{id:'m',source_version_id:'s',text:'original message',attachments:[file]}]};
  return api(path,opts);
};
const evidence=createEditor({api:evidenceApi,onPrepare(){},notify:e=>notices.push(String(e))}); await evidence.load(task);
let candidate=find(evidence.element,n=>n.className==='candidate');
assert.ok(all(candidate).some(n=>n.textContent.includes('Acme fragment')));
assert.ok(all(candidate).some(n=>n.textContent==='Открыть second.pdf, страница 2'));
// The form is already filled from the recognised value, with its source noted, before anything is clicked.
assert.equal(find(evidence.element,n=>n.name==='company.name').value,'Acme');
assert.ok(all(evidence.element).some(n=>n.className==='prefill-note ok'&&n.textContent==='из текста · «Acme fragment»'));
assert.equal(find(candidate,n=>n.tagName==='a').href,'/local/v1/files/file-id/preview?version_id=file-v#page=2');
await find(evidence.element,n=>n.className==='card-form').fire('submit');
assert.deepEqual(calls.filter(c=>c.path==='/tasks/t/drafts/A'&&c.opts.method==='PATCH').at(-1).opts.body.changes.provenance,[raw]);
evidence.stop();

// Detailed company information is rendered as text and never edits the draft.
detail.positions=[draft('A')];
detail.positions[0].company_identity={name:'ООО Тест',inn:'1234567890',kpp:null,ogrn:null};
let informationState = 'ok';
const informationApi=async(path,opts={})=>{
  if(path.endsWith('/company-details') || path.endsWith('/company-details/saved')) {
    calls.push({path,opts});
    if (informationState === 'error' && !path.endsWith('/saved')) return {state:'error',error_code:'result_too_large',candidates:[]};
    if (informationState === 'not_found' && !path.endsWith('/saved')) return {state:'not_found',error_code:null,possibly_truncated:true,candidates:[]};
    const snapshot = {state:'ok', checked_at:'2026-11-23T10:00:00Z', possibly_truncated:true, candidates:[
      {name:'ООО Тест',inn:'1234567890',kpp:null,ogrn:null,provider_fields:{value:'Краткое имя',unrestricted_value:'Другое полное имя',future:'Дополнительное значение'},
       data:{inn:'1234567890',branch_type:'MAIN',state:{status:'ACTIVE'},management:{name:'Пример',post:'Директор'},
             licenses:[{number:'TEST',activities:['Тест']}],future_field:'<img src=x onerror=alert(1)>'}},
      {name:'Филиал',inn:'1234567890',kpp:'123456789',ogrn:null,provider_fields:{},data:{branch_type:'BRANCH',address:{value:'Город'}}},
    ]};
    if (path.endsWith('/saved')) {
      const other = {...snapshot, candidates:[{name:'Второй филиал',inn:'1234567890',kpp:'987654321',ogrn:null,
        provider_fields:{},data:{branch_type:'BRANCH',address:{value:'Другой город'}}}]};
      return {items:[{snapshot,stored_at:'2026-11-23T10:00:00Z'}, {snapshot:other,stored_at:'2026-11-22T10:00:00Z'}]};
    }
    return snapshot;
  }
  return api(path,opts);
};
const information=createEditor({api:informationApi,onPrepare(){},notify:e=>notices.push(String(e))});
await information.load(task);
const company=find(information.element,n=>n.className==='company-panel');
await find(company,n=>n.tagName==='button'&&n.textContent==='Сведения DaData').fire('click');
assert.deepEqual(calls.filter(c=>c.path.endsWith('/company-details/saved')).at(-1).opts.body,
  {expected_revision:'r',identifiers:{inn:'1234567890',kpp:null,ogrn:null}});
assert.ok(!calls.some(c=>c.path.endsWith('/company-details')));
assert.ok(all(company).some(n=>n.tagName==='table' && n.className==='company-details-table'));
assert.ok(all(company).some(n=>n.textContent.startsWith('Сохранённые сведения · сохранены')));
assert.ok(all(company).some(n=>n.textContent.includes('Головная организация')));
assert.ok(all(company).some(n=>n.textContent.includes('Филиал')));
assert.ok(all(company).some(n=>n.textContent.includes('Второй филиал')));
assert.equal(all(company).filter(n=>n.className==='company-details').length, 2);
assert.ok(all(company).some(n=>n.textContent==='Руководитель'));
assert.ok(all(company).some(n=>n.textContent==='Краткое имя'));
assert.ok(all(company).some(n=>n.textContent==='Другое полное имя'));
assert.ok(all(company).some(n=>n.textContent==='Дополнительное значение'));
assert.ok(all(company).some(n=>n.textContent==='Лицензии (1)'));
assert.ok(all(company).some(n=>n.textContent==='<img src=x onerror=alert(1)>'));
assert.ok(!all(company).some(n=>n.tagName==='img'));
assert.ok(all(company).some(n=>n.textContent.includes('Список филиалов может быть неполным')));
await find(company,n=>n.tagName==='button'&&n.textContent==='Обновить из DaData').fire('click');
assert.equal(calls.filter(c=>c.path.endsWith('/company-details/saved')).length, 2);
assert.ok(all(company).some(n=>n.textContent.includes('Показаны сохранённые сведения')));
assert.ok(all(company).some(n=>n.textContent.startsWith('Сохранённые сведения · сохранены')));
informationState = 'error';
await find(company,n=>n.tagName==='button'&&n.textContent==='Обновить из DaData').fire('click');
assert.ok(all(company).some(n=>n.textContent.includes('ответ слишком большой')));
informationState = 'not_found';
await find(company,n=>n.tagName==='button'&&n.textContent==='Обновить из DaData').fire('click');
assert.ok(all(company).some(n=>n.textContent.includes('Сведения не найдены')));
assert.ok(all(company).some(n=>n.textContent.includes('Список филиалов может быть неполным')));
information.stop();

// Rates are suggested exactly; explicitly edited totals remain untouched.
const rateTask = {...task, source_rate:'0.1', markup_pp:'0.2', final_rate:null};
const rateDetail = {...detail, task:rateTask, positions:[draft('A')], questions:[]};
const rateApi = async (path,opts={}) => path === '/tasks/t' ? rateDetail : api(path,opts);
const ratesView = createEditor({api:rateApi,onPrepare(){},notify:e=>notices.push(String(e))});
await ratesView.load(rateTask);
const rateInput = name => find(ratesView.element,n=>n.tagName==='input' && n.name===name);
assert.equal(rateInput('terms.final_rate').value,'0.3');
rateInput('terms.source_rate').value='0.2'; rateInput('terms.source_rate').fire('input');
assert.equal(rateInput('terms.final_rate').value,'0.4');
rateInput('terms.final_rate').value='0.5'; rateInput('terms.final_rate').fire('input');
assert.ok(all(ratesView.element).some(n=>n.textContent.includes('не совпадает')));
rateInput('terms.markup_pp').value='-1'; rateInput('terms.markup_pp').fire('input');
assert.equal(rateInput('terms.final_rate').value,'0.5');
assert.ok(all(ratesView.element).some(n=>n.textContent.includes('отрицательной')));
ratesView.stop();

// Saved clears survive a fresh editor instance; a saved calculation is explicit.
let stored = draft('A'); stored.card.terms={source_rate:'3.5',markup_pp:'1',final_rate:'4.5'};
let revision = 1, releasePatch, delayPatch = false;
const savedTask = {...task, source_rate:'3.5',markup_pp:'1',final_rate:'4.5'};
const savedApi = async (path,opts={}) => {
  if (path === '/tasks/t') return {...detail,task:savedTask,positions:[structuredClone(stored)],questions:[]};
  if (path === '/tasks/t/drafts/A' && opts.method === 'PATCH') {
    assert.equal(opts.body.expected_revision,stored.revision);
    if (delayPatch) { delayPatch=false; await new Promise(resolve=>{releasePatch=resolve;}); }
    for (const [key,value] of Object.entries(opts.body.changes.terms || {})) {
      stored.card.terms[key]=value;
      stored.card.provenance=stored.card.provenance.filter(item=>item.field!=='terms.'+key);
      stored.card.provenance.push({field:'terms.'+key,value,source:{type:'user'}});
    }
    stored.revision='r'+(++revision);
    return {draft:structuredClone(stored)};
  }
  return api(path,opts);
};
stored.revision='r1';
let persistedView = createEditor({api:savedApi,onPrepare(){},notify:e=>notices.push(String(e))});
await persistedView.load(savedTask);
const field = name => find(persistedView.element,n=>n.tagName==='input'&&n.name==='terms.'+name);
const form = () => find(persistedView.element,n=>n.tagName==='form'&&n.className==='card-form');
field('source_rate').value=''; field('source_rate').fire('input');
field('markup_pp').value=''; field('markup_pp').fire('input');
field('final_rate').value=''; field('final_rate').fire('input');
await form().fire('submit');
assert.equal(stored.card.terms.source_rate,null); assert.equal(stored.card.terms.markup_pp,null); assert.equal(stored.card.terms.final_rate,null);
persistedView.stop(); persistedView=createEditor({api:savedApi,onPrepare(){},notify:e=>notices.push(String(e))}); await persistedView.load(savedTask);
assert.equal(field('source_rate').value,''); assert.equal(field('markup_pp').value,''); assert.equal(field('final_rate').value,'');
field('source_rate').value='2'; field('source_rate').fire('input'); field('markup_pp').value='0.5'; field('markup_pp').fire('input');
assert.equal(field('final_rate').value,'');
await find(persistedView.element,n=>n.tagName==='button'&&n.textContent==='Применить расчёт').fire('click');
assert.equal(field('final_rate').value,'2.5');
delayPatch=true; const saving=form().fire('submit');
field('source_rate').value='3'; field('source_rate').fire('input'); assert.equal(field('final_rate').value,'3.5');
releasePatch(); await saving;
assert.equal(field('source_rate').value,'3'); assert.equal(field('final_rate').value,'3.5');
await form().fire('submit'); assert.equal(stored.card.terms.source_rate,'3'); assert.equal(stored.card.terms.final_rate,'3.5');
persistedView.stop(); persistedView=createEditor({api:savedApi,onPrepare(){},notify:e=>notices.push(String(e))}); await persistedView.load(savedTask);
field('source_rate').value='4'; field('source_rate').fire('input');
assert.equal(field('final_rate').value,'3.5');
assert.ok(all(persistedView.element).some(n=>n.textContent.includes('Расчёт по входящей ставке и наценке: 4.5')));
assert.ok(all(persistedView.element).some(n=>n.textContent.includes('не совпадает')));
persistedView.stop();

// A first clear of an inherited value records a null decision even when the card was already null.
stored=draft('A'); stored.revision='r-inherited'; stored.card.terms={source_rate:null,markup_pp:null,final_rate:null};
let patchCount=0;
const clearApi=async(path,opts={})=>{
  if (path==='/tasks/t/drafts/A' && opts.method==='PATCH') { patchCount++; }
  return savedApi(path,opts);
};
persistedView=createEditor({api:clearApi,onPrepare(){},notify:e=>notices.push(String(e))}); await persistedView.load(savedTask);
assert.equal(field('source_rate').value,'3.5'); assert.equal(field('markup_pp').value,'1'); assert.equal(field('final_rate').value,'4.5');
for (const name of ['source_rate','markup_pp','final_rate']) { field(name).value=''; field(name).fire('input'); }
await form().fire('submit'); assert.equal(patchCount,1);
assert.equal(stored.card.provenance.filter(x=>x.value===null).length,3);
persistedView.stop(); persistedView=createEditor({api:clearApi,onPrepare(){},notify:e=>notices.push(String(e))}); await persistedView.load(savedTask);
for (const name of ['source_rate','markup_pp','final_rate']) assert.equal(field(name).value,'');
await form().fire('submit'); assert.equal(patchCount,1);
field('source_rate').value=' 2,5 '; field('source_rate').fire('input'); await form().fire('submit');
assert.equal(stored.card.terms.source_rate,'2.5');
persistedView.stop();
