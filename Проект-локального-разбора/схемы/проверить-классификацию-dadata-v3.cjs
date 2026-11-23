// Проверка проектных векторов и таблицы решений. Приложение и DaData не вызываются.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const Ajv2020 = require('ajv/dist/2020').default;
const read = name => JSON.parse(fs.readFileSync(path.join(__dirname, name), 'utf8'));
const schema = read('ocr-dadata-v3.schema.json');
const ajv = new Ajv2020({strict: false});
require('./форматы.cjs').addFormats(ajv);
ajv.addSchema(schema);
const identity = ajv.getSchema(schema.$id + '#/$defs/CompanyIdentity');
const candidate = ajv.getSchema(schema.$id + '#/$defs/DadataCandidate');
const {vectors} = read('dadata-классификация.векторы.json');

function comparableName(value) {
  return value === null || /^ *$/.test(value) ? null : value.normalize('NFC');
}

function classify(reference, item) {
  const fields = ['inn', 'name', 'kpp', 'ogrn'];
  let missing = false;
  for (const field of fields) {
    const expected = field === 'name' ? comparableName(reference.name) : reference[field];
    const actual = field === 'name' ? comparableName(item.name) : item[field];
    if (expected === null) continue;
    if (actual !== null && actual !== expected) return 'conflict';
    missing ||= actual === null;
  }
  return missing ? 'partial' : 'exact';
}

for (const vector of vectors) {
  assert(vector.transport_state === 'ok' && vector.candidates.length > 0, vector.id);
  assert(identity(vector.identity_snapshot), vector.id);
  assert.notEqual(vector.identity_snapshot.inn, null, vector.id);
  assert(vector.candidates.every(item => candidate(item)), vector.id);
  const classes = vector.candidates.map(item => classify(vector.identity_snapshot, item));
  assert.deepEqual(classes, vector.candidate_classes, vector.id);
  const count = classes.filter(result => result === 'exact').length;
  const status = classes.includes('partial') || count > 1 ? 'ambiguous' : count === 1 ? 'match' : 'mismatch';
  assert.equal(status, vector.expected_status, vector.id);
  assert.equal(vector.expected_selected_candidate_index, null, vector.id);
  assert.equal(vector.expected_selection_reason, null, vector.id);
}
console.log(`Синтетическая таблица DaData: ${vectors.length} векторов`);
