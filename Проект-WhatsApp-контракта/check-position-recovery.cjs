'use strict';
// Isolated synthetic model; no HTTP, database, durable journal or actual position write.
const crypto=require('crypto'), {isDeepStrictEqual:eq}=require('util');
const Ajv=require('../Проект-локального-разбора/схемы/node_modules/ajv/dist/2020');
const ajv=new Ajv({allErrors:true,strict:false});require('../Проект-локального-разбора/схемы/форматы.cjs').addFormats(ajv);
for(const file of ['серверный-api.schema.json','ocr-dadata-v3.schema.json','серверный-api-v3.schema.json'])ajv.addSchema(require('../Проект-локального-разбора/схемы/'+file));
const schema=require('./position-v4.schema.json');ajv.addSchema(schema);
const fs=require('./position-v4.fixtures.json'), fixture=n=>structuredClone(fs.find(x=>x.name===n).value);
const shape=(n,x)=>!!ajv.getSchema(schema.$id+'#/$defs/'+n)(x), hash=b=>crypto.createHash('sha256').update(b).digest('hex');
const request=fixture('wa_update'), bytes=Buffer.from(JSON.stringify(request)), lookup=fixture('position lookup update'), query=fixture('position lookup request'), read=fixture('wa_show_response');
const instance=query.payload.instance_ref, key=query.payload.idempotency_key;
lookup.payload.instance_ref=instance;lookup.payload.idempotency_key=key;lookup.payload.result.operation_sha256=hash(bytes);
read.revision=read.position.summary.revision;
const expectedStates=structuredClone(read.source_states);
function reconcile(b,q,l,r,prior,states){
 let original;try{original=JSON.parse(b)}catch{return false}
 if(!shape('request_position-update-v3',original)||!shape('request_wa-position-operation-get-v4',q)||!shape('response_wa-position-operation-get-v4',l)||!shape('response_position-show-v3',r))return false;
 const o=l.payload.result, p=original.payload;
 if(q.payload.instance_ref!==instance||q.payload.idempotency_key!==key||l.payload.instance_ref!==instance||l.payload.idempotency_key!==key||o.status!=='committed'||o.command!==original.command||o.operation_hash_profile!=='frozen-request-bytes-sha256-v1'||o.operation_sha256!==hash(b)||!eq(o.position_identity,{installation_namespace:p.installation_namespace,position_id:p.position_id})||(prior&&!eq(prior,o.result)))return false;
 return o.result.position_id===p.position_id&&r.position.summary.position_id===p.position_id&&r.revision===o.result.revision&&r.position.summary.revision===o.result.revision&&eq(r.position,o.result.readback)&&eq(r.source_states,states);
}
let count=0;function test(name,want,fn){const a=[bytes,structuredClone(query),structuredClone(lookup),structuredClone(read),null,structuredClone(expectedStates)];if(fn)fn(a);const got=reconcile(...a);if(got!==want)throw Error(name);count++}
test('valid',true);test('unknown',false,a=>a[2].payload.result={status:'unknown'});
for(const [n,fn] of [
 ['query key',a=>a[1].payload.idempotency_key='aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa'],['echo key',a=>a[2].payload.idempotency_key='aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa'],['instance',a=>a[2].payload.instance_ref='aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa'],['hash',a=>a[2].payload.result.operation_sha256='0'.repeat(64)],['identity',a=>a[2].payload.result.position_identity.position_id='aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa'],['command',a=>a[2].payload.result.command='position-confirm'],['result',a=>a[2].payload.result.result.revision='changed'],['saved response',a=>a[4]={different:true}],['readback',a=>a[3].position.card.company.name='changed'],['read revision',a=>a[3].revision='changed'],['source states',a=>a[3].source_states=[]],['missing readback',a=>a[3]=null],['different bytes',a=>a[0]=Buffer.concat([a[0],Buffer.from(' ')])]
])test(n,false,fn);
console.log(`${count}/${count} synthetic position recovery cases passed`);
