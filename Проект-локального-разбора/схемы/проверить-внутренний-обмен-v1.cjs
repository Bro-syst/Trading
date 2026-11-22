// Проверка синтетических внутренних форм: не код приложения и не вызов сервисов.
const fs = require('fs'), path = require('path'), crypto = require('crypto'), {isDeepStrictEqual} = require('util');
const Ajv = require('ajv/dist/2020').default;
const dir = __dirname, read = name => JSON.parse(fs.readFileSync(path.join(dir, name), 'utf8'));
const ajv = new Ajv({strict:false, allErrors:true});
require('./форматы.cjs').addFormats(ajv);
for (const name of ['серверный-api.schema.json','ocr-dadata-v3.schema.json','серверный-api-v3.schema.json','локальный-api-v3.schema.json','ответ-агента-v3.schema.json','внутренний-обмен-v1.schema.json']) ajv.addSchema(read(name));
const schema = ajv.getSchema('urn:trading:internal-exchange:v1');
const contextSchema = ajv.getSchema('urn:trading:internal-exchange:v1#/$defs/RunContext');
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
