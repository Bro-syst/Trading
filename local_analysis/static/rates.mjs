// Fixed-point arithmetic matches the v3 server's six-place decimal rules.
const SCALE = 1000000n;
function parse(value, kind) {
  const text = String(value ?? '').trim().replace(',', '.');
  if (!text) return null;
  const pattern = kind === 'markup' ? /^-?(?:0|[1-9][0-9]{0,5})(?:\.[0-9]{1,6})?$/ : kind === 'source' ? /^(?:0|[1-9][0-9]{0,5})(?:\.[0-9]{1,6})?$/ : /^(?:0|[1-9][0-9]{0,6})(?:\.[0-9]{1,6})?$/;
  if (!pattern.test(text)) return undefined;
  const negative = text.startsWith('-');
  const [whole, fraction = ''] = (negative ? text.slice(1) : text).split('.');
  const n = BigInt(whole) * SCALE + BigInt(fraction.padEnd(6, '0'));
  return negative ? -n : n;
}
function format(n) {
  const sign = n < 0n ? '-' : ''; if (n < 0n) n = -n;
  const fraction = String(n % SCALE).padStart(6, '0').replace(/0+$/, '');
  return sign + String(n / SCALE) + (fraction ? '.' + fraction : '');
}
export function checkRates(source, markup, final) {
  const a = parse(source, 'source'), b = parse(markup, 'markup'), c = parse(final, 'final');
  if ([a,b,c].includes(undefined)) return {message:'Некорректный формат ставки или наценки.'};
  if (a === null || b === null) return {message:''};
  const sum = a + b;
  if (sum < 0n) return {message:'Итоговая ставка получается отрицательной.'};
  const calculated = format(sum);
  if (c !== null && c !== sum) return {calculated, message:'Исходящая ставка не совпадает с суммой входящей ставки и наценки.'};
  return {calculated, message:''};
}
