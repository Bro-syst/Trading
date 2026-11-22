#!/usr/bin/env python3
"""Проверка синтетических векторов, не реализация HTTP-сервиса."""
import hashlib
import json
import math
import re
from pathlib import Path
from urllib.parse import unquote_to_bytes


def unique_object(pairs):
    result = {}
    for k, v in pairs:
        if k in result:
            raise ValueError('duplicate JSON key')
        result[k] = v
    return result


def check_value(value):
    if isinstance(value, str):
        value.encode('utf-8', 'strict')
    elif isinstance(value, float) and not math.isfinite(value):
        raise ValueError('non-finite number')
    elif isinstance(value, list):
        for item in value:
            check_value(item)
    elif isinstance(value, dict):
        for key, item in value.items():
            check_value(key)
            check_value(item)


def decode(component):
    component.encode('ascii', 'strict')
    if re.search(r'%(?![0-9a-fA-F]{2})', component):
        raise ValueError('invalid percent encoding')
    return unquote_to_bytes(component).decode('utf-8', 'strict')


def canonical(case):
    method, path = case['method'], case['path']
    if method not in ('POST', 'PATCH'):
        raise ValueError('invalid method')
    if not re.fullmatch(r'/local/v1(?:/[A-Za-z0-9_-]+)+', path, flags=re.ASCII):
        raise ValueError('invalid path')
    query, seen = [], set()
    raw_query = case['query']
    if raw_query:
        for part in raw_query.split('&'):
            if '=' not in part:
                raise ValueError('missing equals')
            raw_name, raw_value = part.split('=', 1)
            name, value = decode(raw_name), decode(raw_value)
            if not name or name in seen or name not in case['allowed_query']:
                raise ValueError('invalid query name')
            if value == '' and name not in case.get('allow_empty', []):
                raise ValueError('empty query value')
            seen.add(name)
            query.append([name, value])
    query.sort(key=lambda pair: pair[0])
    raw_body = case['body']
    if raw_body is None:
        body = {'present': False}
    else:
        if raw_body.startswith('\ufeff'):
            raise ValueError('BOM')
        def no_constant(_):
            raise ValueError('invalid number')
        value = json.loads(raw_body, object_pairs_hook=unique_object, parse_constant=no_constant)
        check_value(value)
        body = {'present': True, 'value': value}
    value = {'method': method, 'path': path, 'query': query, 'body': body}
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def main():
    cases = json.loads(Path(__file__).with_name('локальный-http-fingerprint.векторы.json').read_text(encoding='utf-8'))
    for case in cases:
        try:
            result = canonical(case)
        except (ValueError, UnicodeError):
            if not case.get('reject'):
                raise
        else:
            assert not case.get('reject'), case['name']
            assert result == case['canonical_utf8'], case['name']
            assert hashlib.sha256(result.encode('utf-8')).hexdigest() == case['sha256'], case['name']
    print(f"Проверено векторов: {len(cases)}; только синтетический профиль, не маршрутизатор")


if __name__ == '__main__':
    main()
