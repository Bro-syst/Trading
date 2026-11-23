// Синтетическая модель фиксации L1; не обработчик OCR и не тест восстановления БД.
const fs=require('fs'), path=require('path'), Ajv=require('ajv/dist/2020').default;
const ajv=new Ajv({strict:false,allErrors:true}); require('./форматы.cjs').addFormats(ajv);
for(const name of ['серверный-api.schema.json','ocr-dadata-v3.schema.json','серверный-api-v3.schema.json','локальный-api-v3.schema.json']) ajv.addSchema(JSON.parse(fs.readFileSync(path.join(__dirname,name),'utf8')));
const valid=ajv.getSchema('urn:trading:local-api:v3#/$defs/AnalysisFileStatus');
const selected=['11111111-1111-4111-8111-111111111111','22222222-2222-4222-8222-222222222222','33333333-3333-4333-8333-333333333333'];
const completed={file_version_id:selected[0],state:'complete',error:null};
const budget={file_version_id:selected[1],state:'not_attempted',error:{stage:'extraction',code:'budget_exceeded'}};
const cancelled={file_version_id:selected[2],state:'cancelled',error:null};
const interrupted={file_version_id:selected[2],state:'interrupted',error:{stage:'extraction',code:'internal_error'}};
function check(records, calls) {
 return records.length===selected.length && new Set(records.map(r=>r.file_version_id)).size===selected.length &&
  records.every(r=>selected.includes(r.file_version_id) && valid(r)) &&
  calls.length===1 && calls[0]===selected[0] && records[0].state==='complete' &&
  records[1].state==='not_attempted' && records[1].error?.code==='budget_exceeded';
}
const saved=[completed,budget,cancelled];
if(!check(saved,[selected[0]]) || !check(JSON.parse(JSON.stringify(saved)),[selected[0]]) || !check([completed,budget,interrupted],[selected[0]])) throw Error('Не сохранён смешанный исход');
if(check(saved,[selected[0],selected[1]]) || check([completed,budget,budget],[selected[0]]) || check([completed,budget],[selected[0]])) throw Error('Приняты повторный вызов или неполный набор');
if(valid({...budget,error:null}) || valid({...cancelled,error:{stage:'extraction',code:'internal_error'}})) throw Error('Нарушена проекция состояния');
console.log('OK: синтетическая проекция пропуска по бюджету, отмены и неопределённого восстановления.');
