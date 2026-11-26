'use strict';
const path = require('path');
const Ajv = require('../Проект-локального-разбора/схемы/node_modules/ajv/dist/2020');
const dir = '../Проект-локального-разбора/схемы/';
const ajv = new Ajv({allErrors:true, strict:false});
require(dir + 'форматы.cjs').addFormats(ajv);
for (const file of ['серверный-api.schema.json','ocr-dadata-v3.schema.json','серверный-api-v3.schema.json']) ajv.addSchema(require(dir + file));
const schema = require('./position-v4.schema.json'); ajv.addSchema(schema);
let failures = 0;
for (const f of require('./position-v4.fixtures.json')) {
  const v = ajv.compile({$ref:schema.$id+'#/$defs/'+f.definition}); const result = !!v(f.value);
  if (result !== f.valid) { failures++; console.error(f.name, v.errors); }
}
console.log(`Позиция v4: ${require('./position-v4.fixtures.json').length-failures}/${require('./position-v4.fixtures.json').length} ожиданий формы`);
if (failures) process.exitCode=1;
