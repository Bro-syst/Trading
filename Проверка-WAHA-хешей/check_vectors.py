#!/usr/bin/env python3
"""Independent experimental waha-event-v1 vectors, not a production parser."""
import hashlib
import json
import re

MAX_BODY = 900_000
MAX_NUMBER = 4096
MAX_DEPTH = 64
MAX_VALUES = 100_000

class Rejected(ValueError):
    pass

def unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise Rejected('duplicate key')
        result[key] = value
    return result

def number(token):
    if len(token) > MAX_NUMBER:
        raise Rejected('number token too long')
    m = re.fullmatch(r'(-?)(0|[1-9][0-9]*)(?:\.([0-9]+))?(?:[eE]([+-]?[0-9]+))?', token)
    if not m:
        raise Rejected('invalid number')
    fraction = m[3] or ''
    exp_text = m[4] or '0'
    significant_exp = exp_text.lstrip('+-').lstrip('0') or '0'
    if len(significant_exp) > 4:
        raise Rejected('exponent limit')
    exponent = int(exp_text)
    if abs(exponent) > MAX_NUMBER:
        raise Rejected('exponent limit')
    digits = (m[2] + fraction).lstrip('0')
    if not digits:
        return '0'
    trailing = len(digits) - len(digits.rstrip('0'))
    digits = digits.rstrip('0')
    decimal = len(digits) + trailing + exponent - len(fraction)
    digit_count = 1 - decimal + len(digits) if decimal <= 0 else max(decimal, len(digits))
    if digit_count > MAX_NUMBER:
        raise Rejected('expanded number limit')
    if decimal <= 0:
        output = '0.' + '0' * (-decimal) + digits
    elif decimal >= len(digits):
        output = digits + '0' * (decimal - len(digits))
    else:
        output = digits[:decimal] + '.' + digits[decimal:]
    return m[1] + output

class Num:
    def __init__(self, token):
        self.text = number(token)

def reject_constant(_):
    raise Rejected('non-finite')

def scalar_string(value):
    if any(0xD800 <= ord(c) <= 0xDFFF for c in value):
        raise Rejected('surrogate')
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))

def emit(value):
    output = bytearray()
    def add(text):
        encoded = text.encode('utf-8')
        if len(output) + len(encoded) > MAX_BODY:
            raise Rejected('canonical body too long')
        output.extend(encoded)
    def visit(node):
        if isinstance(node, Num): add(node.text)
        elif node is None: add('null')
        elif node is True: add('true')
        elif node is False: add('false')
        elif isinstance(node, str): add(scalar_string(node))
        elif isinstance(node, list):
            add('[')
            for i, child in enumerate(node):
                if i: add(',')
                visit(child)
            add(']')
        elif isinstance(node, dict):
            add('{')
            for i, key in enumerate(sorted(node)):
                if i: add(',')
                add(scalar_string(key)); add(':'); visit(node[key])
            add('}')
        else: raise Rejected('unexpected parsed type')
    visit(value)
    return bytes(output)

def canonical(raw, webhook=False):
    if len(raw) > MAX_BODY:
        raise Rejected('body too long')
    try:
        text = raw.decode('utf-8', errors='strict')
        if text.startswith('\ufeff'):
            raise Rejected('BOM')
        value = json.loads(text, object_pairs_hook=unique_pairs, parse_int=Num,
                           parse_float=Num, parse_constant=reject_constant)
        if webhook and not isinstance(value, dict):
            raise Rejected('webhook must be an object')
        count = 0
        def validate(node, depth):
            nonlocal count
            count += 1
            if depth > MAX_DEPTH or count > MAX_VALUES:
                raise Rejected('structure limit')
            if isinstance(node, list):
                for child in node:
                    validate(child, depth + 1)
            elif isinstance(node, dict):
                for child in node.values():
                    validate(child, depth + 1)
        validate(value, 1)
        result = emit(value)
        if len(result) > MAX_BODY:
            raise Rejected('canonical body too long')
        return result
    except (UnicodeError, json.JSONDecodeError, RecursionError) as e:
        raise Rejected('invalid input') from e

def check():
    # Fixed expected digests are copied from the contract, not computed by this parser.
    vectors = [
        (b'{ }', '{}', '44136fa355b3678a1146ad16f7e8649e94fb4fc21fe77e8310c060f61caaff8a'),
        ('{"т":"ё","n":1.00}'.encode(), '{"n":1,"т":"ё"}', '0692c956fbe7a42e8835ec30ad4c3d4ce041015aa342fc3e56f038abc3d8c3eb'),
        (b'{"n":-0e9}', '{"n":0}', 'f3013f933b9fb80ab6d995e7ad9da36f683837ba1d81e950c943d40111eac2f0'),
        ('["é","e\u0301"]'.encode(), '["é","e\u0301"]', '4f9aefe2a56dde33aa0522021cb5e8692f35b700043dbee664b3611e2b92f724'),
    ]
    for raw, expected, digest in vectors:
        actual = canonical(raw)
        assert actual == expected.encode(), (raw, actual)
        assert hashlib.sha256(actual).hexdigest() == digest, raw
    # Explicit expected canonical text covers scalar sort, escaping, exact decimals and arrays.
    extra = [
        (b'{"z":1e-3,"a":100.01000,"x":-12.30}', '{"a":100.01,"x":-12.3,"z":0.001}'),
        (b'{"s":"\\u0000\\b\\t\\n\\f\\r\\\"\\\\/"}', '{"s":"\\u0000\\b\\t\\n\\f\\r\\\"\\\\/"}'),
        ('{"😀":1,"":2,"a":[3,2,1]}'.encode(), '{"a":[3,2,1],"":2,"😀":1}'),
        (b'{"a":true,"b":false,"c":null,"n":1e3}', '{"a":true,"b":false,"c":null,"n":1000}'),
    ]
    for raw, expected in extra:
        assert canonical(raw) == expected.encode(), raw
    assert canonical(b'{"x":1.0}') == canonical(b'{ "x" : 1e0 }')
    assert hashlib.sha256(b'{"x":1.0}').digest() != hashlib.sha256(b'{ "x" : 1e0 }').digest()
    assert canonical('["é","e\u0301"]'.encode()) != canonical('["e\u0301","é"]'.encode())
    rejected = [b'{"a":1,"a":2}', b'{"a":1,"\\u0061":2}', b'{"x":NaN}',
                b'{"x":Infinity}', b'{"x":-Infinity}', b'{"x":1e999999999}',
                b'{"x":"\\ud800"}', b'{"\\udfff":0}', b'\xff', b'\xef\xbb\xbf{}',
                b'{"x":01}', b'{"x":1} trailing', b' ' * (MAX_BODY + 1)]
    for raw in rejected:
        try:
            canonical(raw)
        except Rejected:
            continue
        raise AssertionError(('accepted invalid case', raw[:100]))
    print(f'OK: {len(vectors)} fixed hash vectors, {len(extra)} canonical examples, '
          f'3 equivalence/order assertions, {len(rejected)} negative cases')

if __name__ == '__main__':
    check()
