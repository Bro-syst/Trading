// Синтетическая модель семантической проверки L1; не реализация OCR или приложения.
const fs = require('fs'), path = require('path');
const Ajv = require('ajv/dist/2020').default;
const ajv = new Ajv({strict:false, allErrors:true});
require('./форматы.cjs').addFormats(ajv);
const schema = JSON.parse(fs.readFileSync(path.join(__dirname,'ocr-dadata-v3.schema.json'),'utf8'));
ajv.addSchema(schema);
const valid = ajv.getSchema('urn:trading:telegram-enrichment:v3#/$defs/OcrDocument');
const cases = JSON.parse(fs.readFileSync(path.join(__dirname,'ocr-dadata-v3.случаи.json'),'utf8'));
const doc = structuredClone(cases.find(x=>x.case==='Завершённый документ с неопределённым покрытием').data);
doc.mime_type='application/pdf'; doc.total_pages=2;
doc.pages = [1,2].map(page_number=>({page_number,text_layer_state:'present',ocr_state:'not_attempted',coverage:'unknown',text_layer:'Текст',ocr_text:null,issues:['coverage_unknown']}));
const required = [];
const facts = [1,2].map(page_number=>({file_version_id:doc.file_version_id,page_number,inspection:'complete',images:'none',text_layer_completeness:'complete'}));
// Набор выбран независимо от возвращённого документа; metadata — симуляция подтверждённого отчёта операций.
function complete(d, selected, ocrRequired, facts, prepared) {
 if (!valid(d) || d.status!=='complete' || d.total_pages===null || selected.length!==d.total_pages ||
     selected.some((n,i)=>n!==i+1) || d.pages.length!==selected.length ||
     new Set(d.pages.map(p=>p.page_number)).size!==selected.length ||
     new Set(ocrRequired).size!==ocrRequired.length || ocrRequired.some(n=>!selected.includes(n)) ||
     new Set(facts.map(f=>f.page_number)).size!==facts.length || facts.some(f=>f.file_version_id!==d.file_version_id || !selected.includes(f.page_number))) return false;
 return selected.every(n=>{
  const p=d.pages.find(p=>p.page_number===n);
  if (!p || !prepared.includes(n) || !['present','empty'].includes(p.text_layer_state)) return false;
  const f=facts.find(f=>f.page_number===n);
  const excluded=d.mime_type==='application/pdf' && f && f.inspection==='complete' && f.images==='none' && f.text_layer_completeness==='complete' && p.text_layer_state==='present';
  if (!excluded && !ocrRequired.includes(n)) return false;
  const needsOcr=ocrRequired.includes(n);
  return needsOcr ? p.ocr_state==='complete' : ['complete','not_attempted'].includes(p.ocr_state);
 });
}
const selected=[1,2], prepared=[1,2];
if (!complete(doc,selected,required,facts,prepared)) throw Error('Текстовый PDF не принят');
for(const mutate of [f=>f.pop(), f=>f[0].images='unknown', f=>f[0].images='present', f=>f[0].inspection='unknown', f=>f[0].text_layer_completeness='unknown', f=>f[0].file_version_id='99999999-9999-4999-8999-999999999999', f=>f.push(structuredClone(f[0])), f=>f[0].page_number=3]) {
 const f=structuredClone(facts); mutate(f); if(complete(doc,selected,required,f,prepared)) throw Error('Принято необоснованное исключение');
}
const mixed=structuredClone(doc); mixed.pages[0].ocr_state='complete'; mixed.pages[0].ocr_text='Распознано';
const mixedFacts=structuredClone(facts); mixedFacts[0].images='present';
if(!complete(mixed,selected,[1],mixedFacts,prepared) || complete(doc,selected,[1],mixedFacts,prepared) || complete(doc,selected,required,facts,[1]) || complete(doc,selected,[1,1],facts,prepared)) throw Error('Неверная проверка OCR или отрисовки');
const image=structuredClone(doc); image.mime_type='image/png'; image.total_pages=1; image.pages=image.pages.slice(0,1);
if(complete(image,[1],[],facts.slice(0,1),[1])) throw Error('Изображение исключено из OCR');
console.log('OK: синтетические сведения страниц, консервативное исключение OCR и негативные случаи.');
