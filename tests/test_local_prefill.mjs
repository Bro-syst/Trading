import assert from 'node:assert/strict';
import {highlightParts, normalize, planPrefill} from '../local_analysis/static/prefill.mjs';

// Values are brought to the formats the service accepts on save.
assert.deepEqual(normalize('invoice.amount', '5 540 070₽'), {value: '5540070', ok: true});
assert.deepEqual(normalize('invoice.amount', '1 000,50 руб.'), {value: '1000.50', ok: true});
assert.deepEqual(normalize('terms.source_rate', '7,5%'), {value: '7.5', ok: true});
assert.deepEqual(normalize('terms.source_rate', '07,5'), {value: '07,5', ok: false});
assert.deepEqual(normalize('terms.markup_pp', '-0,5 п.п.'), {value: '-0.5', ok: true});
assert.deepEqual(normalize('bank.account', '40702 810 7057 1000 0378'), {value: '40702810705710000378', ok: true});
assert.deepEqual(normalize('bank.bik', '041203602'), {value: '041203602', ok: true});
assert.deepEqual(normalize('bank.bik', '0412'), {value: '0412', ok: false});
assert.deepEqual(normalize('company.inn', 'ИНН 4826139275'), {value: '4826139275', ok: true});
assert.deepEqual(normalize('invoice.date', '16.11.2026'), {value: '2026-11-16', ok: true});
assert.deepEqual(normalize('invoice.date', '31.02.2026'), {value: '31.02.2026', ok: false});
assert.deepEqual(normalize('invoice.date', '2026-11-16'), {value: '2026-11-16', ok: true});
assert.deepEqual(normalize('terms.color', 'Зелёный'), {value: 'green', ok: true});
assert.deepEqual(normalize('terms.delivery_day_type', 'рабочие'), {value: 'working', ok: true});
assert.deepEqual(normalize('company.name', '  ООО «Терминал Ильинка» '), {value: 'ООО «Терминал Ильинка»', ok: true});

const claim = (name, value, extra = {}) => ({name, value, source_type: 'message', reference_id: 's', excerpt: null, page: null, uncertain: false, dialogue_ids: [], ...extra});
const keys = ['company.name', 'company.inn', 'invoice.amount', 'terms.source_rate', 'client_text', 'terms.groups', 'bank.bik'];
const plan = planPrefill([
  claim('company.name', 'ООО «Терминал Ильинка»'),
  claim('company.inn', '4826139275'),
  claim('company.inn', 'ИНН 4826139275'),
  claim('invoice.amount', '5 540 070₽'),
  claim('terms.source_rate', '7,5%', {uncertain: true}),
  claim('bank.bik', '0412'),
  claim('client_text', 'не угадываем'),
  claim('terms.groups', 'x'),
  claim('invoice.number', '421'),
  claim('company.kpp', null),
], keys);
assert.equal(plan.get('company.name').state, 'ok');
assert.equal(plan.get('company.name').claim.value, 'ООО «Терминал Ильинка»');
// Two spellings of one value are not a conflict, and the exact candidate stays attached.
assert.equal(plan.get('company.inn').state, 'ok');
assert.equal(plan.get('company.inn').value, '4826139275');
assert.equal(plan.get('company.inn').changed, false);
// A changed value is filled without the source link: the service accepts only exact candidates.
assert.deepEqual([plan.get('invoice.amount').state, plan.get('invoice.amount').value, plan.get('invoice.amount').changed], ['ok', '5540070', true]);
assert.deepEqual([plan.get('terms.source_rate').state, plan.get('terms.source_rate').value], ['uncertain', '7.5']);
assert.deepEqual([plan.get('bank.bik').state, plan.get('bank.bik').value], ['check', '0412']);
for (const absent of ['client_text', 'terms.groups', 'invoice.number', 'company.kpp']) assert.equal(plan.has(absent), false, absent);

// Different values for one field are left to the operator.
const conflict = planPrefill([claim('company.inn', '4826139275'), claim('company.inn', '7707083893')], ['company.inn']).get('company.inn');
assert.equal(conflict.state, 'conflict');
assert.equal(conflict.value, '');
assert.deepEqual(conflict.alternatives.map(item => item.value), ['4826139275', '7707083893']);

// The source text is shown once, with the recognised fragments marked.
const text = 'ООО «Терминал Ильинка»\nИНН 4826139275\nКПП 302501001\nСумма 5 540 070₽';
assert.deepEqual(highlightParts(text, ['ИНН 4826139275', 'Сумма 5 540 070₽', 'нет такого', 'x', null]).filter(part => part.mark).map(part => part.text),
  ['ИНН 4826139275', 'Сумма 5 540 070₽']);
assert.equal(highlightParts(text, ['ИНН 4826139275']).map(part => part.text).join(''), text);
assert.deepEqual(highlightParts(text, ['ИНН 4826', '4826139275']).filter(part => part.mark).map(part => part.text), ['ИНН 4826139275']);
assert.deepEqual(highlightParts('', ['abc']), [{text: '', mark: false}]);
console.log('prefill: formats, conflicts, exact source links and fragment highlighting passed');

// VAT wordings become items of the portal's list; anything unclear is flagged, not guessed.
import {VAT_VALUES, vatValue} from '../local_analysis/static/prefill.mjs';
assert.deepEqual(VAT_VALUES, ['НДС 22%', 'НДС 20%', 'НДС 10%', 'НДС 7%', 'НДС 5%', 'НДС 0%', 'Безотчёт', 'Без НДС', 'не указан']);
for (const [raw, expected] of [['Без НДС', 'Без НДС'], ['без ндс', 'Без НДС'], ['НДС 20%', 'НДС 20%'], ['в т.ч. НДС 20%', 'НДС 20%'], ['20% НДС', 'НДС 20%'],
  ['НДС 22 %', 'НДС 22%'], ['безотчет', 'Безотчёт'], ['Безотчёт', 'Безотчёт'], ['не указан', 'не указан'], ['НДС не облагается', 'Без НДС'], ['НДС 18%', null], ['с ндс', null], ['', null]]) {
  assert.equal(vatValue(raw), expected, String(raw));
}
assert.deepEqual(normalize('terms.vat_condition', 'Без НДС'), {value: 'Без НДС', ok: true});
assert.deepEqual(normalize('terms.company_vat', 'НДС 10 %'), {value: 'НДС 10%', ok: true});
assert.deepEqual(normalize('terms.vat_condition', 'с НДС'), {value: 'с НДС', ok: false});
console.log('prefill: VAT list passed');

// Only the wording of the price was recognised: the incoming rate is taken from it, marked for checking.
const derived = planPrefill([claim('terms.source_rate_original', '7,5%', {uncertain: true, excerpt: 'Цена 7,5%'})], ['terms.source_rate', 'terms.source_rate_original']);
assert.deepEqual([derived.get('terms.source_rate').state, derived.get('terms.source_rate').value, derived.get('terms.source_rate').claim, derived.get('terms.source_rate').excerpt], ['uncertain', '7.5', null, 'Цена 7,5%']);
assert.equal(derived.get('terms.source_rate_original').value, '7,5%');
// A real rate claim wins, and wording that is not a plain percentage is not turned into a rate.
assert.equal(planPrefill([claim('terms.source_rate', '8'), claim('terms.source_rate_original', '7,5%')], ['terms.source_rate', 'terms.source_rate_original']).get('terms.source_rate').value, '8');
assert.equal(planPrefill([claim('terms.source_rate_original', '7,5% + 1')], ['terms.source_rate', 'terms.source_rate_original']).has('terms.source_rate'), false);
console.log('prefill: incoming rate from the price wording passed');

// Delivery wordings become items of the card's list ("Выдача"); anything unclear is flagged, not guessed.
import {DELIVERY_VALUES, deliveryValue} from '../local_analysis/static/prefill.mjs';
assert.deepEqual(DELIVERY_VALUES, ['День в день', 'Следующий день', 'Через день', '3 - 4 дня']);
for (const [raw, expected] of [['День в день', 'День в день'], ['в тот же день', 'День в день'], ['сегодня', 'День в день'], ['Следующий день', 'Следующий день'],
  ['на следующий день', 'Следующий день'], ['завтра', 'Следующий день'], ['Т+1', 'Следующий день'], ['Через день', 'Через день'], ['через 1 день', 'Через день'],
  ['послезавтра', 'Через день'], ['Т+2', 'Через день'], ['3 - 4 дня', '3 - 4 дня'], ['3-4 дня', '3 - 4 дня'], ['3–4 дня', '3 - 4 дня'], ['три-четыре дня', '3 - 4 дня'],
  ['скоро', null], ['5 дней', null], ['', null]]) {
  assert.equal(deliveryValue(raw), expected, String(raw));
}
assert.deepEqual(normalize('terms.delivery_original', 'на следующий день'), {value: 'Следующий день', ok: true});
assert.deepEqual(normalize('terms.delivery_original', 'как договоримся'), {value: 'как договоримся', ok: false});
console.log('prefill: delivery list passed');
