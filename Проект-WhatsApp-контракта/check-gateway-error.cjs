'use strict';
// Proposed client interpretation, no server, transaction or retry is performed.
const Ajv=require('../Проект-локального-разбора/схемы/node_modules/ajv/dist/2020');
const ajv=new Ajv({allErrors:true,strict:false});require('../Проект-локального-разбора/схемы/форматы.cjs').addFormats(ajv);
const schema=require('./source-v2.schema.json');ajv.addSchema(schema);const validate=ajv.getSchema(schema.$id+'#/$defs/error');
const e=structuredClone(require('./fixtures.json').find(x=>x.valid&&x.description==='definite gateway timeout').value);
function outcome(prior,status,response){
 if(prior==='unknown')return 'unknown';
 if(status===503 && validate(response) && response.error.code==='write_gateway_busy')return 'rejected_no_retry';
 return 'unknown';
}
const cases=[['timeout before gateway','prepared',503,e,'rejected_no_retry'],['prior possible commit','unknown',503,e,'unknown'],['wrong status','prepared',500,e,'unknown'],['missing body','prepared',503,null,'unknown']];
for(const [name,state,status,body,want] of cases)if(outcome(state,status,body)!==want)throw Error(name);
console.log(`${cases.length}/${cases.length} synthetic gateway-error cases passed`);
