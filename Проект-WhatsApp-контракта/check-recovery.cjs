'use strict';
// Executable contract example only: no server, network, database or durable journal.
const crypto = require('crypto');
const fs = require('fs');
const Ajv = require('../Проект-локального-разбора/схемы/node_modules/ajv/dist/2020');
const ajv = new Ajv({allErrors:true, strict:false});
require('../Проект-локального-разбора/схемы/форматы.cjs').addFormats(ajv);
const schema = require('./source-v2.schema.json'); ajv.addSchema(schema);
const fixtures = require('./fixtures.json');
const valid = (name, predicate = () => true) => fixtures.find(x => x.valid && x.definition === name && predicate(x.value)).value;
const lookupRequest = valid('request_wa-source-operation-get-v2');
const committed = valid('response_wa-source-operation-get-v2', x => x.payload.result.status === 'committed');
const unknown = valid('response_wa-source-operation-get-v2', x => x.payload.result.status === 'unknown');
const readRequest = valid('request_wa-source-event-get-v2');
const readResponse = valid('response_wa-source-event-get-v2');
const frozenBytes = fs.readFileSync(__dirname + '/frozen-registration.json');
const frozen = JSON.parse(frozenBytes);
const clone = x => JSON.parse(JSON.stringify(x));
const eq = (a,b) => require('util').isDeepStrictEqual(a,b);
const shape = (name, value) => !!ajv.getSchema(schema.$id + '#/$defs/' + name)(value);
const digest = bytes => crypto.createHash('sha256').update(bytes).digest('hex');
// Echoed key and instance are both checked; transport correlation and authorization remain necessary.
function reconcile(bytes, query, lookup, readQuery, read) {
  let request; try { request = JSON.parse(bytes); } catch { return 'blocked'; }
  if (!shape('request_wa-source-event-register-v2',request) ||
      !shape('request_wa-source-operation-get-v2',query) ||
      !shape('response_wa-source-operation-get-v2',lookup)) return 'blocked';
  const q=query.payload, lp=lookup.payload, f=request.payload, op=lp.result;
  if (q.instance_ref !== f.instance_ref || q.idempotency_key !== f.idempotency_key || lp.idempotency_key !== q.idempotency_key || lp.instance_ref !== f.instance_ref || op.status !== 'committed') return 'blocked';
  if (op.command !== request.command || op.operation_hash_profile !== 'frozen-request-bytes-sha256-v1' || op.operation_sha256 !== digest(bytes) ||
      !eq(op.event_identity, {observation:f.observation,event_key:f.event.event_key})) return 'blocked';
  if (!shape('request_wa-source-event-get-v2',readQuery) || !shape('response_wa-source-event-get-v2',read)) return 'blocked';
  const result=op.result, rq=readQuery.payload, rp=read.payload, r=rp.result;
  if (rq.instance_ref !== f.instance_ref || rp.instance_ref !== f.instance_ref || rq.event_id !== result.event_id ||
      r.event_id !== result.event_id || r.observation_id !== result.observation_id || r.source_version_id !== result.source_version_id ||
      r.event_revision !== result.event_revision || r.observation_state_revision !== result.observation_state_revision ||
      result.kind !== f.event.kind || result.event_key !== f.event.event_key || !eq(result.mapping,f.mapping) ||
      !eq(r.observation,f.observation) || !eq(r.mapping,f.mapping) || !eq(r.event,f.event)) return 'blocked';
  return 'source_verified'; // Not permission to confirm a position: recheck current source/mapping/preconditions separately.
}
const cases = [];
function run(name, expected, bytes, q, l, rq, r) { const got = reconcile(bytes,q,l,rq,r); if (got !== expected) throw Error(`${name}: ${got}`); cases.push(name); }
const good = () => [frozenBytes,clone(lookupRequest),clone(committed),clone(readRequest),clone(readResponse)];
run('committed and full readback','source_verified',...good());
run('unknown','blocked',frozenBytes,lookupRequest,unknown,readRequest,readResponse);
for (const [name,change] of [
 ['lookup key', a=>a[1].payload.idempotency_key='11111111-1111-4111-8111-111111111111'],
 ['echoed key', a=>a[2].payload.idempotency_key='11111111-1111-4111-8111-111111111111'],
 ['missing echoed key', a=>delete a[2].payload.idempotency_key],
 ['foreign instance', a=>a[2].payload.instance_ref='11111111-1111-4111-8111-111111111111'],
 ['hash', a=>a[2].payload.result.operation_sha256='0'.repeat(64)],
 ['identity', a=>a[2].payload.result.event_identity.observation.session_id='other'],
 ['result mapping', a=>a[2].payload.result.result.mapping.revision='r2'],
 ['read query id', a=>a[3].payload.event_id='11111111-1111-4111-8111-111111111111'],
 ['read event id', a=>a[4].payload.result.event_id='11111111-1111-4111-8111-111111111111'],
 ['read observation id', a=>a[4].payload.result.observation_id='11111111-1111-4111-8111-111111111111'],
 ['read source version', a=>a[4].payload.result.source_version_id='11111111-1111-4111-8111-111111111111'],
 ['read event revision', a=>a[4].payload.result.event_revision='2'],
 ['read state revision', a=>a[4].payload.result.observation_state_revision='2'],
 ['read mapping', a=>a[4].payload.result.mapping.revision='r2'],
 ['read event content', a=>a[4].payload.result.event.text='changed'],
 ['missing readback', a=>a[4]=null],
 ['byte difference', a=>a[0]=Buffer.concat([a[0],Buffer.from(' ')])],
]) { const a=good(); change(a); run(name,'blocked',...a); }
console.log(`${cases.length}/${cases.length} synthetic recovery/readback cases passed`);
