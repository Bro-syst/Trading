import assert from 'node:assert/strict';
import {validateResponse} from '../local_analysis/static/response-validation.mjs';
const value = {schema_version: 3, state: 'queued', observed_at: '2026-11-26T12:00:00+00:00', pending_update_count: 2, last_error_at: null};
assert.equal(validateResponse('GET', '/telegram-health', value), true);
for (const invalid of [{...value, url: 'secret'}, {...value, state:'works'}, {...value, pending_update_count:-1}, {...value, observed_at:'bad'}, {...value, schema_version:4}]) assert.equal(validateResponse('GET','/telegram-health',invalid), false);
assert.equal(validateResponse('GET', '/diagnostics', value), false);
console.log('Telegram health response validation passed');
