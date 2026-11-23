// Синтетическая модель контракта, не реализация сервиса.
const assert = require('node:assert/strict');
const archive = new Map([
  ['a', {version: 'v1', available: true, counters: [1, 1, 1]}],
  ['b', {version: 'v1', available: true, counters: [0, 1, 0]}],
]);
const cache = new Map([['a', {value: structuredClone(archive.get('a')), expires: 15}]]);
function readChat(chat, requestedAt, startedAt, finishedAt, forced = false) {
  const cached = cache.get(chat);
  if (!forced && cached && requestedAt < cached.expires) return cached.value;
  if (forced && (startedAt < requestedAt || finishedAt - requestedAt >= 5)) return null;
  const value = archive.get(chat);
  return value.available ? structuredClone(value) : null;
}
const freshness = (observation, runVersion) =>
  observation === null ? 'unknown' : observation.version === runVersion ? 'current' : 'stale';
const counters = (observation, questions) => ({
  unseen: observation?.counters[0] ?? null,
  unanalysed: observation?.counters[1] ?? null,
  ready_positions: observation?.counters[2] ?? null,
  questions,
});

assert.equal(freshness(readChat('a', 0, 0, 0), 'v1'), 'current');
archive.set('a', {version: 'v2', available: true, counters: [2, 2, 0]});
assert.equal(freshness(readChat('a', 1, 1, 1), 'v1'), 'current');
const forced = readChat('a', 1, 2, 2, true);
assert.equal(freshness(forced, 'v1'), 'stale');
assert.deepEqual(counters(forced, 2), {unseen: 2, unanalysed: 2, ready_positions: 0, questions: 2});
assert.equal(freshness(readChat('a', 1, 2, 6, true), 'v1'), 'unknown');
assert.equal(freshness(readChat('a', 3, 2, 4, true), 'v1'), 'unknown'); // Нельзя присоединиться к уже начатому чтению.
assert.equal(freshness(readChat('a', 3, 4, 4, true), 'v1'), 'stale');
archive.get('a').available = false;
assert.deepEqual(counters(readChat('a', 4, 4, 4, true), 2),
  {unseen: null, unanalysed: null, ready_positions: null, questions: 2});
assert.deepEqual(counters(readChat('b', 4, 4, 4, true), 0),
  {unseen: 0, unanalysed: 1, ready_positions: 0, questions: 0});
archive.get('a').available = true;
assert.equal(counters(readChat('a', 5, 5, 5, true), 2).ready_positions, 0);
console.log('Синтетическая семантика свежести: TTL, возврат вкладки, очередь, таймаут и восстановление счётчиков');

// Только модель стыковки, не проверка атомарности будущего сервиса.
function joinOcr(task, run) {
  if (!task || !run || task.id !== run.task_id || task.run_id !== run.run_id ||
      task.ocr_result_revision === null || task.ocr_result_revision !== run.ocr_result_revision) return 'unknown';
  return 'consistent';
}
const taskOld = {id:'t', run_id:'run1', ocr_result_revision:'opaque-a'};
const runNew = {task_id:'t', run_id:'run1', ocr_result_revision:'opaque-b', state:'completed'};
assert.equal(joinOcr(taskOld, runNew), 'unknown'); // Старый частичный OCR задержался при завершении того же run.
assert.equal(joinOcr({...taskOld, ocr_result_revision:'opaque-b'}, runNew), 'consistent');
assert.equal(joinOcr({...taskOld, run_id:'run2', ocr_result_revision:'opaque-b'}, runNew), 'unknown');
assert.equal(joinOcr({...taskOld, run_id:null, ocr_result_revision:null}, runNew), 'unknown');
assert.equal(joinOcr(taskOld, null), 'unknown');
function boundedRead(pairs) {
  for (const pair of pairs.slice(0, 3)) if (joinOcr(...pair) === 'consistent') return 'consistent';
  return 'unknown';
}
assert.equal(boundedRead([[taskOld, runNew], [{...taskOld, ocr_result_revision:'opaque-b'}, runNew]]), 'consistent');
assert.equal(boundedRead([[taskOld, runNew], [taskOld, runNew], [taskOld, runNew], [{...taskOld, ocr_result_revision:'opaque-b'}, runNew]]), 'unknown');
console.log('Синтетическая стыковка OCR: задержка одного run, смена run и ограничение повторов; атомарность сервиса не испытана');
