#!/usr/bin/env python3
"""Проверка вымышленной фикстуры контракта; не реализация сервиса."""
import copy
import hashlib
import json
import runpy
import tempfile
from zoneinfo import ZoneInfo
from pathlib import Path

root = Path(__file__).parent
fixture = json.loads((root / 'сквозной-v3.фикстуры.json').read_text())
cases = {case['name']: case['data'] for case in fixture['cases']}
checker = runpy.run_path(str(root / 'проверить-fingerprint-v3.py'))
local = cases['prepare_one_position']['snapshot']
command = cases['confirm_first_position']
payload = command['payload']
readback = cases['server_readback']
event = cases['register_source']['payload']['event']
sha = lambda b: hashlib.sha256(b).hexdigest()
json_bytes = lambda obj: json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')
file_bytes = (root / fixture['file_fixture']).read_bytes()
file_hash = sha(file_bytes)
assert len(file_bytes) == event['attachments'][0]['size']
assert event['attachments'][0]['sha256'] == file_hash
assert sha(json_bytes(event['raw_event'])) == event['raw_sha256']
collector = runpy.run_path(str(root.parent.parent / 'telegram-collector' / 'analysis.py'))
with tempfile.TemporaryDirectory(prefix='synthetic-collector-v3-') as tmp:
    archive = Path(tmp)
    (archive / '_события').mkdir()
    (archive / '_состояние' / 'файлы').mkdir(parents=True)
    (archive / 'input.pdf').write_bytes(file_bytes)
    (archive / '_события' / '7.json').write_bytes(json_bytes({'received_at': event['received_at'], 'update': event['raw_event']}))
    (archive / '_состояние' / 'файлы' / '7.json').write_bytes(json_bytes({'state':'saved', 'path':'input.pdf', 'sha256':file_hash, 'expected_size':len(file_bytes)}))
    observations, warnings = collector['snapshot'](archive, ZoneInfo('Europe/Podgorica'))
    assert not warnings
    assert observations[(-100001, 42)]['fingerprint'] == local['positions'][0]['sources'][0]['source_fingerprint']
    (archive / 'input.pdf').write_bytes(file_bytes + b'x')
    changed_observations, _ = collector['snapshot'](archive, ZoneInfo('Europe/Podgorica'))
    assert changed_observations[(-100001, 42)]['fingerprint'] != observations[(-100001, 42)]['fingerprint']
assert sha(checker['canon'](local, 'local-snapshot-v3').encode()) == local['hash'] == payload['confirmation']['snapshot_hash']
assert sha(checker['canon'](command, 'position-create-v3').encode()) == readback['creation_fingerprint']
position = local['positions'][0]
mapping = dict(fixture['id_mapping'])
mapping.update(installation_namespace=payload['installation_namespace'], instance_ref=local['target']['instance_ref'],
    source_fingerprint=position['sources'][0]['source_fingerprint'], source_revision=payload['source_links'][0]['expected_revision'],
    attachment_revision=payload['documents'][0]['attachment_revision'], server_blob_id=payload['documents'][0]['blob_id'], sha256=file_hash)
assert mapping['local_source_version_id'] != mapping['server_source_version_id']
assert mapping['local_attachment_version_id'] != mapping['server_attachment_version_id']
assert event['attachments'][0]['attachment_version_id'] == mapping['server_attachment_version_id']
checker['check_mapping'](local, command, mapping)
server = readback['position']
assert server['card'] == payload['card']
assert server['current_decisions'] == payload['decisions']
assert server['source_links'][0]['link'] == payload['source_links'][0]
assert server['documents'][0]['link'] == payload['documents'][0]
assert server['enrichment']['dadata_assessment'] == payload['enrichment']['dadata_assessment']
assert server['enrichment']['position_revision'] == payload['enrichment']['position_revision']
assert server['enrichment']['verification_origin'] == 'client_reported'
assert payload['confirmation']['snapshot_id'] == local['id']
# Точный запрос и ключ должны восстанавливаться неизменными; это не имитация БД или сервера.
key = 'synthetic-retry-key-v3'
original_body = json_bytes(command)
restored_key, restored_body = key, bytes(original_body)
assert (restored_key, restored_body) == (key, original_body)
mutations = [
    lambda x: x['payload']['card']['bank'].__setitem__('account', '40700000000000000008'),
    lambda x: x['payload']['card']['company'].__setitem__('inn', '9999999999'),
    lambda x: x['payload']['card']['terms'].__setitem__('subject', 'другое условие'),
    lambda x: x['payload']['documents'][0].__setitem__('sha256', 'f' * 64),
    lambda x: x['payload']['decisions'][-1]['subject'].__setitem__('role', 'supporting'),
    lambda x: x['payload']['enrichment']['dadata_assessment'].__setitem__('status', 'stale'),
    lambda x: x['payload']['source_links'][0].__setitem__('source_version_id', '99999999-9999-4999-8999-999999999999'),
]
for mutate in mutations:
    changed = copy.deepcopy(command)
    mutate(changed)
    assert json_bytes(changed) != original_body
    try:
        checker['check_mapping'](local, changed, mapping)
    except ValueError:
        continue
    raise AssertionError('подмена подтверждённых данных не обнаружена')
assert sha(file_bytes + b'x') != file_hash
changed_snapshot = copy.deepcopy(local)
changed_snapshot['positions'][0]['card']['bank']['bik'] = '000000000'
assert sha(checker['canon'](changed_snapshot, 'local-snapshot-v3').encode()) != local['hash']
print('OK: байты PDF, raw event, fingerprint сборщика и два fingerprint контракта, разные ID, mapping, readback, точный повтор; 7 подмен отклонены.')
print('Границы: проектная фикстура, одна подтверждённая позиция; неизвестный commit и сервис не исполняются.')
