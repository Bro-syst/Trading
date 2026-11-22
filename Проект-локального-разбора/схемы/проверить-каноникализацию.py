#!/usr/bin/env python3
"""Independent fixture audit, not an application implementation or schema validator."""
import copy
import hashlib
import json
from pathlib import Path

D = Path(__file__).parent

def digest(s):
    return hashlib.sha256(s.encode('utf-8')).hexdigest()

def emit(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)

def canonical(profile, value):
    value = copy.deepcopy(value)
    if profile == 'position-create-v1':
        del value['payload']['confirmation']
    if profile == 'local-http-v1':
        query = value['query']
        assert len({pair[0] for pair in query}) == len(query)
        value['query'] = sorted(query, key=lambda pair: pair[0])
    return emit(value)

fixtures = json.loads((D / 'каноникализация.фикстуры.json').read_text(encoding='utf-8'))
for case in fixtures:
    actual = canonical(case['profile'], case['input'])
    assert actual == case['canonical_utf8'], case['name']
    assert digest(actual) == case['sha256'], case['name']
old = json.loads((D / 'каноникализация-position-create.вектор.json').read_text(encoding='utf-8'))
assert canonical(old['profile'], old['input']) == old['canonical_utf8']
assert digest(old['canonical_utf8']) == old['sha256']
base = next(c for c in fixtures if c['name'] == 'http-base')
for case in fixtures:
    if case['name'].startswith('http-') and case['name'] != 'http-base':
        assert case['sha256'] != base['sha256'], case['name']
reverse = copy.deepcopy(base['input']); reverse['query'].reverse()
assert canonical(base['profile'], reverse) == base['canonical_utf8']
position = copy.deepcopy(old['input']); position['payload']['confirmation']['actor_ref'] = 'other'
assert canonical(old['profile'], position) == old['canonical_utf8']
assert emit({'issue': None}) != emit({})
assert emit({'x': 1}) != emit({'x': 1.0})
assert emit({'s': 'é'}) != emit({'s': 'e\u0301'})
assert emit({'a': ['А', 'Б']}) != emit({'a': ['Б', 'А']})
print(f'OK: {len(fixtures)} fixtures + original position vector; HTTP conflicts and 6 invariants')
