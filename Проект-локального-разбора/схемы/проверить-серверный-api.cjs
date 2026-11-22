// Требуется Ajv 8; форматы проверяются локальным модулем форматы.cjs.
const fs = require('fs');
const path = require('path');
const Ajv = require('ajv/dist/2020').default;
const schema = JSON.parse(fs.readFileSync(path.join(__dirname, 'серверный-api.schema.json'), 'utf8'));
const fixtures = JSON.parse(fs.readFileSync(path.join(__dirname, 'серверный-api.фикстуры.json'), 'utf8'));
const ajv = new Ajv({strict: false, allErrors: true, validateFormats: true});
require('./форматы.cjs').addFormats(ajv);
ajv.addSchema(schema);
ajv.getSchema(schema.$id);
for (const name of Object.keys(schema.$defs)) ajv.getSchema(schema.$id + '#/$defs/' + name);
let failures = 0;
for (const fixture of fixtures) {
  const pointer = fixture.definition === 'root' ? '' : '#/$defs/' + fixture.definition;
  const validate = ajv.getSchema(schema.$id + pointer);
  const actual = validate(fixture.value);
  if (actual !== fixture.valid) { failures++; console.error(fixture.name, validate.errors); }
}
for (const name of Object.keys(schema.$defs).filter(n => n.startsWith('request_') || n.startsWith('response_'))) {
  for (const valid of [true, false]) {
    if (!fixtures.some(f => f.definition === name && f.valid === valid)) { failures++; console.error(`Missing ${valid ? 'positive' : 'negative'} fixture for ${name}`); }
  }
}
console.log(`${fixtures.length - failures}/${fixtures.length} fixtures passed; date/time format validation: enabled (project profile)`);
process.exitCode = failures ? 1 : 0;
