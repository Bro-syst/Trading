'use strict';
const Ajv = require('../Проект-локального-разбора/схемы/node_modules/ajv/dist/2020');
const formats = require('../Проект-локального-разбора/схемы/форматы.cjs');
const schema = require('./source-v2.schema.json');
const fixtures = require('./fixtures.json');
const ajv = new Ajv({allErrors:true, strict:false});
formats.addFormats(ajv);
ajv.addSchema(schema);
let failed = 0;
for (const f of fixtures) {
  const validate = ajv.compile({$ref:schema.$id + '#/$defs/' + f.definition});
  const actual = !!validate(f.value);
  if (actual !== f.valid) { failed++; console.error(f.definition, f.description || '', validate.errors); }
}
console.log(`${fixtures.length - failed}/${fixtures.length} schema fixtures matched expectations`);
if (failed) process.exitCode = 1;
