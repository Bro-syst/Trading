'use strict';
// Executable examples of proposed invariants, not Trading server behavior.
const p=structuredClone(require('./structural-paths.json').whatsapp.position_confirm_request.payload);
const id=x=>x.toLowerCase(), unique=(list,key)=>new Set(list.map(key)).size===list.length;
function expected(request,actual){
 if(request.instance_ref!==actual.instance_ref || request.expected_revision!==actual.position_revision) return false;
 const states=request.source_state_preconditions;
 if(!unique(states,x=>id(x.source_version_id)) || states.length!==actual.sources.length) return false;
 for(const x of states){
  const v=actual.sources.find(y=>id(y.source_version_id)===id(x.source_version_id));
  if(!v || x.observation_id!==v.observation_id || x.observation_state_revision!==v.observation_state_revision || x.event_revision!==v.event_revision || v.state!=='current' || v.revoked || JSON.stringify(x.mapping)!==JSON.stringify(v.mapping)) return false;
  if(!unique(x.attachments,y=>id(y.attachment_version_id)) || x.attachments.length!==v.attachments.length) return false;
  for(const a of x.attachments){const b=v.attachments.find(z=>id(z.attachment_version_id)===id(a.attachment_version_id));if(!b || a.attachment_revision!==b.attachment_revision || a.sha256!==b.sha256 || a.blob_id!==b.blob_id || b.state!=='published' || !b.bytes_verified) return false;}
 }
 const affected=request.affected_position_preconditions;
 if(!unique(affected,x=>id(x.installation_namespace)+':'+id(x.position_id)) || affected.length!==actual.affected.length) return false;
 for(const a of affected){const b=actual.affected.find(x=>x.installation_namespace===a.installation_namespace && x.position_id===a.position_id);if(!b || !expected({...a,instance_ref:request.instance_ref,affected_position_preconditions:[]}, {...b,instance_ref:actual.instance_ref,affected:[]})) return false;}
 return true;
}
const req={instance_ref:p.instance_ref,expected_revision:'1',source_state_preconditions:p.source_state_preconditions,affected_position_preconditions:[]};
const actual={instance_ref:p.instance_ref,position_revision:'1',sources:p.source_state_preconditions.map(x=>({...structuredClone(x),state:'current',revoked:false})),affected:[]};
const copy=x=>structuredClone(x);const cases=[];const t=(name,r,a,want)=>cases.push([name,expected(r,a),want]);t('matching',req,actual,true);
let a=copy(actual);a.instance_ref='other';t('instance',req,a,false);
a=copy(actual);a.position_revision='2';t('position revision',req,a,false);
a=copy(actual);a.sources[0].observation_state_revision='2';t('observation revision',req,a,false);
a=copy(actual);a.sources[0].event_revision='2';t('event revision',req,a,false);
a=copy(actual);a.sources[0].mapping.revision='r2';t('mapping revision',req,a,false);
a=copy(actual);a.sources[0].mapping.key.source_chat_id='different';t('mapping identity',req,a,false);
a=copy(actual);a.sources[0].revoked=true;t('revocation',req,a,false);
a=copy(actual);a.sources[0].state='uncertain';t('uncertain',req,a,false);
let r=copy(req);r.source_state_preconditions=[];t('missing source',r,actual,false);
r=copy(req);r.source_state_preconditions.push(copy(r.source_state_preconditions[0]));t('duplicate source',r,actual,false);
const file={attachment_version_id:'00000000-0000-4000-8000-000000000006',attachment_revision:'1',blob_id:'00000000-0000-4000-8000-000000000007',sha256:'0'.repeat(64)};
r=copy(req);a=copy(actual);r.source_state_preconditions[0].attachments=[file];a.sources[0].attachments=[{...file,state:'published',bytes_verified:true}];t('file matching',r,a,true);let bad=copy(a);bad.sources[0].attachments[0].attachment_revision='2';t('file stale',r,bad,false);bad=copy(a);bad.sources[0].attachments[0].bytes_verified=false;t('file unverified',r,bad,false);
r={...copy(req),source_state_preconditions:[]};a={...copy(actual),sources:[]};t('no sources when none exist',r,a,true);
a=copy(actual);a.affected=[{installation_namespace:'00000000-0000-4000-8000-000000000001',position_id:'00000000-0000-4000-8000-000000000002',position_revision:'1',sources:[]}];t('omitted shared position',req,a,false);
const failures=cases.filter(([,got,want])=>got!==want);if(failures.length){console.error(failures);process.exitCode=1;}else console.log(`${cases.length}/${cases.length} изолированных условий CAS`);
