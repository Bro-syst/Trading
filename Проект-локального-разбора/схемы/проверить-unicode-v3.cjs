// Один контрольный вектор порядка ключей: не полная межъязыковая реализация JSON.
const crypto = require('crypto');
const values = {'😀': 'emoji', '\ue000': 'bmp', 'Ё': 'кириллица'};
const cmp = (a,b) => {
  const x = Array.from(a, c => c.codePointAt(0));
  const y = Array.from(b, c => c.codePointAt(0));
  for (let i=0; i<Math.min(x.length,y.length); i++) if (x[i]!==y[i]) return x[i]-y[i];
  return x.length-y.length;
};
const text = '{' + Object.keys(values).sort(cmp).map(k => JSON.stringify(k)+':'+JSON.stringify(values[k])).join(',') + '}';
const expected = '{"Ё":"кириллица","\ue000":"bmp","😀":"emoji"}';
const hash = crypto.createHash('sha256').update(text, 'utf8').digest('hex');
if (text !== expected || hash !== '3232b3a389479dfacd64964d172b2977e62dbd7b4823a3fef9aca5a9c8a6e41f') throw new Error('Порядок или UTF-8 не совпадает с вектором Python');
console.log('OK: Python/JavaScript Unicode BMP и non-BMP, 1 вектор; остальные правила не проверяются.');
