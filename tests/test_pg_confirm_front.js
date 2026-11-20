'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const test = require('node:test');
const vm = require('node:vm');

const script = fs.readFileSync('web_static/app.js','utf8').split("document.addEventListener('click'")[0];
const pgSession={mode:'postgres-chats',offer_queue:true,offer_prepare:true};
function fixture(){
 const nodes=new Map(), footers=[], requests=[], clipboard=[];
 let modalNode=null;
 const repeats=[{dataset:{repeat:'1'}},{dataset:{repeat:'2'}}], correction={dataset:{correction:'3'}};
 const get=id=>{
  if(id==='modal-root')return {querySelector:()=>modalNode};
  if(!nodes.has(id))nodes.set(id,{value:'',querySelectorAll:selector=>
      id==='history-results'&&selector==='[data-repeat]'?repeats:
      id==='history-results'&&selector==='[data-correction]'?[correction]:[]});
  return nodes.get(id);
 };
 let query;
 const context=vm.createContext({
  document:{getElementById:get,querySelectorAll:selector=>selector==='.sent-task:checked'?[{value:'1'}]:[],
            querySelector:()=>null},
  navigator:{clipboard:{writeText:async value=>clipboard.push(value)}},
  crypto:{randomUUID:()=>'test-operation-key'},
  record:footer=>{footers.push(footer);const opened={};modalNode=opened;return ()=>{if(modalNode===opened)modalNode=null;};},
  request:(url, options)=>{requests.push([url,options]);return query;},
 });
 vm.runInContext(script+`
  globalThis.screen={state,setSessionMode,renderPreview,renderSend,loadHistory};
  modal=(_title,_body,footer)=>record(footer);
  api=request;
 `,context);
 const screen=context.screen;
 screen.state.block={id:1,text:'Synthetic block',version:'test-version',task_ids:[1],items:[{id:1,company:'Fixture'}]};
 return {get,footers,requests,clipboard,repeats,correction,...screen,
  close:()=>{modalNode=null;},open:()=>{modalNode={};},
  pause:()=>{let resolve,reject;query=new Promise((ok,error)=>{resolve=ok;reject=error;});return {resolve,reject};},
 };
}

test('PostgreSQL preview exposes recording the fact only with confirmation capability', () => {
 const f=fixture();
 f.setSessionMode(pgSession);
 f.renderPreview();
 assert.match(f.footers.at(-1),/id="copy"/);
 assert.doesNotMatch(f.footers.at(-1),/id="send-step"/);
 assert.equal(f.get('send-step').onclick,undefined);
 f.setSessionMode({...pgSession,offer_confirm:true});
 f.renderPreview();
 assert.match(f.footers.at(-1),/id="send-step"/);
 assert.equal(typeof f.get('send-step').onclick,'function');
});

test('Closing or replacing preview invalidates clipboard and send rerenders', async () => {
 const f=fixture();
 f.setSessionMode({...pgSession,offer_confirm:true});
 f.renderPreview();
 const gate=f.pause();
 const copy=f.get('copy').onclick();
 await f.get('copy').onclick();
 await f.get('send-step').onclick();
 assert.equal(f.requests.length,1);
 f.close();
 gate.resolve({id:1,text:'Never copied',stale:false});
 await copy;
 assert.deepEqual(f.clipboard,[]);

 f.renderPreview();
 const next=f.pause();
 const open=f.get('send-step').onclick();
 f.get('chats-view').hidden=true;
 f.get('search-view').hidden=false;
 next.resolve({id:1,text:'Never reopened',stale:false});
 await open;
 assert.equal(f.footers.length,2);
 assert.equal(f.state.block.text,'Synthetic block');
});

test('A late record-fact response after closing the modal preserves the new selection', async () => {
 const f=fixture();
 f.setSessionMode({...pgSession,offer_confirm:true});
 f.renderSend();
 const gate=f.pause();
 const record=f.get('confirm-send').onclick();
 await f.get('confirm-send').onclick();
 assert.equal(f.requests.length,1);
 assert.equal(f.requests[0][0],'/api/blocks/1/send');
 f.close();f.open();
 f.state.selected.add('new-selection');
 gate.resolve({id:1,send_ids:[1],warning:null});
 await record;
 assert.equal(f.state.selected.has('new-selection'),true);
});

test('History repeat reads cannot replace a newer repeat or an open correction', async () => {
 const f=fixture();
 f.setSessionMode({...pgSession,offer_history:true,offer_confirm:true,offer_correction:true});
 f.get('history-view').hidden=false;
 const history=f.pause();
 const loading=f.loadHistory();
 history.resolve({sends:[{id:3,block_id:1,term_id:1},{id:4,block_id:2,term_id:2}]});
 await loading;
 const old=f.pause();
 const first=f.repeats[0].onclick();
 const newest=f.pause();
 const second=f.repeats[1].onclick();
 newest.resolve({id:2,chat_id:8,chat:'Second',items:[],task_ids:[]});
 await second;
 old.resolve({id:1,chat_id:7,chat:'First',items:[],task_ids:[]});
 await first;
 assert.equal(f.state.block.id,2);
 assert.equal(f.state.block.repeatMode,true);
 assert.equal(f.footers.length,1);

 f.close();
 const blocked=f.pause();
 const repeat=f.repeats[0].onclick();
 f.correction.onclick();
 blocked.resolve({id:1,chat_id:7,chat:'First',items:[],task_ids:[]});
 await repeat;
 assert.equal(f.state.block.id,2);
 assert.match(f.footers.at(-1),/id="save-correction"/);
 assert.equal(f.footers.length,2);
});
