import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {validateResponse} from '../../local_analysis/static/response-validation.mjs';
import * as validators from '../../local_analysis/static/response-validators.mjs';
import routes from '../../local_analysis/static/response-routes.mjs';

const fixtures = JSON.parse(readFileSync(new URL('../../Проект-локального-разбора/схемы/локальный-api-v3.примеры.json', import.meta.url)));
let checked = 0;
for (const fixture of fixtures) {
  if (!validators[fixture.schema]) continue;
  assert.equal(validators[fixture.schema](fixture.value ?? fixture.data), fixture.valid, fixture.name);
  checked++;
}
assert(checked > 50);
for (const [route, definition] of Object.entries(routes)) {
  const [method, pattern] = route.split(' ');
  const path = pattern.replace(/\{[^}]+\}/g, '123e4567-e89b-42d3-a456-426614174001');
  const fixture = fixtures.find(item => item.schema === definition && item.valid);
  assert(fixture, route);
  assert(validateResponse(method, path + '?cursor=test', (fixture.value ?? fixture.data)), route);
  assert(!validateResponse(method, path, {...(fixture.value ?? fixture.data), extra: true}), route + ' extra field');
}
const session = {schema_version: 3, authenticated: false, csrf_token: null};
assert(validateResponse('GET', '/session', session));
assert(!validateResponse('GET', '/session', {...session, authenticated: 'false'}));
assert(!validateResponse('GET', '/status', session));
assert(!validateResponse('GET', '/unknown', session));
assert(!validateResponse('POST', '/session', session));
const error = {code: 'stale_revision', request_id: '123e4567-e89b-42d3-a456-426614174001', fields: null};
assert(validateResponse('GET', '/session', error, false));
assert(!validateResponse('GET', '/session', {...error, request_id: 'bad'}, false));
assert(!validateResponse('GET', '/session', {...error, extra: 1}, false));
console.log(`Validated ${checked} fixtures and ${Object.keys(routes).length} routes`);
