// Проверка синтетических внутренних форм: не код приложения и не вызов сервисов.
const fs = require('fs'), path = require('path'), crypto = require('crypto'), {isDeepStrictEqual} = require('util');
const Ajv = require('ajv/dist/2020').default;
const dir = __dirname, read = name => JSON.parse(fs.readFileSync(path.join(dir, name), 'utf8'));
const ajv = new Ajv({strict:false, allErrors:true});
require('./форматы.cjs').addFormats(ajv);
for (const name of ['серверный-api.schema.json','ocr-dadata-v3.schema.json','серверный-api-v3.schema.json','локальный-api-v3.schema.json','ответ-агента-v3.schema.json','внутренний-обмен-v1.schema.json']) ajv.addSchema(read(name));
const schema = ajv.getSchema('urn:trading:internal-exchange:v1');
const contextSchema = ajv.getSchema('urn:trading:internal-exchange:v1#/$defs/RunContext');
const journalSchema = ajv.getSchema('urn:trading:internal-exchange:v1#/$defs/DialogueApplicationJournal');
const analysisSchema = ajv.getSchema('urn:trading:internal-exchange:v1#/$defs/AnalysisResult');
const extractionSchema = ajv.getSchema('urn:trading:internal-exchange:v1#/$defs/ExtractionResult');
const lookupSchema = ajv.getSchema('urn:trading:internal-exchange:v1#/$defs/LookupOutcome');
const reconciliationSchema = ajv.getSchema('urn:trading:internal-exchange:v1#/$defs/InternalReconciliation');
const observedValueSchema = ajv.getSchema('urn:trading:internal-exchange:v1#/$defs/ObservedValue');
const equal = (a,b) => isDeepStrictEqual(a,b);
const sha = bytes => crypto.createHash('sha256').update(bytes).digest('hex');
const flow = read('общий-обмен-v1.пример.json');
const noFile = read('внутренний-обмен-v1-только-текст.пример.json');
const timeout = read('внутренний-обмен-v1-таймаут.пример.json');
const reconciliation = read('внутренний-результат-сверки-v1.пример.json');
const missing = read('внутренний-обмен-v1-ожидание.пример.json');
const cancelled = read('внутренний-обмен-v1-отмена.пример.json');
const original = fs.readFileSync(path.join(dir,'вымышленный-документ-v3.pdf'));
const page = fs.readFileSync(path.join(dir,'вымышленная-страница-v1.png'));
const body = fs.readFileSync(path.join(dir,'вымышленное-тело-confirm-v1.json'));
const stageBody = fs.readFileSync(path.join(dir,'вымышленное-тело-stage-v1.json'));
const publishBody = fs.readFileSync(path.join(dir,'вымышленное-тело-publish-v1.json'));
function validCross(f) {
  const c=f.context, x=f.extraction, a=f.analysis, lc=f.lookup_context, ac=f.assessment, snap=f.prepare.snapshot;
  const pos=snap.positions[0], cmd=f.server_confirm.payload, result=f.server_readback.position;
  const source=c.message_versions[0].source_version_id, file=c.file_versions[0], mapping=f.step.mapping;
  const ids=new Set(c.message_versions.map(m=>m.source_version_id));
  const files=new Set(c.file_versions.map(v=>v.file_version_id));
  if (c.task_id!==x.task_id || c.task_id!==a.task_id || c.task_id!==lc.task_id || c.task_id!==f.task_detail.task.id ||
      c.run_id!==x.run_id || c.run_id!==a.run_id || c.task_revision!==x.task_revision || c.task_revision!==a.task_revision ||
      c.task_revision!==f.application.analysis_input_revision || f.application.applied_revision===c.task_revision ||
      f.application.review_revision===f.application.applied_revision || f.application.review_revision!==f.task_detail.task.revision ||
      f.application.review_revision!==snap.task_revision || f.application.review_revision!==lc.task_revision ||
      a.response.task_id!==c.task_id || a.response.task_revision!==c.task_revision) return false;
  if (file.sha256!==sha(original) || file.size_bytes!==original.length || file.file_version_id!==x.file_version_id ||
      x.document.file_version_id!==file.file_version_id || x.document.sha256!==file.sha256 ||
      !x.prepared_pages.every(p=>p.file_version_id===file.file_version_id && p.sha256===sha(page) && p.size_bytes===page.length &&
          x.document.pages.some(d=>d.page_number===p.page_number))) return false;
  if (new Set(x.prepared_pages.map(p=>p.page_number)).size!==x.prepared_pages.length) return false;
  const assertions=[...a.response.positions,...a.response.questions];
  if (!assertions.every(r=>r.source_ids.every(id=>ids.has(id)) && r.file_ids.every(id=>files.has(id)))) return false;
  const refs=new Set(a.response.positions.map(p=>p.draft_ref));
  if (refs.size!==a.response.positions.length || f.draft_mapping.length!==refs.size ||
      new Set(f.draft_mapping.map(m=>m.position_id)).size!==f.draft_mapping.length ||
      !f.draft_mapping.every(m=>refs.has(m.draft_ref) && f.task_detail.positions.some(p=>p.position_id===m.position_id &&
          p.card.kind===a.response.positions.find(r=>r.draft_ref===m.draft_ref).kind))) return false;
  if (!a.response.questions.every(q=>q.draft_refs.every(r=>refs.has(r)))) return false;
  if (lc.position_id!==pos.position_id || lc.position_id!==ac.position_id || lc.position_revision!==pos.draft_revision ||
      lc.position_revision!==ac.position_revision || lc.target_instance_ref!==snap.target.instance_ref ||
      lc.target_instance_ref!==ac.target_instance_ref || lc.request_id!==f.lookup_request.payload.request_id ||
      lc.request_id!==f.lookup_response.request_id || lc.request_id!==ac.lookup_request_id ||
      !equal(lc.identity_snapshot, ac.identity_snapshot) || !equal(lc.identity_snapshot,pos.enrichment.company) ||
      !equal(ac.candidates,f.lookup_response.candidates) || Date.parse(ac.checked_at)>Date.parse(cmd.confirmation.confirmed_at)) return false;
  if (!equal(f.lookup_outcome.context,lc) || !equal(f.lookup_outcome.response,f.lookup_response) || f.lookup_outcome.transport_error!==null ||
      f.prepare_input.task_id!==c.task_id || f.prepare_input.expected_revision!==f.application.review_revision ||
      !equal(f.prepare_input.position_ids,f.submit.position_ids) || !equal(f.prepare_internal.snapshot,snap) ||
      !equal(f.prepare_internal.blocking,f.prepare.blocking) || !equal(f.prepare_internal.warnings,f.prepare.warnings)) return false;
  if (!equal(ac,pos.enrichment.dadata_assessment) || f.submit.snapshot_id!==snap.id || f.submit.snapshot_hash!==snap.hash ||
      f.submit.position_ids.length!==1 || f.submit.position_ids[0]!==pos.position_id || f.step.position_id!==pos.position_id ||
      f.step.submission_id!==f.submit.submission_id || f.step.state!=='unknown') return false;
  if (Date.parse(f.task_detail.task.created_at)>Date.parse(pos.decisions[0].decided_at) ||
      pos.decisions.some(d=>Date.parse(d.decided_at)<Date.parse(f.task_detail.task.created_at) || Date.parse(d.decided_at)>Date.parse(cmd.confirmation.confirmed_at))) return false;
  if (f.step.body.sha256!==sha(body) || f.step.body_sha256!==sha(body) || f.step.body.size!==body.length ||
      !equal(JSON.parse(body.toString('utf8')),f.server_confirm)) return false;
  if ([f.step.idempotency_key,f.stage_step.idempotency_key,f.publish_step.idempotency_key].filter((x,i,a)=>a.indexOf(x)===i).length!==3 ||
      ![[f.stage_step,stageBody,f.stage_request,f.stage_response],[f.publish_step,publishBody,f.publish_request,f.publish_response]].every(([step,bytes,request,response]) =>
        step.state==='confirmed' && step.target_instance_ref===snap.target.instance_ref && step.position_id===pos.position_id &&
        step.command===request.command && step.body.size===bytes.length && step.body.sha256===sha(bytes) && step.body_sha256===sha(bytes) &&
        equal(JSON.parse(bytes.toString('utf8')),request) && equal(step.result,response))) return false;
  if (f.recovery_step.state!=='confirmed' || f.step.step_id!==f.recovery_step.step_id ||
      ['submission_id','position_id','target_instance_ref','command','method','endpoint','content_type','body_sha256','idempotency_key'].some(k=>f.step[k]!==f.recovery_step[k]) ||
      !equal(f.step.body,f.recovery_step.body) || !equal(f.step.mapping,f.recovery_step.mapping) ||
      !f.recovery_step.result || f.recovery_step.result.position_id!==cmd.position_id ||
      f.recovery_step.result.creation_fingerprint!==f.server_readback.creation_fingerprint ||
      !equal(f.recovery_step.result.readback,f.server_readback.position) ||
      !equal(f.recovery_step.readback,f.server_readback.position)) return false;
  if (mapping.target_instance_ref!==snap.target.instance_ref || mapping.installation_namespace!==cmd.installation_namespace ||
      mapping.sources.length!==1 || mapping.files.length!==1 || mapping.sources[0].local_source_version_id!==source ||
      mapping.sources[0].server_source_version_id!==cmd.source_links[0].source_version_id ||
      mapping.sources[0].source_fingerprint!==pos.sources[0].source_fingerprint ||
      mapping.sources[0].raw_event_sha256!==f.registration.payload.event.raw_sha256 ||
      mapping.sources[0].observation_id!==f.registration_response.observation_id ||
      mapping.sources[0].server_source_version_id!==f.registration_response.source_version_id ||
      mapping.sources[0].server_revision!==f.registration_response.revision ||
      mapping.files[0].blob_id!==f.stage_response.blob_id || mapping.files[0].sha256!==f.stage_response.sha256 ||
      mapping.files[0].server_attachment_version_id!==f.stage_request.payload.attachment_version_id ||
      mapping.files[0].server_source_version_id!==f.stage_request.payload.source_version_id ||
      !Buffer.from(f.stage_request.payload.data,'base64').equals(original) || f.stage_request.payload.sha256!==sha(original) ||
      f.publish_request.payload.blob_id!==mapping.files[0].blob_id ||
      f.publish_request.payload.attachment_version_id!==mapping.files[0].server_attachment_version_id ||
      f.publish_request.payload.source_version_id!==mapping.files[0].server_source_version_id ||
      f.publish_request.payload.expected_sha256!==mapping.files[0].sha256 ||
      mapping.files[0].size!==f.stage_response.size || mapping.files[0].blob_id!==f.publish_response.blob_id ||
      mapping.files[0].server_attachment_version_id!==f.publish_response.attachment_version_id ||
      mapping.files[0].attachment_revision!==f.publish_response.revision ||
      mapping.files[0].local_attachment_version_id!==file.file_version_id ||
      mapping.files[0].local_source_version_id!==file.source_version_id ||
      mapping.files[0].server_attachment_version_id!==cmd.documents[0].attachment_version_id ||
      mapping.files[0].server_source_version_id!==cmd.documents[0].source_version_id ||
      mapping.files[0].sha256!==file.sha256 || mapping.files[0].size!==original.length ||
      mapping.files[0].blob_id!==cmd.documents[0].blob_id ||
      f.registration.payload.event.attachments[0].attachment_version_id!==mapping.files[0].server_attachment_version_id) return false;
  if (!equal(result.card,cmd.card) || !equal(result.current_decisions,cmd.decisions) ||
      !equal(result.enrichment.dadata_assessment,cmd.enrichment.dadata_assessment) ||
      !equal(result.documents[0].link,cmd.documents[0]) || result.enrichment.verification_origin!=='client_reported') return false;
  return true;
}
if (!schema(flow)) { console.error(JSON.stringify(schema.errors,null,2)); process.exit(1); }
if (!validCross(flow)) throw new Error('общая фикстура: нарушены связи');
if (!contextSchema(noFile.context) || !analysisSchema(noFile.analysis) || noFile.context.file_versions.length ||
    noFile.extraction_results.length || noFile.analysis.run_id!==noFile.context.run_id ||
    noFile.analysis.response.positions.some(p=>p.file_ids.length)) throw new Error('сценарий без файла');
if (!contextSchema(missing.context) || !extractionSchema(missing.extraction) || missing.context.file_versions[0].availability!=='missing' || missing.extraction.document.sha256!==null || missing.extraction.prepared_pages.length || missing.context.run_id!==missing.extraction.run_id) throw new Error('ожидающий файл');
if (!reconciliationSchema(reconciliation) || reconciliation.submission_id!==flow.step.submission_id || reconciliation.position_id!==flow.step.position_id || reconciliation.steps[0].step_id!==flow.step.step_id || reconciliation.steps[0].state!=='unknown' || reconciliation.snapshot_hash!==flow.prepare.snapshot.hash) throw new Error('внутренний результат сверки');
if (observedValueSchema({present:false,value:'подмена'})) throw new Error('отсутствующее поле не может содержать значение');
if (!lookupSchema(timeout) || timeout.response!==null || timeout.transport_error.code!=='timeout') throw new Error('сценарий таймаута');
if (!extractionSchema(cancelled) || cancelled.outcome!=='cancelled' || cancelled.error.code!=='cancelled') throw new Error('сценарий отмены');
const badCancellation=structuredClone(cancelled); badCancellation.error.code='timeout';
if(extractionSchema(badCancellation)) throw new Error('отмена не может быть таймаутом');
const badAnalysis=structuredClone(flow.analysis); badAnalysis.outcome='failed'; badAnalysis.error={stage:'analysis',code:'timeout',message:'Ошибка',retryable:true};
if(analysisSchema(badAnalysis)) throw new Error('ошибка анализа не может содержать успешный ответ');
for (const code of ['incomplete_response','invalid_references']) {
  const validFailure=structuredClone(badAnalysis); validFailure.response=null; validFailure.error.code=code;
  if (!analysisSchema(validFailure)) throw new Error('внутренний код '+code+' не поддержан');
}

const badTimeout=structuredClone(timeout); badTimeout.response=flow.lookup_response;
if (lookupSchema(badTimeout)) throw new Error('одновременно ответ и ошибка транспорта');
const mutations=[
  f=>{f.extraction.task_revision='stale'},
  f=>{f.extraction.prepared_pages[0].sha256='f'.repeat(64)},
  f=>{f.analysis.response.questions[0].file_ids[0]='99999999-9999-4999-8999-999999999999'},
  f=>{f.draft_mapping[1].position_id=f.draft_mapping[0].position_id},
  f=>{f.lookup_context.target_instance_ref='99999999-9999-4999-8999-999999999999'},
  f=>{f.step.body_sha256='f'.repeat(64)},
  f=>{f.step.mapping.files[0].server_attachment_version_id='99999999-9999-4999-8999-999999999999'},
  f=>{f.server_confirm.payload.confirmation.confirmed_at='2026-11-21T10:00:00Z'},
  f=>{f.server_readback.position.card.bank.bik='000000000'},
  f=>{f.recovery_step.idempotency_key='different_synthetic_key'},
  f=>{f.recovery_step.endpoint='/agent/v1/query'},
  f=>{f.recovery_step.target_instance_ref='99999999-9999-4999-8999-999999999999'},
  f=>{f.recovery_step.result.creation_fingerprint='f'.repeat(64)},
  f=>{f.prepare.snapshot.positions[0].decisions[1].decided_at='2020-01-01T00:00:00Z'},
  f=>{f.registration_response.source_version_id='99999999-9999-4999-8999-999999999999'},
  f=>{f.task_detail.task.created_at='2026-11-22T12:00:00Z'},
  f=>{f.stage_request.payload.data='AAAA'},
  f=>{f.publish_request.payload.blob_id='99999999-9999-4999-8999-999999999999'},
  f=>{f.stage_step.idempotency_key=f.step.idempotency_key},
  f=>{f.publish_step.body_sha256='f'.repeat(64)}
];
for(const mutate of mutations){const changed=structuredClone(flow); mutate(changed); if(validCross(changed)) throw new Error('не обнаружена подмена');}
console.log(`OK: общая внутренняя фикстура, строгие v3 DTO, текст без файла, ожидающий файл, таймаут, отмена, внутренняя сверка, ${mutations.length} отрицательных нарушений.`);
console.log('Границы: изображения страниц — синтетические заглушки, OCR и сетевые вызовы не выполнялись; семантика проверена выборочно.');

// Выборочные семантические проверки, которые JSON Schema не может выразить.
function extractionBelongs(c, x) {
  const f=c.file_versions.find(v=>v.file_version_id===x.file_version_id), d=x.document;
  if (!f || x.task_id!==c.task_id || x.run_id!==c.run_id || x.task_revision!==c.task_revision) return false;
  if (d && (d.file_version_id!==f.file_version_id || d.sha256!==f.sha256)) return false;
  if (f.availability==='missing') return !!d && d.status==='not_attempted' && d.issues.includes('file_missing') && d.pages.length===0 && x.prepared_pages.length===0;
  if (d && (new Set(d.pages.map(p=>p.page_number)).size!==d.pages.length || d.pages.some(p=>d.total_pages!==null && p.page_number>d.total_pages))) return false;
  return new Set(x.prepared_pages.map(p=>p.page_number)).size===x.prepared_pages.length && x.prepared_pages.every(p=>p.file_version_id===f.file_version_id && d && d.pages.some(q=>q.page_number===p.page_number));
}
if (!extractionBelongs(flow.context,flow.extraction) || !extractionBelongs(missing.context,missing.extraction)) throw new Error('неверная принадлежность извлечения');
for (const mutate of [
  x=>x.document.file_version_id='99999999-9999-4999-8999-999999999999',
  x=>x.prepared_pages.push(structuredClone(flow.extraction.prepared_pages[0])),
  x=>x.document.pages.push(structuredClone(flow.extraction.document.pages[0])),
  x=>x.document.sha256='f'.repeat(64),
]) { const x=structuredClone(missing.extraction); mutate(x); if(extractionBelongs(missing.context,x)) throw new Error('подмена ожидающего файла'); }
for (const mutate of [
  x=>x.document.file_version_id='99999999-9999-4999-8999-999999999999',
  x=>x.prepared_pages[0].file_version_id='99999999-9999-4999-8999-999999999999',
  x=>x.prepared_pages[0].page_number=99,
  x=>x.document.pages.push(structuredClone(x.document.pages[0])),
]) { const x=structuredClone(flow.extraction); mutate(x); if(extractionBelongs(flow.context,x)) throw new Error('подмена полученного файла'); }
for (const code of ['encrypted_file','file_too_large','time_limit','memory_limit','budget_exceeded']) {
  const x=structuredClone(cancelled); x.outcome='failed'; x.error.code=code;
  if(!extractionSchema(x)) throw new Error('нет кода '+code);
}
const repeat=read('внутренний-обмен-v1-повторный-диалог.пример.json');
// Структурные границы DTO; транспортные потоковые бюджеты требуют реализации.
const modelSchema=ajv.getSchema('urn:trading:analysis-response:v3');
const modelAtLimit=structuredClone(repeat.analysis.response);
modelAtLimit.reply='x'.repeat(50000);
if(!modelSchema(modelAtLimit)) throw new Error('граница строки модели');
for(const mutate of [
 x=>x.reply='x'.repeat(50001),
 x=>x.positions[0].fields[0].value='x'.repeat(50001),
 x=>x.positions[0].fields=Array.from({length:501},()=>structuredClone(x.positions[0].fields[0])),
 x=>x.questions=Array.from({length:101},()=>({text:'?',position_ids:[],source_ids:[],file_ids:[],draft_refs:[]})),
 x=>x.positions[0].fields[0].dialogue_ids=Array.from({length:21},(_,i)=>`00000000-0000-4000-8000-${String(i).padStart(12,'0')}`),
]) { const x=structuredClone(repeat.analysis.response); mutate(x); if(modelSchema(x)) throw new Error('принят превышенный структурный лимит модели'); }
const decisionSchema=ajv.getSchema('urn:trading:local-api:v3#/$defs/LocalDecision');
const evidenceSchema=ajv.getSchema('urn:trading:local-api:v3#/$defs/LocalEvidence');
const serverEvidenceSchema=ajv.getSchema('urn:trading:server-api:v3#/$defs/EvidenceV2');
function repeatBelongs(f) {
  const c=f.context, ids=new Set(c.selected_positions.map(p=>p.position_id)), qs=new Map(c.questions.map(q=>[q.id,q]));
  const j=f.application_journal, d=c.dialogue.find(d=>d.role==='user' && d.dialogue_id===j.dialogue_id);
  const positions=f.analysis.response.positions, auth=f.authorization;
  if (!contextSchema(c) || !analysisSchema(f.analysis) || !journalSchema(j) || !auth.task_access || auth.dialogue_id!==j.dialogue_id ||
      f.analysis.task_id!==c.task_id || f.analysis.run_id!==c.run_id || f.analysis.task_revision!==c.task_revision ||
      f.analysis.response.task_id!==c.task_id || f.analysis.response.task_revision!==c.task_revision || c.task_revision!==f.current_task_revision ||
      ids.size!==c.selected_positions.length || qs.size!==c.questions.length || new Set(c.dialogue.map(x=>x.dialogue_id)).size!==c.dialogue.length ||
      c.selected_positions.some(p=>f.current_position_revisions[p.position_id]!==p.position_revision || !p.source_ids.every(id=>c.message_versions.some(m=>m.source_version_id===id)) || !p.file_ids.every(id=>c.file_versions.some(v=>v.file_version_id===id))) ||
      c.questions.some(q=>q.position_ids.some(id=>!ids.has(id) || !auth.position_ids.includes(id))) ||
      c.dialogue.some(x=>x.position_ids.some(id=>!ids.has(id) || !auth.position_ids.includes(id)) ||
        x.question_ids.some(id=>!qs.has(id) || !auth.question_ids.includes(id) || qs.get(id).position_ids.some(p=>!x.position_ids.includes(p)))) ||
      j.run_id!==c.run_id || !d || !equal(j.question_ids,d.question_ids) || j.question_ids.some(id=>!auth.question_ids.includes(id)) ||
      positions.some(p=>!ids.has(p.position_id) || !auth.position_ids.includes(p.position_id) || p.fields.some(v=>v.source_type!=='unknown' || v.reference_id!==null || !v.uncertain || !v.dialogue_ids.length || v.dialogue_ids.some(id=>{const entry=c.dialogue.find(x=>x.dialogue_id===id); return !entry || entry.role!=='user' || !entry.position_ids.includes(p.position_id);})))) return false;
  const seen=new Set(), decisions=new Map(f.current_manual_decisions.map(d=>[d.decision_id,d]));
  if (decisions.size!==f.current_manual_decisions.length) return false;
  return c.manual_values.every(v=>{
    const d=decisions.get(v.decision_id), key=v.position_id+'|'+v.field+'|'+v.item_id;
    if (seen.has(key)) return false; seen.add(key);
    return ids.has(v.position_id) && auth.position_ids.includes(v.position_id) && d && decisionSchema(d) &&
      d.position_id===v.position_id &&
      d.subject.type==='field' && d.subject.field===v.field && d.subject.item_id===v.item_id &&
      (v.field==='terms.groups' ? v.item_id!==null : v.item_id===null) &&
      d.subject.value===v.value && ((d.subject.outcome==='set' && v.value!==null) || (d.subject.outcome==='clear' && v.value===null));
  });
}
function confirmationsMatch(f) {
  if (!repeatBelongs(f) || f.patch_task_revision!==f.current_patch_task_revision || f.manual_confirmations.length!==f.analysis.response.positions.length) return false;
  const seen=new Set();
  return f.manual_confirmations.every(({explicit_patch,operator_value,decision:d,evidence:e,server_evidence:se})=>{
    const p=f.analysis.response.positions.find(p=>p.position_id===d.position_id), v=p?.fields.find(v=>v.name===d.subject.field);
    const key=d.position_id+'|'+d.subject.field+'|'+d.subject.item_id;
    if (seen.has(key)) return false; seen.add(key);
    return explicit_patch===true && decisionSchema(d) && evidenceSchema(e) && serverEvidenceSchema(se) &&
      se.assertion_id===e.assertion_id && se.field===e.field && se.value===e.value && se.item_id===e.item_id &&
      se.source.type==='user' && se.source.reference_id===d.decision_id && se.source.decision_id===d.decision_id &&
      equal(se.source.scope,e.source.scope) && se.source.decided_at===e.source.decided_at && d.draft_revision===f.patch_position_revisions[d.position_id] &&
      d.subject.type==='field' && d.subject.outcome==='set' && d.subject.item_id===null && v && d.subject.value===operator_value &&
      e.field===d.subject.field && e.item_id===d.subject.item_id && e.value===d.subject.value && e.source.type==='user' &&
      e.source.decision_id===d.decision_id && equal(e.source.scope,[d.position_id]) && e.source.decided_at===d.decided_at;
  });
}
if(!repeatBelongs(repeat) || !confirmationsMatch(repeat) || repeat.context.questions.length!==2 || repeat.context.questions.some(q=>q.state!=='open')) throw new Error('повторный диалог или ручное подтверждение');
for(const mutate of [
 f=>f.current_task_revision='late', f=>f.current_position_revisions[f.returned_position_id]='late',
 f=>f.application_journal.dialogue_id='99999999-9999-4999-8999-999999999999',
 f=>f.context.questions[0].position_ids=['99999999-9999-4999-8999-999999999999'],
 f=>f.context.dialogue[1].question_ids=['99999999-9999-4999-8999-999999999999'],
 f=>f.application_journal.question_ids=[f.context.questions[1].id], f=>f.application_journal.run_id='99999999-9999-4999-8999-999999999999',
 f=>f.authorization.task_access=false, f=>f.authorization.position_ids=[], f=>f.authorization.question_ids=[],
 f=>f.analysis.response.positions[1].fields[0].dialogue_ids=[f.context.dialogue[3].dialogue_id], // реплика только для первой позиции
 f=>f.analysis.response.positions[0].fields[0].dialogue_ids=[f.context.dialogue[2].dialogue_id], // пустая область
 f=>f.analysis.response.positions[0].fields[0].dialogue_ids=[f.context.dialogue[0].dialogue_id], // реплика модели
 f=>f.analysis.response.positions[0].fields[0].dialogue_ids=['99999999-9999-4999-8999-999999999999'],
 f=>f.analysis.response.positions[0].fields[0].dialogue_ids=[],
 f=>delete f.analysis.response.positions[0].fields[0].dialogue_ids,
 f=>f.analysis.response.positions[0].fields[0].source_type='user',
 f=>f.analysis.response.positions[0].fields[0].uncertain=false,
 f=>f.analysis.response.positions[0].position_id='99999999-9999-4999-8999-999999999999',
 f=>f.context.dialogue[0].dialogue_id=f.context.dialogue[1].dialogue_id,
 f=>f.context.dialogue[1].position_ids=[f.context.selected_positions[0].position_id],
 f=>f.context.dialogue[2].position_ids=['99999999-9999-4999-8999-999999999999'],
 f=>delete f.context.dialogue[2].position_ids,
 f=>f.context.manual_values[0].item_id=f.context.manual_values[1].item_id,
 f=>f.context.manual_values[0].decision_id=f.context.manual_values[1].decision_id,
 f=>f.current_manual_decisions.shift(),
 f=>f.current_manual_decisions[0].subject.value='other',
 f=>delete f.context.manual_values[0].item_id,
 f=>f.context.manual_values.push(structuredClone(f.context.manual_values[0])),
]) { const f=structuredClone(repeat); mutate(f); if(repeatBelongs(f)) throw new Error('не отклонён поздний ответ или подмена диалога'); }
for(const mutate of [
 f=>f.manual_confirmations[0].explicit_patch=false,
 f=>f.manual_confirmations[1].operator_value='different',
 f=>f.current_patch_task_revision='late',
 f=>f.manual_confirmations[0].server_evidence.source.reference_id=f.context.dialogue[1].dialogue_id,
 f=>f.manual_confirmations[0].server_evidence.source.scope=[f.manual_confirmations[1].decision.position_id],
 f=>f.manual_confirmations[0].decision.subject.field='bank.bik',
 f=>f.manual_confirmations[0].decision.subject.value='other',
 f=>f.manual_confirmations[0].decision.subject.item_id='99999999-9999-4999-8999-999999999999',
 f=>f.manual_confirmations[0].decision.position_id=f.manual_confirmations[1].decision.position_id,
 f=>f.manual_confirmations[0].evidence.value='other',
 f=>f.manual_confirmations[0].evidence.source.scope=[f.manual_confirmations[1].decision.position_id],
 f=>f.manual_confirmations[0].evidence.source.decision_id=f.manual_confirmations[1].decision.decision_id,
 f=>f.manual_confirmations[0].evidence.source.decided_at='2026-11-22T13:00:00+01:00',
 f=>f.manual_confirmations[0].decision.draft_revision='late',
 f=>f.manual_confirmations.push(structuredClone(f.manual_confirmations[0])),
]) { const f=structuredClone(repeat); mutate(f); if(confirmationsMatch(f)) throw new Error('не отклонена подмена решения или Evidence'); }
// Проекция сохраняет область и проверенную идентичность; пустой список не расширяется.
const projectToModel = c => ({dialogue:c.dialogue.map(({dialogue_id,role,text,question_ids,position_ids})=>({dialogue_id,role,text,question_ids,position_ids})),
  manual_values:c.manual_values.map(({position_id,field,item_id,value,decision_id})=>({position_id,field,item_id,value,decision_id}))});
const projection=projectToModel(repeat.context);
if (!equal(projection.dialogue,repeat.context.dialogue) || !equal(projection.manual_values,repeat.context.manual_values) ||
    projection.dialogue[2].position_ids.length!==0 || !equal(projection.dialogue[3].position_ids,[repeat.context.selected_positions[0].position_id]) ||
    projection.manual_values[0].value!==projection.manual_values[1].value || projection.manual_values[0].item_id===projection.manual_values[1].item_id) throw new Error('потеря области или идентичности в проекции');
const general=structuredClone(repeat); general.context.dialogue[1].question_ids=[]; general.application_journal.question_ids=[];
if(!repeatBelongs(general) || !confirmationsMatch(general)) throw new Error('общая реплика без вопросов');
const ocrProjection=read('внутренний-обмен-v1-ocr-проекция.пример.json');
const partialUnknown = ocrProjection.failed_partial_unknown_total.extraction;
if (!extractionSchema(partialUnknown) || !extractionBelongs(flow.context, partialUnknown)) {
  throw new Error('достоверные страницы при неизвестном числе не приняты');
}
for (const mutate of [
  x => { x.document.pages[0].page_number = 0; },
  x => { x.document.pages[1].page_number = x.document.pages[0].page_number; },
  x => { x.document.total_pages = 1; },
  x => { x.document.sha256 = 'a'.repeat(64); },
]) {
  const result = structuredClone(partialUnknown);
  mutate(result);
  if (extractionSchema(result) && extractionBelongs(flow.context, result)) {
    throw new Error('принята подмена частичного документа');
  }
}

for (const [name, item] of Object.entries(ocrProjection)) {
  const x=item.extraction;
  if(!extractionSchema(x)) throw new Error('невалидный OCR пример '+name+': '+JSON.stringify(extractionSchema.errors));
  const causes=[x.error?.code,...(x.document?.issues || []),...(x.document?.pages || []).flatMap(p=>p.issues)].filter(Boolean);
  const state=x.outcome==='cancelled'?'cancelled':x.outcome==='failed'?(x.document?.status==='partial'?'partial':'failed'):(x.document?.status || 'failed');
  const priority = [
    'integrity_mismatch', 'file_missing', 'encrypted_file', 'corrupt', 'unsupported',
    'file_too_large', 'page_limit', 'pixel_limit', 'time_limit', 'memory_limit',
    'budget_exceeded', 'render_failed', 'ocr_failed', 'incomplete_read', 'resource_limit', 'timeout',
  ];
  const publicCode = {integrity_mismatch: 'hash_mismatch', corrupt: 'file_corrupt',
    unsupported: 'unsupported_format', ocr_failed: 'ocr_engine_error'};
  const reason = priority.find(cause => causes.includes(cause)) || 'internal_error';
  const code = ['cancelled', 'complete'].includes(state) ? null : publicCode[reason] || reason;
  if(state!==item.state || code!==item.error_code) throw new Error('неверная проекция OCR '+name);
}
console.log('OK: повторный диалог, поздний ответ, принадлежность документа и страниц, новые коды ошибок.');

// Публикуемый пример проверяется той же схемой, что и обмен.
const markdown=fs.readFileSync(path.join(dir,'../под-ТЗ/ФОРМЫ-ОБМЕНА-OCR-АНАЛИЗ.md'),'utf8');
const blocks=[...markdown.matchAll(/```json\n([\s\S]*?)\n```/g)].map(m=>JSON.parse(m[1]));
const published=blocks.filter(x=>x.outcome && x.document && x.prepared_pages);
if(published.length!==1 || !extractionSchema(published[0])) throw Error('Markdown ExtractionResult не соответствует схеме: '+JSON.stringify(extractionSchema.errors));
const render=ocrProjection.successful_ocr_render_failed;
if(!extractionSchema(render.extraction) || render.extraction.document.pages[0].ocr_state!=='complete' || !render.extraction.document.pages[0].issues.includes('render_failed') || render.state!=='partial' || render.error_code!=='render_failed') throw Error('Независимая ошибка отрисовки');
const invalidComplete=structuredClone(render.extraction.document); invalidComplete.status='complete';
if(ajv.getSchema('urn:trading:telegram-enrichment:v3#/$defs/OcrDocument')(invalidComplete)) throw Error('complete с ошибкой отрисовки принят');
const modelBlock = blocks.filter(block => block.outcome === 'completed' && block.response);
if (modelBlock.length !== 1 || !analysisSchema(modelBlock[0])) {
  throw Error('Markdown-пример ответа модели не соответствует v3: '+JSON.stringify(analysisSchema.errors));
}
console.log('OK: Markdown-примеры ExtractionResult и ответа модели, независимая ошибка отрисовки.');

// Связанный контрольный случай: открытый вопрос B в общем примере, затем явное решение.
const checkLocal = name => ajv.getSchema('urn:trading:local-api:v3#/$defs/' + name);
const openQuestion = flow.task_detail.questions[0];
const answerRequest = {expected_revision: flow.task_detail.task.revision,
  action: 'answer', reason: 'Сверено оператором', position_ids: openQuestion.position_ids};
const answerResult = {schema_version: 3, task_revision: 'r3',
  question: {...openQuestion, state: 'answered', blocking: false}};
const transition = {question_id: openQuestion.id, from_state: openQuestion.state,
  to_state: answerResult.question.state, reason: answerRequest.reason,
  position_ids: answerRequest.position_ids};
function validQuestionRoundtrip(request, result, event) {
  return checkLocal('QuestionTransitionRequest')(request)
    && checkLocal('QuestionTransitionResponse')(result)
    && checkLocal('QuestionTransitionEvent')(event)
    && request.expected_revision === flow.task_detail.task.revision
    && result.task_revision !== request.expected_revision
    && result.question.id === openQuestion.id && event.question_id === openQuestion.id
    && event.from_state === openQuestion.state && event.to_state === result.question.state
    && equal(request.position_ids, openQuestion.position_ids)
    && equal(event.position_ids, request.position_ids)
    && equal(result.question.position_ids, request.position_ids)
    && equal(result.question.source_refs, openQuestion.source_refs)
    && equal(result.question.file_refs, openQuestion.file_refs)
    && !flow.submit.position_ids.some(id => request.position_ids.includes(id));
}
if (!validQuestionRoundtrip(answerRequest, answerResult, transition)
    || validQuestionRoundtrip({...answerRequest, position_ids: []}, answerResult, transition)
    || validQuestionRoundtrip(answerRequest, answerResult, {...transition, question_id: flow.context.task_id})) {
  throw Error('Не согласованы вопрос второй позиции, его область и совместный пример записи');
}
const modelQuestion = {...flow.analysis.response.questions[0],
  text: 'Уточните БИК по каждой позиции',
  draft_refs: flow.analysis.response.positions.map(position => position.draft_ref)};
if (!analysisSchema({...flow.analysis, response: {...flow.analysis.response, questions: [modelQuestion]}})) {
  throw Error('Общий вопрос A/B не соответствует схеме ответа модели');
}
const positionsByDraft = new Map(flow.draft_mapping.map(row => [row.draft_ref, row.position_id]));
const questionIds = ['99999999-9999-4999-8999-999999999998', openQuestion.id];
const [questionA, questionB] = modelQuestion.draft_refs.map((draftRef, index) => ({
  ...openQuestion,
  id: questionIds[index],
  text: modelQuestion.text,
  position_ids: [positionsByDraft.get(draftRef)],
  source_refs: modelQuestion.source_ids,
  file_refs: modelQuestion.file_ids,
  blocking: true,
}));
if (!equal(questionA.position_ids, flow.submit.position_ids) ||
    !equal(questionB.position_ids, openQuestion.position_ids) || questionA.id === questionB.id) {
  throw Error('Общий вопрос модели не разнесён по локальным A и B');
}
const infoA = {...questionA, id: '99999999-9999-4999-8999-999999999997', blocking: false};
const beforeQuestions = [questionA, questionB, infoA];
const answerA = {...answerRequest, position_ids: questionA.position_ids};
const afterQuestions = beforeQuestions.map(q => q.id === questionA.id
  ? {...q, state: 'answered', blocking: false} : q);
const blockedPositions = questions => questions.filter(q => q.blocking).flatMap(q => q.position_ids);
if (![...beforeQuestions, ...afterQuestions].every(checkLocal('Question')) ||
    !checkLocal('QuestionTransitionRequest')(answerA) ||
    !equal(blockedPositions(afterQuestions), openQuestion.position_ids) ||
    afterQuestions.filter(q => q.state === 'open').length !== 2 ||
    !equal(afterQuestions[1], questionB) || !equal(afterQuestions[2], infoA)) {
  throw Error('Закрытие вопроса A затрагивает B либо смешивает блокирующий и информационный вопросы');
}
console.log('OK: отдельные вопросы A и B, точная блокировка и отрицательные подмены.');

// Связи в настольном сценарии PDF + три текста. Хранилище, сеть и конкурентность здесь не исполняются.
const lane = read('лента-pdf-три-сообщения.пример.json');
const sources = lane.materials;
const file = lane.selection.files[0];
const stateFor = (positionStates, version) => {
  const related = Object.entries(lane.positions).filter(([, position]) => position.sources.includes(version));
  if (related.some(([name]) => positionStates[name] === 'unknown')) return 'needs_reconciliation';
  return related.every(([name]) => positionStates[name] === 'saved') ? 'idle' : 'in_progress';
};
if (lane.selection.files.length !== 1 || lane.selection.texts.length !== 3 ||
    new Set(lane.selection.task_message_versions).size !== 4 ||
    !equal(lane.selection.task_message_versions, [file.parent_version_id, ...lane.selection.texts]) ||
    lane.selection.texts.includes(file.parent_version_id) ||
    !Object.values(sources).every(source => source.chat_id === lane.chat_id) ||
    !equal(lane.positions.A.documents, [file.id]) || lane.positions.B.documents.length ||
    !Object.values(lane.positions).every(position => position.sources.every(version => lane.selection.task_message_versions.includes(version)))) {
  throw Error('Выбор материалов или связь карточки с PDF не совпали');
}
for (const [states, view] of [[{A: 'saved', B: 'draft'}, lane.after_a], [{A: 'saved', B: 'unknown'}, lane.after_b_timeout]]) {
  for (const [name, state] of Object.entries(view)) {
    const work = stateFor(states, sources[name].source_version_id);
    if (!checkLocal('MessageVersionState')(state) || state.work_state !== work ||
        state.disposition_basis !== (work === 'idle' ? 'resolved_positions' : null)) {
      throw Error('Отметка не соответствует связанным позициям: ' + name);
    }
  }
}
const b = lane.positions.B;
if (lane.edit.message_id !== sources.b_text.message_id || lane.edit.old_version !== sources.b_text.source_version_id ||
    lane.selection.task_message_versions.includes(lane.edit.new_version) ||
    !checkLocal('MessageVersionState')(lane.edit.current_state) || lane.edit.current_state.work_state !== 'needs_reconciliation' ||
    lane.edit.current_state.disposition_basis !== null || lane.edit.prepare_on_old_snapshot !== 'snapshot_changed' ||
    lane.recovery.position_id !== b.id || lane.recovery.snapshot !== b.snapshot || !lane.recovery.idempotency_key ||
    lane.recovery.found_false !== 'unknown' || lane.recovery.matched_readback !== 'saved' || lane.recovery.new_submission_on_old_snapshot) {
  throw Error('Правка источника или сверка B не согласована с исходным снимком');
}
for (const [index, request] of lane.marks.entries()) {
  const response = lane.mark_results[index];
  const basis = {mark_processed: 'manual', not_offer: 'not_offer', reopen: null}[request.action];
  if (!checkLocal('MessageBatchDispositionRequest')(request) ||
      !checkLocal('MessageBatchDispositionResponse')(response) ||
      !equal(response.items.map(item => ({message_id: item.message_id, expected_source_version_id: item.source_version_id})), request.messages) ||
      !response.items.every(item => item.version_state.disposition_basis === basis)) {
    throw Error('Не согласованы кнопка массовой отметки и чтение точных версий');
  }
}
for (const example of lane.blocked_cases) {
  const selected = example.request.messages;
  if (!checkLocal('MessageBatchDispositionRequest')(example.request) ||
      !selected.every(item => Object.values(sources).some(source => source.message_id === item.message_id &&
        source.source_version_id === item.expected_source_version_id)) ||
      !selected.some(item => item.message_id === sources.b_text.message_id &&
        item.expected_source_version_id === example.current_version) ||
      !['in_progress', 'needs_reconciliation'].includes(lane[example.at].b_text.work_state) ||
      example.status !== 422 || example.code !== 'blocked' || example.effect !== 'none') {
    throw Error('Актуальная версия с открытой работой должна блокировать весь пакет');
  }
}
const uniqueMessages = request => new Set(request.messages.map(item => item.message_id)).size === request.messages.length;
if (!checkLocal('MessageBatchDispositionRequest')(lane.duplicate_message_batch)
    || uniqueMessages(lane.duplicate_message_batch) || !lane.marks.every(uniqueMessages)) {
  throw Error('Нельзя выбрать разные версии одного сообщения в одном пакете');
}
const reopen = lane.reopen_after_save;
if (!checkLocal('MessageBatchDispositionRequest')(reopen.request) ||
    ![reopen.before, reopen.after].every(checkLocal('MessageVersionState')) ||
    reopen.request.action !== 'reopen' || reopen.before.manual_mark !== 'manual' ||
    reopen.after.manual_mark !== null ||
    ![reopen.before, reopen.after].every(state => state.disposition === 'processed' && state.disposition_basis === 'resolved_positions')) {
  throw Error('Снятие ручной отметки отменило состояние, полученное из серверной записи');
}
const activeBefore = {...lane.after_a.b_text, manual_mark: 'manual'};
const activeAfter = {...activeBefore, manual_mark: null};
if (![activeBefore, activeAfter].every(checkLocal('MessageVersionState')) ||
    activeAfter.disposition !== 'unprocessed' || activeAfter.work_state !== 'in_progress') {
  throw Error('Снятие ручной отметки не должно закрывать незавершённую B');
}
const staleMark = lane.stale_mark;
if (!checkLocal('MessageBatchDispositionRequest')(staleMark.request) ||
    !staleMark.request.messages.some(item => item.message_id === staleMark.changed_message_id &&
      item.expected_source_version_id !== staleMark.current_version) ||
    staleMark.error !== 'snapshot_changed' || staleMark.effect !== 'none') {
  throw Error('Пакет с устаревшей версией должен быть отклонён целиком');
}
console.log('OK: PDF плюс три текста, A/B, правка, тайм-аут и массовые отметки в одном настольном сценарии.');
