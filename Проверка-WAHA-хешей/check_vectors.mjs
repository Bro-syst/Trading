import {createHash} from 'node:crypto';
import {readFileSync} from 'node:fs';

// Independent experimental canonicalizer: no numeric JSON.parse or floating point.
const MAX_BYTES = 900000, MAX_DEPTH = 64, MAX_DIGITS = 4096, MAX_TOKENS = 100000;
const fail = m => { throw new Error(m); };
function scalar(s) {
  for (let i=0;i<s.length;i++) { const c=s.charCodeAt(i); if(c>=0xd800&&c<=0xdbff){ if(++i>=s.length || s.charCodeAt(i)<0xdc00 || s.charCodeAt(i)>0xdfff) fail('unpaired surrogate'); } else if(c>=0xdc00&&c<=0xdfff) fail('unpaired surrogate'); }
  return s;
}
function cmp(a,b){ const x=Array.from(a, c=>c.codePointAt(0)), y=Array.from(b,c=>c.codePointAt(0)); for(let i=0;i<Math.min(x.length,y.length);i++) if(x[i]!==y[i]) return x[i]-y[i]; return x.length-y.length; }
function number(n){
 if(n.length>MAX_DIGITS)fail('number token limit');
 const m=/^(-?)(0|[1-9]\d*)(?:\.(\d+))?(?:[eE]([+-]?\d+))?$/.exec(n); if(!m) fail('invalid number');
 const fraction=m[3]||'', expText=m[4]||'0', expDigits=expText.replace(/^[+-]?0*/, '')||'0';
 if(expDigits.length>4)fail('exponent limit');
 const exponent=Number(expText); if(!Number.isSafeInteger(exponent) || Math.abs(exponent)>MAX_DIGITS) fail('exponent limit');
 let digits=(m[2]+fraction).replace(/^0+/,''); if(!digits) return '0';
 const trailing=(digits.match(/0+$/)||[''])[0].length; digits=digits.replace(/0+$/,'');
 const decimal=digits.length+trailing+exponent-fraction.length;
 const count=decimal<=0 ? 1-decimal+digits.length : Math.max(decimal,digits.length);
 if(count>MAX_DIGITS)fail('expanded number limit');
 let out;
 if(decimal<=0)out='0.'+'0'.repeat(-decimal)+digits;
 else if(decimal>=digits.length)out=digits+'0'.repeat(decimal-digits.length);
 else out=digits.slice(0,decimal)+'.'+digits.slice(decimal);
 return m[1]+out;
}
function canonical(input, webhook=false){
 if(input.length>MAX_BYTES) fail('body limit'); let text;
 try{text=new TextDecoder('utf-8',{fatal:true,ignoreBOM:true}).decode(input);}catch{fail('invalid utf8');}
 if(text.charCodeAt(0)===0xfeff) fail('BOM'); let i=0,tokens=0,bytes=0;
 const charge=(v)=>{bytes+=Buffer.byteLength(v,'utf8');if(bytes>MAX_BYTES)fail('canonical body limit');return v;};
 const ws=()=>{while(i<text.length&&/[\x20\t\r\n]/.test(text[i]))i++;};
 function str(){
  const start=i++; let escaped=false;
  while(i<text.length){const c=text.charCodeAt(i++); if(c<32)fail('control in string'); if(escaped){escaped=false; continue;} if(c===92){escaped=true;continue;} if(c===34){let v;try{v=JSON.parse(text.slice(start,i));}catch{fail('invalid string');}return scalar(v);} }
  fail('unterminated string');
 }
 function value(depth){
  if(depth>MAX_DEPTH)fail('depth limit');if(++tokens>MAX_TOKENS)fail('token limit');ws();const c=text[i];
  if(c==='"')return charge(JSON.stringify(str()));
  if(c==='{'){charge('{}');i++;ws();const pairs=[],seen=new Set();if(text[i]==='}'){i++;return '{}';} while(true){ws();if(text[i]!== '"')fail('object key');const key=str();if(seen.has(key))fail('duplicate key');seen.add(key);charge(JSON.stringify(key));charge(':');if(pairs.length)charge(',');ws();if(text[i++]!==':')fail('missing colon');const val=value(depth+1);pairs.push([key,val]);ws();if(text[i]==='}'){i++;break;}if(text[i++]!==',')fail('missing comma');}pairs.sort((a,b)=>cmp(a[0],b[0]));return '{'+pairs.map(([k,v])=>JSON.stringify(k)+':'+v).join(',')+'}';}
  if(c==='['){charge('[]');i++;ws();const a=[];if(text[i]===']'){i++;return '[]';}while(true){if(a.length)charge(',');a.push(value(depth+1));ws();if(text[i]===']'){i++;break;}if(text[i++]!==',')fail('missing comma');}return '['+a.join(',')+']';}
  for(const lit of ['true','false','null'])if(text.startsWith(lit,i)){i+=lit.length;return charge(lit);}
  const m=/-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?/y; m.lastIndex=i;const v=m.exec(text);if(!v)fail('invalid value');i=m.lastIndex;return charge(number(v[0]));
 }
 ws(); if(webhook && text[i]!=='{')fail('webhook must be an object'); const result=value(1);ws();if(i!==text.length)fail('trailing data');if(Buffer.byteLength(result,'utf8')>MAX_BYTES)fail('canonical body limit');return result;
}
function output(buf, webhook=false){const text=canonical(buf, webhook);return {canonical:text,sha256:createHash('sha256').update(text,'utf8').digest('hex')};}
const vectors=[
 ['{ }','{}','44136fa355b3678a1146ad16f7e8649e94fb4fc21fe77e8310c060f61caaff8a'],
 ['{"т":"ё","n":1.00}','{"n":1,"т":"ё"}','0692c956fbe7a42e8835ec30ad4c3d4ce041015aa342fc3e56f038abc3d8c3eb'],
 ['{"n":-0e9}','{"n":0}','f3013f933b9fb80ab6d995e7ad9da36f683837ba1d81e950c943d40111eac2f0'],
 ['["é","é"]','["é","é"]','4f9aefe2a56dde33aa0522021cb5e8692f35b700043dbee664b3611e2b92f724'],
 ['{"n":9007199254740993.0100}','{"n":9007199254740993.01}',null],
 ['{"😀":1,"":2}','{"":2,"😀":1}',null],
 ['{"x":1e-3,"y":-12.50e1}','{"x":0.001,"y":-125}',null]
];
const negative=[Buffer.from('{"a":1,"a":2}'),Buffer.from('{"a":1,"\\u0061":2}'),Buffer.from('{"x":"\\ud800"}'),Buffer.from('{"x":NaN}'),Buffer.from('{"x":1e999999999}'),Buffer.from('{"x":01}'),Buffer.from('{"x":1,}'),Buffer.from([0xff]),Buffer.from([0xef,0xbb,0xbf,0x7b,0x7d]),Buffer.from('['.repeat(66)+'0'+']'.repeat(66)),Buffer.alloc(MAX_BYTES+1,32)];
if(process.argv[2]==='--canonical' || process.argv[2]==='--webhook') {try{console.log(JSON.stringify(output(readFileSync(0), process.argv[2]==='--webhook')));}catch(e){console.error(e.message);process.exitCode=1;}}
else if(process.argv.length===2){let count=0;for(const [raw,expected,digest] of vectors){const got=output(Buffer.from(raw));if(got.canonical!==expected || (digest && got.sha256!==digest))fail('positive vector failed: '+raw);count++;}for(const raw of negative){let rejected=false;try{output(raw);}catch{rejected=true;}if(!rejected)fail('negative vector accepted');count++;}console.log(`${count}/${count}: ${vectors.length} positive, ${negative.length} negative`);}
else {console.error('usage: node check_vectors.mjs [--canonical|--webhook]');process.exitCode=2;}
