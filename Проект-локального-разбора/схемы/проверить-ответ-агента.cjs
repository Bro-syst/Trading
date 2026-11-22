// Только синтаксис проекта: приём ответа дополнительно проверяет источники, версии и бизнес-условия.
const fs = require('fs');
const path = require('path');
const Ajv = require('ajv/dist/2020').default;
const schema = JSON.parse(fs.readFileSync(path.join(__dirname, 'ответ-агента.schema.json'), 'utf8'));
const fixtures = JSON.parse(fs.readFileSync(path.join(__dirname, 'ответ-агента.фикстуры.json'), 'utf8'));
const ajv = new Ajv({strict: true, allErrors: true});
require('./форматы.cjs').addFormats(ajv);
const validate = ajv.compile(schema);
let errors = 0;
for (const fixture of fixtures) {
  if (validate(fixture.value) !== fixture.valid) { errors++; console.error(validate.errors); }
}
console.log(`${fixtures.length - errors}/${fixtures.length} agent-response fixtures passed`);
process.exitCode = errors ? 1 : 0;
