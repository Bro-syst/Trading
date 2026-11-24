import assert from 'node:assert/strict';
import {automaticBankDecision, bankKeyStatus, bankNote} from '../local_analysis/static/bank-check.mjs';

// The same rule as web_core.bank_key_status (the key only), checked on the account from a real request.
assert.equal(bankKeyStatus('041203602', '40702810705710000378'), 'valid');
assert.equal(bankKeyStatus('041203602', '40702810705710000379'), 'invalid');
assert.equal(bankKeyStatus('041203602', '30101810500000000602'), 'unsupported');
for (const [bik, account] of [['', ''], ['04120360', '40702810705710000378'], ['041203602', '4070281070571000037'], [null, undefined], ['04120360x', '40702810705710000378']]) {
  assert.equal(bankKeyStatus(bik, account), 'unchecked', String(bik));
}
assert.deepEqual(bankNote('041203602', '40702810705710000378'), {state: 'valid', tone: 'ok', text: 'Ключ счёта совпадает.'});
assert.equal(bankNote('041203602', '40702810705710000379').tone, 'warn');
assert.match(bankNote('041203602', '40702810705710000379').text, /не блокируется/);
assert.match(bankNote('', '').text, /когда введены БИК/);

// A saved mismatch or unsupported account gets one automatic decision; nothing else does.
const when = new Date('2026-11-24T12:00:00Z');
const base = {bik: '041203602', account: '40702810705710000379', decision: null};
const decision = automaticBankDecision({...base, check: 'invalid'}, when);
assert.deepEqual([decision.kind, decision.actor_ref, decision.bik, decision.account, decision.decided_at], ['mismatch_reviewed', 'local-operator', '041203602', '40702810705710000379', '2026-11-24T12:00:00.000Z']);
assert.ok(decision.reason.trim() && decision.source.trim());
assert.equal(automaticBankDecision({...base, check: 'unsupported'}, when).kind, 'unsupported_reviewed');
assert.equal(automaticBankDecision({...base, check: 'valid'}, when), null);
assert.equal(automaticBankDecision({...base, check: 'unchecked'}, when), null);
assert.equal(automaticBankDecision({...base, check: 'invalid', decision: {kind: 'mismatch_reviewed'}}, when), null);
assert.equal(automaticBankDecision({bik: null, account: null, check: 'invalid', decision: null}, when), null);
assert.equal(automaticBankDecision(null, when), null);
console.log('bank check: key rule, note and automatic decision passed');
