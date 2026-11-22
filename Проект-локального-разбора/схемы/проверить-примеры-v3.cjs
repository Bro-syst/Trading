// Проверка проектных JSON-схем и синтетических случаев, не прикладная логика.
const fs = require('fs');
const path = require('path');
const Ajv = require('ajv/dist/2020').default;
const read = name => JSON.parse(fs.readFileSync(path.join(__dirname, name), 'utf8'));
const ajv = new Ajv({strict: false, allErrors: true});
require('./форматы.cjs').addFormats(ajv);
const schemas = [
  'серверный-api.schema.json', 'ocr-dadata-v3.schema.json',
  'серверный-api-v3.schema.json', 'локальный-api-v3.schema.json',
  'ответ-агента-v3.schema.json'
].map(read);
for (const schema of schemas) ajv.addSchema(schema);
let failures = 0, count = 0;
for (const [file, index] of [
  ['серверный-api-v3.примеры.json', 2], ['локальный-api-v3.примеры.json', 3],
  ['ответ-агента-v3.примеры.json', 4], ['ocr-dadata-v3.случаи.json', 1]
]) {
  for (const item of read(file)) {
    const name = item.definition || item.schema;
    const validate = ajv.getSchema(schemas[index].$id + (name ? '#/$defs/' + name : ''));
    if (!validate) { console.error(file, name, 'нет схемы'); failures++; continue; }
    const actual = validate(item.value ?? item.data);
    count++;
    if (actual !== item.valid) {
      failures++;
      console.error(file, item.name || item.case || name, JSON.stringify(validate.errors));
    }
  }
}
console.log(`Выборочные примеры v3: ${count}, несовпадений: ${failures}`);
if (failures) process.exitCode = 1;
