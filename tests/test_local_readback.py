import copy
import json
from pathlib import Path

from local_analysis.readback import compare_position


def fixture():
    path = Path('Проект-локального-разбора/схемы/fingerprint-v3.векторы.json')
    pair = json.loads(path.read_text())['mapping_case']
    snapshot, payload, old = pair['local'], pair['server']['payload'], pair['mapping']
    pos = snapshot['positions'][0]
    mapping = {'target_instance_ref': old['instance_ref'], 'installation_namespace': old['installation_namespace'],
        'sources': [{'local_source_version_id': old['local_source_version_id'], 'server_source_version_id': old['server_source_version_id'],
                     'source_fingerprint': old['source_fingerprint'], 'raw_event_sha256': '1'*64, 'observation_id': old['local_source_version_id'], 'server_revision': old['source_revision']}],
        'files': [{'local_attachment_version_id': old['local_attachment_version_id'], 'server_attachment_version_id': old['server_attachment_version_id'],
                   'local_source_version_id': old['local_source_version_id'], 'server_source_version_id': old['server_source_version_id'],
                   'attachment_revision': old['attachment_revision'], 'blob_id': old['server_blob_id'], 'sha256': old['sha256'], 'size': 42, 'state': 'published'}]}
    enrichment = copy.deepcopy(payload['enrichment'])
    enrichment.update(kind='position_enrichment_readback', server_revision='s1', recorded_at='2026-11-22T10:00:00Z', verification_origin='client_reported', assessment_freshness='current')
    position = {'summary': {'position_id': pos['position_id'], 'offer_id': 1, 'term_ids': [2], 'revision': 's1',
                            'primary_source_version_id': old['server_source_version_id']},
                'chat_id': payload['target']['chat_id'], 'mapping_revision': payload['target']['mapping_revision'],
                'kind': payload['card']['kind'], 'card': payload['card'], 'issues': payload['card']['issues'],
                'source_links': [{'link_id': pos['position_id'], 'revision': '1', 'link': x} for x in payload['source_links']],
                'documents': [{'link_id': pos['position_id'], 'revision': '1', 'document_id': 3, 'link': x, 'status': 'unverified', 'availability': 'available'} for x in payload['documents']],
                'client_text': None, 'current_decisions': payload['decisions'], 'enrichment': enrichment}
    show = {'schema_version': 3, 'revision': 's1', 'creation_fingerprint': 'a'*64, 'position': position}
    created = {'outcome': 'created', 'position_id': pos['position_id'], 'offer_id': 1, 'term_ids': [2], 'creation_fingerprint': 'a'*64}
    kwargs = dict(current_target_instance=old['instance_ref'], current_position_revision=pos['draft_revision'],
                  readback_ref='protected:1', creation_result=created, schema_validated=True)
    return snapshot, pos['position_id'], mapping, show, kwargs


def test_match_and_freshness_is_independent():
    snapshot, pid, mapping, show, kwargs = fixture()
    for freshness in ('current', 'stale', 'unknown'):
        show['position']['enrichment']['assessment_freshness'] = freshness
        result = compare_position(snapshot, pid, mapping, show, **kwargs)
        assert result['status'] == 'match'
        assert result['server_revision'] == 's1' and result['local_position_revision'] == 'r1'


def test_differences_and_unavailable_or_stale():
    snapshot, pid, mapping, show, kwargs = fixture()
    show['position']['documents'][0]['link']['sha256'] = 'f'*64
    show['position']['enrichment']['dadata_assessment']['status'] = 'mismatch'
    result = compare_position(snapshot, pid, mapping, show, **kwargs)
    assert result['status'] == 'mismatch'
    assert any('sha256' in x['path'] for x in result['differences'])
    assert any('dadata_assessment/status' in x['path'] for x in result['differences'])
    kwargs['schema_validated'] = False
    assert compare_position(snapshot, pid, mapping, show, **kwargs)['status'] == 'unavailable'
    kwargs['current_position_revision'] = 'changed'
    assert compare_position(snapshot, pid, mapping, show, **kwargs)['status'] == 'stale'


def test_wrong_parent_and_no_readback_are_unavailable():
    snapshot, pid, mapping, show, kwargs = fixture()
    mapping['files'][0]['server_source_version_id'] = 'dddddddd-dddd-4ddd-8ddd-dddddddddddd'
    assert compare_position(snapshot, pid, mapping, show, **kwargs)['status'] == 'unavailable'
    assert compare_position(snapshot, pid, mapping, None, **kwargs)['status'] == 'unavailable'


def test_unattached_file_does_not_need_published_mapping_and_is_not_in_readback():
    snapshot, pid, mapping, show, kwargs = fixture()
    snapshot['positions'][0]['files'][0]['attach'] = False
    mapping['files'] = []
    show['position']['documents'] = []
    assert compare_position(snapshot, pid, mapping, show, **kwargs)['status'] == 'match'
    show['position']['documents'] = fixture()[3]['position']['documents']
    assert compare_position(snapshot, pid, mapping, show, **kwargs)['status'] == 'mismatch'
