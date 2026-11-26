'use strict';
// Synthetic semantic checks only. Does not implement WAHA, storage or Trading.
const crypto=require('crypto');
const fs=require('fs');
const fx=require('./fixtures.json'); const pf=require('./position-v4.fixtures.json');
const pick=n=>structuredClone(fx.find(x=>x.valid && x.definition===n).value.payload);
const wa=require('./structural-paths.json').whatsapp;
const hash=b=>crypto.createHash('sha256').update(b).digest('hex');
const clone=x=>structuredClone(x);
const eq=(a,b)=>require('util').isDeepStrictEqual(a,b);
const unique=xs=>new Set(xs).size===xs.length;
let count=0;
function check(name,actual,want){if(actual!==want)throw Error(`${name}: got ${actual}`);count++;}
// One local version maps to one server event/version per target and vice versa; not a global identifier.
function mappingsValid(m){
 if(m.some(x=>x.local===x.server_version || x.server_event===x.server_version))return false;
 const byLocal=new Map(), byServer=new Map();
 for(const x of m){let scope=x.instance+'|'+x.archive, local=scope+'|'+x.local, server=x.instance+'|'+x.server_version, val=x.server_event+'|'+x.server_version, back=scope+'|'+x.local;
  if(byLocal.has(local)&&byLocal.get(local)!==val || byServer.has(server)&&byServer.get(server)!==back)return false;
  byLocal.set(local,val);byServer.set(server,back);
 }return true;
}
function uuid5(ns, name){const bytes=Buffer.from(ns.replace(/-/g,''),'hex'); const b=crypto.createHash('sha1').update(bytes).update(name,'utf8').digest().subarray(0,16); b[6]=(b[6]&15)|0x50; b[8]=(b[8]&63)|0x80;const h=b.toString('hex');return `${h.slice(0,8)}-${h.slice(8,12)}-${h.slice(12,16)}-${h.slice(16,20)}-${h.slice(20)}`;}
const obs=wa.registration_request.payload.observation, b64=s=>Buffer.from(s,'utf8').toString('base64url');
const localMessage=uuid5(obs.archive_namespace,`message:wa:${b64(obs.session_id)}:${b64(obs.source_chat_id)}:${b64(obs.source_message_id)}`);
const localVersion=uuid5(obs.archive_namespace,`version:wa:${localMessage}:${wa.registration_request.payload.event.event_key}`);
check('UUIDv5 event vector',localMessage==='4bdced98-9932-5cbb-8e3d-366b110d4909' && localVersion==='eeff60e1-a233-5b9f-bbb5-c9cc76c05879',true);
const mapping={instance:wa.registration_request.payload.instance_ref,archive:obs.archive_namespace,local:localVersion,server_event:wa.hypothetical_registration_response.payload.result.event_id,server_version:wa.hypothetical_registration_response.payload.result.source_version_id};
check('unique map',mappingsValid([mapping]),true);
check('replay same map',mappingsValid([mapping,clone(mapping)]),true);
check('local/server same',mappingsValid([{...mapping,local:mapping.server_version}]),false);
check('one local to two versions',mappingsValid([mapping,{...mapping,server_version:'22222222-2222-4222-8222-222222222223'}]),false);
check('two locals to one server',mappingsValid([mapping,{...mapping,local:'22222222-2222-4222-8222-222222222223'}]),false);
check('other instance distinct',mappingsValid([mapping,{...mapping,instance:'22222222-2222-4222-8222-222222222223',server_version:'33333333-3333-4333-8333-333333333334'}]),true);
// Request/response revisions model an uninterrupted late attachment flow. The original event remains immutable.
const reg=pick('request_wa-source-attachment-register-v2'), rr=pick('response_wa-source-attachment-register-v2').result;
const stage=pick('request_wa-source-file-stage-v2'), sr=pick('response_wa-source-file-stage-v2').result;
const pub=pick('request_wa-source-file-publish-v2'), pr=pick('response_wa-source-file-publish-v2').result;
const inc=(before,after)=>BigInt(after)===BigInt(before)+1n;
function fileChain(a,b,c,d,e,f){try {
 const bytes=Buffer.from(c.data_base64,'base64');
 return unique([a.idempotency_key,c.idempotency_key,e.idempotency_key]) && a.instance_ref===c.instance_ref && c.instance_ref===e.instance_ref && a.event_id===b.event_id && a.event_id===c.event_id && a.event_id===d.event_id && a.event_id===e.event_id && a.event_id===f.event_id && eq(a.attachment,b.attachment) && eq(a.attachment,c.attachment) && d.version_id===a.attachment.version_id && e.version_id===d.version_id && f.version_id===d.version_id && d.blob_id===e.blob_id && d.blob_id===f.blob_id && bytes.length===a.attachment.size && hash(bytes)===a.attachment.sha256 && [d.sha256,e.expected_sha256,f.sha256].every(x=>x===a.attachment.sha256) && d.size===bytes.length && d.state==='staged' && f.state==='published' && inc(a.expected_observation_state_revision,b.observation_state_revision) && b.attachment_revision==='1' && c.expected_observation_state_revision===b.observation_state_revision && c.expected_attachment_revision===b.attachment_revision && inc(c.expected_observation_state_revision,d.observation_state_revision) && inc(c.expected_attachment_revision,d.attachment_revision) && e.expected_observation_state_revision===d.observation_state_revision && e.expected_attachment_revision===d.attachment_revision && inc(e.expected_observation_state_revision,f.observation_state_revision) && inc(e.expected_attachment_revision,f.attachment_revision);
 }catch{return false;}}
check('late file sequence',fileChain(reg,rr,stage,sr,pub,pr),true);
let bad=clone(stage);bad.expected_observation_state_revision='1';check('stale stage',fileChain(reg,rr,bad,sr,pub,pr),false);
bad=clone(pub);bad.expected_attachment_revision='1';check('stale publish',fileChain(reg,rr,stage,sr,bad,pr),false);
bad=clone(pr);bad.event_id='22222222-2222-4222-8222-222222222223';check('foreign file event',fileChain(reg,rr,stage,sr,pub,bad),false);
bad=clone(pub);bad.idempotency_key=stage.idempotency_key;check('reused operation key',fileChain(reg,rr,stage,sr,bad,pr),false);
bad=clone(stage);bad.data_base64='eQ==';check('wrong file bytes',fileChain(reg,rr,bad,sr,pub,pr),false);
// Strict cross-field checks absent in JSON Schema: link membership, identity and revoked-state flag.
const show=clone(pf.find(x=>x.valid&&x.definition==='response_position-show-v3').value);
function readbackValid(s){
 const p=s.position, links=p.source_links.map(x=>x.link), states=s.source_states;
 if(!unique(links.map(x=>x.source_version_id))||!unique(states.map(x=>x.source_version_id))||links.length!==states.length)return false;
 if(links.filter(x=>x.role==='primary').length!==1||links.find(x=>x.role==='primary').source_version_id!==p.summary.primary_source_version_id)return false;
 for(const l of links){const st=states.find(x=>x.source_version_id===l.source_version_id);if(!st||!unique(st.revocation_event_ids))return false;
  if((st.current_state!=='current'||st.revocation_event_ids.length>0)&&!st.recheck_required)return false;
  if(st.current_state==='deleted'&&!st.revocation_event_ids.length)return false;
 }
 return true;
}
check('revoked source readback',readbackValid(show),true);
check('revoke event differs from source event',!show.source_states[0].revocation_event_ids.includes(wa.hypothetical_registration_response.payload.result.event_id),true);
bad=clone(show);bad.source_states[0].recheck_required=false;check('revocation hidden',readbackValid(bad),false);
bad=clone(show);bad.source_states[0].source_version_id='33333333-3333-4333-8333-333333333334';check('unlinked state',readbackValid(bad),false);
bad=clone(show);bad.source_states.push(clone(bad.source_states[0]));check('duplicate state',readbackValid(bad),false);
bad=clone(show);bad.source_states[0].revocation_event_ids=[];check('missing revoke',readbackValid(bad),false);
bad=clone(show);bad.position.summary.primary_source_version_id='33333333-3333-4333-8333-333333333334';check('wrong primary',readbackValid(bad),false);
console.log(`${count}/${count} synthetic cross-contract invariants passed`);
