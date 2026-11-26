'use strict';
// Project v4 only: no discovery call or server.
const Ajv=require('../Проект-локального-разбора/схемы/node_modules/ajv/dist/2020');
const ajv=new Ajv({allErrors:true,strict:false});require('../Проект-локального-разбора/схемы/форматы.cjs').addFormats(ajv);
const schema=require('./source-v2.schema.json');ajv.addSchema(schema);
const f=require('./fixtures.json').find(x=>x.valid&&x.definition==='capabilities_response').value;
const valid=ajv.getSchema(schema.$id+'#/$defs/capabilities_response');
function supports(c,instance,files){
 if(!valid(c)||c.instance_ref!==instance||new Set(c.commands.map(x=>x.command)).size!==c.commands.length)return false;
 if(!['wa-source-v2','wa-position-v4','waha-event-v1'].every(x=>c.features.includes(x)))return false;
 if(c.max_json_bytes<1000000||c.max_page_items<1||c.max_links_per_position<1)return false;
 if(files&&(!c.features.includes('wa-file-v2')||c.max_upload_bytes<1||c.max_download_bytes<1||c.max_file_json_bytes<1||c.max_attachments_per_event<1))return false;
 return true;
}
const cases=[];function test(name,c,inst,files,want){const actual=supports(c,inst,files);if(actual!==want)throw Error(name);cases.push(name);}
const cp=()=>structuredClone(f), inst=f.instance_ref;
test('all supported',cp(),inst,true,true);
let c=cp();c.commands.push(c.commands[0]);test('duplicate command',c,inst,true,false);
c=cp();c.features=c.features.filter(x=>x!=='wa-file-v2');test('files absent',c,inst,true,false);test('files not selected',c,inst,false,true);
c=cp();c.features=c.features.filter(x=>x!=='waha-event-v1');test('hash profile absent',c,inst,false,false);
c=cp();c.commands=c.commands.filter(x=>x.command!=='position-show');test('required position missing',c,inst,false,false);
c=cp();c.commands=c.commands.filter(x=>x.command!=='wa-position-operation-get-v4');test('position recovery missing',c,inst,false,false);
c=cp();c.max_json_bytes=999999;test('insufficient raw limit',c,inst,false,false);
test('foreign instance',cp(),'11111111-1111-4111-8111-111111111111',false,false);
c=cp();c.max_upload_bytes=0;test('file disabled',c,inst,true,false);
console.log(`${cases.length}/${cases.length} synthetic capability cases passed`);
