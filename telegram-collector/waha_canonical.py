"""Canonical JSON profile waha-event-v1.

Validate resource limits before accepting untrusted network input.
"""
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

def preflight(text):
    """Bound the nesting and number of values before json.loads allocates them."""
    decoder = json.JSONDecoder()
    length = len(text)
    count = 0

    def space(i):
        while i < length and text[i] in " \t\r\n":
            i += 1
        return i

    def value(i, depth):
        nonlocal count
        i = space(i)
        count += 1
        if depth > MAX_DEPTH or count > MAX_VALUES or i >= length:
            raise Rejected('structure limit or missing value')
        if text[i] in '[{':
            obj = text[i] == '{'
            close = '}' if obj else ']'
            i = space(i + 1)
            if i < length and text[i] == close:
                return i + 1
            while True:
                if obj:
                    if i >= length or text[i] != '"':
                        raise Rejected('object key expected')
                    _, i = decoder.raw_decode(text, i)
                    i = space(i)
                    if i >= length or text[i] != ':':
                        raise Rejected('colon expected')
                    i += 1
                i = space(value(i, depth + 1))
                if i < length and text[i] == close:
                    return i + 1
                if i >= length or text[i] != ',':
                    raise Rejected('comma expected')
                i = space(i + 1)
        if text[i] == '"':
            _, i = decoder.raw_decode(text, i)
            return i
        end = i
        while end < length and text[end] not in ',]} \t\r\n':
            end += 1
        if end == i:
            raise Rejected('invalid token')
        if end - i > MAX_NUMBER:
            raise Rejected('token too long')
        return end

    if space(value(0, 1)) != length:
        raise Rejected('trailing data')

def canonical(raw, webhook=False):
    if len(raw) > MAX_BODY:
        raise Rejected('body too long')
    try:
        text = raw.decode('utf-8', errors='strict')
        if text.startswith('\ufeff'):
            raise Rejected('BOM')
        preflight(text)
        value = json.loads(text, object_pairs_hook=unique_pairs, parse_int=Num,
                           parse_float=Num, parse_constant=reject_constant)
        if webhook and not isinstance(value, dict):
            raise Rejected('webhook must be an object')
        return emit(value)
    except (UnicodeError, json.JSONDecodeError, RecursionError) as e:
        raise Rejected('invalid input') from e
