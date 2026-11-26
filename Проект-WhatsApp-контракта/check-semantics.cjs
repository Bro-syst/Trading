'use strict';
// Isolated examples of invariants; these functions are not Trading or WAHA.
const crypto=require('crypto'); const fixtures=require('./fixtures.json');
const pick=n=>structuredClone(fixtures.find(x=>x.definition==='request_'+n && x.valid).value.payload);
const hash=b=>crypto.createHash('sha256').update(b).digest('hex');
function fileValid(payload, registered){
 const a=payload.attachment, bytes=Buffer.from(payload.data_base64,'base64');
 return payload.event_id===registered.event_id && a.version_id===registered.attachment.version_id && a.sha256===registered.attachment.sha256 && bytes.length===a.size && hash(bytes)===a.sha256;
}
function allowed(snapshot,current){return snapshot.instance_ref===current.instance_ref && current.platform==='whatsapp' && snapshot.chat_id===current.chat_id && snapshot.revision===current.revision;}
const stage=pick('wa-source-file-stage-v2'), registered=pick('wa-source-attachment-register-v2');
const good={instance_ref:stage.instance_ref,chat_id:1,revision:'r1'}, current={...good,platform:'whatsapp'};
const cases=[['file matches',fileValid(stage,registered),true],['foreign event',fileValid({...stage,event_id:'00000000-0000-4000-8000-000000000004'},registered),false],['wrong bytes',fileValid({...stage,data_base64:'eQ=='},registered),false],['wrong size',fileValid({...stage,attachment:{...stage.attachment,size:2}},registered),false],['mapping matches',allowed(good,current),true],['stale revision',allowed(good,{...current,revision:'r2'}),false],['wrong platform',allowed(good,{...current,platform:'telegram'}),false],['wrong instance',allowed(good,{...current,instance_ref:'other'}),false]];
const bad=cases.filter(([,actual,expected])=>actual!==expected); if(bad.length){console.error(bad);process.exitCode=1;} else console.log(`${cases.length}/${cases.length} изолированных инвариантов совпали`);
