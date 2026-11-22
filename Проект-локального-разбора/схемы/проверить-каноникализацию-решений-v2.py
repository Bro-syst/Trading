#!/usr/bin/env python3
"""Checks the limited v2 vectors; deliberately not an application implementation."""
import copy
import hashlib
import json
from pathlib import Path

fixture = json.loads((Path(__file__).parent / 'каноникализация-решения-v2.фикстуры.json').read_text(encoding='utf-8'))

def encode(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)

def decimal(s):
    if '.' in s:
        s = s.rstrip('0').rstrip('.')
    return '0' if s == '-0' else s

def canonical(case):
    obj = copy.deepcopy(case['input'])
    if case['profile'] == 'position-create-v2':
        del obj['payload']['confirmation']
        positions = [obj['payload']]
    elif case['profile'] == 'local-snapshot-v2':
        positions = obj['positions']
    else:
        raise ValueError('unknown profile')
    for position in positions:
        decisions = position['decisions']
        ids = [decision['decision_id'] for decision in decisions]
        if len(ids) != len(set(ids)):
            raise ValueError('duplicate_decision_id')
        decisions.sort(key=lambda decision: decision['decision_id'])
        for decision in decisions:
            subject = decision['subject']
            if subject['type'] == 'field' and subject['field'] == 'terms.final_rate' and subject['value'] is not None:
                subject['value'] = decimal(subject['value'])
        card = position['card']
        groups = card['terms']['groups']
        items = card['group_items']
        item_ids = [item['item_id'] for item in items]
        values = [item['value'] for item in items]
        if len(item_ids) != len(set(item_ids)):
            raise ValueError('duplicate_group_item_id')
        if len(groups) != len(set(groups)) or len(values) != len(set(values)):
            raise ValueError('duplicate_group_value')
        if set(groups) != set(values):
            raise ValueError('group_values_mismatch')
        groups.sort()
        items.sort(key=lambda item: item['item_id'])
        card['terms']['final_rate'] = decimal(card['terms']['final_rate'])
        for evidence in card['provenance']:
            if evidence['field'] == 'terms.final_rate' and evidence['value'] is not None:
                evidence['value'] = decimal(evidence['value'])
    return encode(obj)

cases = {case['name']: case for case in fixture['cases']}
for case in cases.values():
    if 'error' in case:
        try:
            canonical(case)
        except ValueError as exc:
            assert str(exc) == case['error']
        else:
            raise AssertionError(case['name'])
    else:
        actual = canonical(case)
        assert actual == case['canonical_utf8'], case['name']
        assert hashlib.sha256(actual.encode('utf-8')).hexdigest() == case['sha256'], case['name']
for profile in ('local-snapshot-v2', 'position-create-v2'):
    base = cases[profile + '-base']['sha256']
    assert base == cases[profile + '-permutation']['sha256']
    assert base == cases[profile + '-decimal-equivalent']['sha256']
    assert base == cases[profile + '-group-permutation']['sha256']
    assert base != cases[profile + '-changed']['sha256']
    assert base != cases[profile + '-group-id-changed']['sha256']
    one = cases[profile + '-base']['input']
    two = cases[profile + '-permutation']['input']
    assert encode(one) != encode(two)  # operation-json preserves array order
local = cases['local-snapshot-v2-base']['input']['positions'][0]
server = cases['position-create-v2-base']['input']['payload']
assert local['position_id'] == server['position_id']
assert local['decisions'][0]['decision_id'] == server['decisions'][0]['decision_id']
assert local['decisions'][0]['subject']['source_version_id'] == fixture['mapping']['local_source_version_id']
assert server['decisions'][0]['subject']['source_version_id'] == fixture['mapping']['server_source_version_id']
assert fixture['mapping']['local_source_version_id'] != fixture['mapping']['server_source_version_id']
print(f"OK: {len(cases)} v2 cases; byte/hash, decision and group permutations, group duplicate/mismatch checks (vectors only; not application validation)")
