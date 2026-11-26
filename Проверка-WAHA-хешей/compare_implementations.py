#!/usr/bin/env python3
"""Compare independent implementations on a deterministic shared corpus."""
import hashlib
import json
from pathlib import Path
import random
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_vectors import canonical, Rejected

NODE = Path(__file__).resolve().with_name('check_vectors.mjs')

def python_result(raw, webhook=False):
    try:
        result = canonical(raw, webhook=webhook)
        return result.decode('utf-8'), hashlib.sha256(result).hexdigest()
    except Rejected:
        return None

def node_result(raw, webhook=False):
    proc = subprocess.run(['node', str(NODE), '--webhook' if webhook else '--canonical'], input=raw,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
    if proc.returncode:
        # Error output is deliberately not parsed as a result.
        return None
    value = json.loads(proc.stdout)
    return value['canonical'], value['sha256']

positive = [
    b'{ }', '{"т":"ё","n":1.00}'.encode(), b'{"n":-0e9}',
    '["é","e\u0301"]'.encode(), b'{"x":9007199254740993.0100}',
    '{"😀":1,"":2,"a":3}'.encode(), b'{"x":1e-3,"y":-12.50e1}',
    b'{"s":"\\u0000\\b\\t\\n\\f\\r\\\"\\\\/"}',
    b'{"x":"\\ud83d\\ude00","y":"\\u2028\\u2029"}',
    b'{"x":0.000000000000000000000001,"z":-999999999999999999.123400}',
    b'[{"x":true},null,false,[],{}]', b'{"a":1e+20,"b":1e-20}',
]
negative = [b'{"a":1,"a":2}', b'{"a":1,"\\u0061":2}', b'{"x":"\\ud800"}',
            b'{"x":"\\udfff"}', b'{"\\ud800":0}', b'{"x":NaN}',
            b'{"x":Infinity}', b'{"x":-Infinity}', b'{"x":1e999999999}',
            b'{"x":01}', b'{"x":1,}', b'{"x":1} trailing', b'{"x":+1}',
            b'{"x":"\x01"}', b'\xff', b'\xef\xbb\xbf{}', b'{"x":1e}', b'{']
# Fixed seed yields a reproducible mix of nested arrays, scalar strings, and integer values.
rng = random.Random(20261126)
strings = ['é', 'e\u0301', 'ёж', '😀', '', '\n', '/', '"\\', '']
for _ in range(40):
    obj = {'n': rng.randrange(-10**25, 10**25), 'text': rng.choice(strings),
           'array': [rng.choice(strings), rng.randrange(-10000, 10000), None, True]}
    positive.append(json.dumps(obj, ensure_ascii=rng.choice([True, False]),
                               separators=(',', ':')).encode())
for i, raw in enumerate(positive):
    py, node = python_result(raw), node_result(raw)
    if py is None or node is None or py != node:
        raise AssertionError(f'positive {i}: Python={py!r} Node={node!r}')
for i, raw in enumerate(negative):
    py, node = python_result(raw), node_result(raw)
    if py is not None or node is not None:
        raise AssertionError(f'negative {i}: Python={py!r} Node={node!r}')
# Each pair tests the exact boundary and the first rejected value.
limits = [
    ('raw bytes exactly', b'{}' + b' ' * (900000 - 2), True, True),
    ('raw bytes over', b'{}' + b' ' * (900001 - 2), False, True),
    ('canonical bytes exactly', b'[' + b'1e999,' * 899 + b'1e98]', True, False),
    ('canonical bytes over', b'[' + b'1e999,' * 899 + b'1e99]', False, False),
    ('depth exactly', b'{"x":' + b'[' * 62 + b'0' + b']' * 62 + b'}', True, True),
    ('depth over', b'{"x":' + b'[' * 63 + b'0' + b']' * 63 + b'}', False, True),
    ('values exactly', b'[' + b'0,' * 99998 + b'0]', True, False),
    ('values over', b'[' + b'0,' * 99999 + b'0]', False, False),
    ('number token exactly', b'{"n":' + b'1.' + b'0' * 4094 + b'}', True, True),
    ('number token over', b'{"n":1.' + b'0' * 4095 + b'}', False, True),
    ('exponent exactly', b'{"n":0e4096}', True, True),
    ('exponent over', b'{"n":0e4097}', False, True),
    ('expanded digits exactly', b'{"n":1e4095}', True, True),
    ('expanded digits over', b'{"n":1e4096}', False, True),
    ('fraction digits exactly', b'{"n":1e-4095}', True, True),
    ('fraction digits over', b'{"n":1e-4096}', False, True),
    ('webhook object', b'{}', True, True),
    ('webhook array rejected', b'[]', False, True),
    ('webhook scalar rejected', b'null', False, True),
    ('array vector allowed', b'[]', True, False),
]
assert len(canonical(limits[2][1])) == 900000
assert len(limits[0][1]) == 900000
for label, raw, accepted, webhook in limits:
    py, node = python_result(raw, webhook), node_result(raw, webhook)
    if (py is not None) != accepted or (node is not None) != accepted or (accepted and py != node):
        raise AssertionError(f'{label}: Python={py is not None}, Node={node is not None}, expected={accepted}')
print(f'OK: {len(positive)} shared positive, {len(negative)} shared negative; '
      f'{len(limits)} boundary and webhook checks')
