// Проверка только формы синтетических данных; сервисы и реальные файлы не затрагиваются.
const fs = require('fs');
const path = require('path');
const crypto = require('crypto');
const Ajv = require('ajv/dist/2020').default;
const dir = __dirname;
const read = name => JSON.parse(fs.readFileSync(path.join(dir, name), 'utf8'));
const oldServer = read('серверный-api.schema.json');
const server = read('серверный-api-v3.schema.json');
const local = read('локальный-api-v3.schema.json');
const enrichment = read('ocr-dadata-v3.schema.json');
const agent = read('ответ-агента-v3.schema.json');
const fixtures = read('сквозной-v3.фикстуры.json');
const ajv = new Ajv({strict: false, allErrors: true, validateFormats: true});
require('./форматы.cjs').addFormats(ajv);
for (const item of [oldServer, enrichment, server, local, agent]) ajv.addSchema(item);
const roots = {oldServer, server, local, agent};
let failed = 0;
for (const item of fixtures.cases) {
  const schema = roots[item.schema];
  const validate = ajv.getSchema(item.definition ? `${schema.$id}#/$defs/${item.definition}` : schema.$id);
  if (!validate) { console.error(item.name, 'нет определения'); failed++; continue; }
  const actual = validate(item.data);
  if (actual !== item.valid) { console.error(item.name, 'ожидание:', item.valid, 'факт:', actual, JSON.stringify(validate.errors)); failed++; }
}
// Проверяем только связи объектов в этом вымышленном примере, а не поведение сервиса.
const byName = name => fixtures.cases.find(item => item.name === name).data;
function checkFlow(detail, prepare, command, readback, model, lookup, registration) {
  const position = prepare.snapshot.positions[0];
  const payload = command.payload;
  const stored = readback.position;
  const source = position.sources[0].local_source_version_id;
  const file = position.files[0].local_attachment_version_id;
  const mapping = fixtures.id_mapping;
  const serverSource = mapping.server_source_version_id;
  const serverFile = mapping.server_attachment_version_id;
  const fileBytes = fs.readFileSync(path.join(dir, fixtures.file_fixture));
  const fileHash = crypto.createHash('sha256').update(fileBytes).digest('hex');
  const assessment = position.enrichment.dadata_assessment;
  const fileDecision = position.decisions.find(d => d.subject.type === 'document_link');
  return source === mapping.local_source_version_id && file === mapping.local_attachment_version_id &&
    registration.payload.event.attachments[0].sha256 === fileHash && registration.payload.event.attachments[0].size === fileBytes.length &&
    position.files[0].sha256 === fileHash && payload.documents[0].sha256 === fileHash && stored.documents[0].link.sha256 === fileHash &&
    registration.payload.event.attachments[0].attachment_version_id === serverFile &&
    registration.payload.event.text === 'пример' &&
    detail.positions.length === 2 && detail.positions[1].status === 'needs_review' &&
    model.positions.length === 2 && model.positions.every(p => p.source_ids.includes(source) && p.file_ids.includes(file)) &&
    detail.questions[0].file_refs.includes(file) && detail.ocr_documents[0].file_version_id === file &&
    payload.position_id === position.position_id && stored.summary.position_id === position.position_id &&
    payload.enrichment.position_id === position.position_id && stored.enrichment.position_id === position.position_id &&
    position.draft_revision === payload.enrichment.position_revision &&
    assessment.position_id === position.position_id && assessment.position_revision === position.draft_revision &&
    assessment.target_instance_ref === prepare.snapshot.target.instance_ref &&
    assessment.lookup_request_id === lookup.payload.request_id &&
    assessment.identity_snapshot.inn === lookup.payload.identifiers.inn &&
    position.card.company.inn === payload.card.company.inn && payload.card.company.inn === stored.card.company.inn &&
    position.enrichment.company.ogrn === stored.enrichment.company.ogrn &&
    payload.source_links[0].source_version_id === serverSource && stored.source_links[0].link.source_version_id === serverSource &&
    payload.documents[0].attachment_version_id === serverFile && stored.documents[0].link.attachment_version_id === serverFile &&
    !!fileDecision && position.files[0].decision_id === fileDecision.decision_id &&
    payload.documents[0].decision_id === fileDecision.decision_id &&
    payload.decisions.some(d => d.decision_id === fileDecision.decision_id) &&
    stored.current_decisions.some(d => d.decision_id === fileDecision.decision_id) &&
    payload.confirmation.snapshot_id === prepare.snapshot.id &&
    payload.confirmation.snapshot_hash === prepare.snapshot.hash;
}
const flow = [byName('task_two_positions_and_question'), byName('prepare_one_position'),
  byName('confirm_first_position'), byName('server_readback'), byName('model_analysis'), byName('dadata_lookup'), byName('register_source')];
if (!checkFlow(...flow)) { console.error('Нарушены связи положительного примера'); failed++; }
for (const mutation of [
  a => { a[2].payload.position_id = '00000099-1111-4111-8111-000000000099'; },
  a => { a[3].position.documents[0].link.attachment_version_id = '00000099-1111-4111-8111-000000000099'; },
  a => { a[1].snapshot.positions[0].enrichment.dadata_assessment.target_instance_ref = '00000099-1111-4111-8111-000000000099'; }
]) {
  const changed = JSON.parse(JSON.stringify(flow));
  mutation(changed);
  if (checkFlow(...changed)) { console.error('Не обнаружено нарушение связи'); failed++; }
}
console.log(`Сквозные структурные фикстуры: ${fixtures.cases.length}, связанных примеров: 1, искусственных нарушений связей: 3, ошибок ожидания: ${failed}. Файловые байты и ID из mapping проверены; прочие бизнес-правила и поведение сервисов не проверены.`);
process.exitCode = failed ? 1 : 0;
