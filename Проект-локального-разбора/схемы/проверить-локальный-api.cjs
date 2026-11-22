// Нужен Ajv 8; не запускает API и не обрабатывает реальные данные.
const fs = require('fs');
const path = require('path');
const Ajv = require('ajv/dist/2020').default;
const dir = __dirname;
const server = JSON.parse(fs.readFileSync(path.join(dir, 'серверный-api.schema.json'), 'utf8'));
const local = JSON.parse(fs.readFileSync(path.join(dir, 'локальный-api.schema.json'), 'utf8'));
const fixtures = JSON.parse(fs.readFileSync(path.join(dir, 'локальный-api.фикстуры.json'), 'utf8'));
const ajv = new Ajv({strict: false, allErrors: true, validateFormats: true});
require('./форматы.cjs').addFormats(ajv);
ajv.addSchema(server);
let fails = 0;
for (const name of Object.keys(local.$defs)) {
  try { ajv.compile({$schema: local.$schema, $defs: local.$defs, $ref: '#/$defs/' + name}); }
  catch (e) { fails++; console.error('definition:', name, e.message); }
}
for (const [name, route] of Object.entries(local['x-routes'])) {
  for (const field of ['request', 'response', 'query']) {
    if (route[field] && !local.$defs[route[field].split('/').pop()]) {
      fails++; console.error('missing definition:', name, field, route[field]);
    }
  }
  if (name !== 'GET /files/{file_id}/preview' && !route.response) {
    fails++; console.error('missing response:', name);
  }
}
const positive = new Set();
for (const fixture of fixtures) {
  const validate = ajv.compile({$schema: local.$schema, $defs: local.$defs, $ref: '#/$defs/' + fixture.schema});
  const actual = validate(fixture.data);
  if (actual !== fixture.valid) { fails++; console.error('fixture:', fixture.schema, validate.errors); }
  if (actual && fixture.valid) positive.add(fixture.schema);
}
for (const field of ['request', 'response', 'query']) {
  const applicable = Object.entries(local['x-routes']).filter(([, route]) => route[field]);
  const missing = applicable.filter(([, route]) => !positive.has(route[field].split('/').pop()));
  console.log(`${field}: ${applicable.length - missing.length}/${applicable.length} routes with positive structural fixture`);
  if (missing.length) { fails++; console.error('uncovered:', missing.map(([name]) => name).join(', ')); }
}
console.log('Binary preview is excluded; schema fixtures do not test service semantics.');
console.log(`${Object.keys(local.$defs).length} definitions, ${Object.keys(local['x-routes']).length} routes, ${fixtures.length} fixtures; errors: ${fails}`);
process.exitCode = fails ? 1 : 0;
