"""Compare a protected confirmation snapshot with an S1 position-show v3.

No network access or persistence is performed here. Callers must persist the
complete show response separately and validate its JSON Schema before invoking
this comparison; `schema_validated` is an explicit fail-closed precondition.
"""
from copy import deepcopy
import re
from uuid import UUID


def _id(value):
    return str(UUID(value))


def _index(rows, local, server):
    a, b = {}, set()
    for row in rows:
        key, target = _id(row[local]), _id(row[server])
        if key in a or target in b:
            raise ValueError('ambiguous mapping')
        a[key] = row
        b.add(target)
    return a


def _entries(items, key):
    result = {}
    for item in items:
        identifier = _id(item[key])
        if identifier in result:
            raise ValueError('duplicate identifier')
        result[identifier] = item
    return result


def _compare(expected, actual, path, differences):
    if isinstance(expected, dict) and isinstance(actual, dict):
        for key in sorted(expected.keys() | actual.keys()):
            e, a = key in expected, key in actual
            p = path + '/' + key.replace('~', '~0').replace('/', '~1')
            if not e or not a:
                differences.append({'path': p, 'expected': {'present': e, 'value': expected.get(key)},
                                    'actual': {'present': a, 'value': actual.get(key)}, 'reason': 'field_presence'})
            else:
                _compare(expected[key], actual[key], p, differences)
    elif type(expected) is not type(actual) or expected != actual:
        differences.append({'path': path, 'expected': {'present': True, 'value': expected},
                            'actual': {'present': True, 'value': actual}, 'reason': 'value_mismatch'})


def compare_position(snapshot, position_id, mapping, show, *, current_target_instance,
                     current_position_revision, readback_ref, creation_result=None,
                     schema_validated=False):
    """Return Comparison. `schema_validated` refers to the complete show v3 DTO.

    The mapping must be independently verified against registration and publish
    results by the caller; its fingerprints, revisions and parentage are checked
    again here against the immutable snapshot. No result claims transmission.
    """
    try:
        positions = _entries(snapshot['positions'], 'position_id')
        pos = positions[_id(position_id)]
        local_revision = pos['draft_revision']
    except (KeyError, TypeError, ValueError):
        return {'status': 'unavailable', 'local_position_revision': None, 'server_revision': None,
                'readback_ref': readback_ref, 'differences': []}
    result = {'status': 'unavailable', 'local_position_revision': local_revision,
              'server_revision': None, 'readback_ref': readback_ref, 'differences': []}
    try:
        target = snapshot['target']
        if (_id(target['instance_ref']) != _id(current_target_instance)
                or local_revision != current_position_revision):
            result['status'] = 'stale'
            return result
        if not schema_validated or not readback_ref or show is None or creation_result is None:
            return result
        if _id(mapping['target_instance_ref']) != _id(target['instance_ref']):
            return result
        sources = _index(mapping['sources'], 'local_source_version_id', 'server_source_version_id')
        files = _index(mapping['files'], 'local_attachment_version_id', 'server_attachment_version_id')
        local_sources = _entries(pos['sources'], 'local_source_version_id')
        local_files = _entries(pos['files'], 'local_attachment_version_id')
        if (set(sources) != set(local_sources) or not set(files).issubset(local_files)
                or not {key for key, item in local_files.items() if item['attach']}.issubset(files)):
            return result
        for key, src in local_sources.items():
            m = sources[key]
            if (src['source_fingerprint'] != m['source_fingerprint'] or not m['raw_event_sha256']
                    or not re.fullmatch(r'[0-9a-f]{64}', m['raw_event_sha256'])
                    or not _id(m['observation_id']) or not m['server_revision']):
                return result
        for key, m in files.items():
            file = local_files[key]
            if (_id(file['source_version_id']) != _id(m['local_source_version_id'])
                    or _id(m['server_source_version_id']) != _id(sources[_id(file['source_version_id'])]['server_source_version_id'])
                    or file['sha256'] != m['sha256'] or m['state'] != 'published'
                    or not m['attachment_revision'] or not _id(m['blob_id']) or type(m['size']) is not int or m['size'] < 0):
                return result
        def source(value): return sources[_id(value)]['server_source_version_id']
        def file(value): return files[_id(value)]['server_attachment_version_id']
        card = deepcopy(pos['card'])
        company = card['company']
        for key in ('kpp', 'ogrn'):
            if company.pop(key) != pos['enrichment']['company'][key]: return result
        if any(company[k] != pos['enrichment']['company'][k] for k in ('name', 'inn')): return result
        for ev in card['provenance']:
            src = ev['source']; local_src = src.pop('local_source_version_id'); local_file = src.pop('local_attachment_version_id')
            if src['type'] == 'message': src['reference_id'] = source(local_src)
            elif src['type'] == 'file': src['reference_id'] = file(local_file)
            elif src['type'] == 'user': src['reference_id'] = src['decision_id']
            else: return result
        enrichment = deepcopy(pos['enrichment'])
        for ev in enrichment['provenance']:
            if ev['source_version_id'] is not None: ev['source_version_id'] = source(ev['source_version_id'])
            if ev['file_version_id'] is not None: ev['file_version_id'] = file(ev['file_version_id'])
        decisions = deepcopy(pos['decisions'])
        for decision in decisions:
            subject = decision['subject']
            if subject['type'] in ('source_link', 'document_link'): subject['source_version_id'] = source(subject['source_version_id'])
            if subject['type'] == 'document_link': subject['attachment_version_id'] = file(subject['attachment_version_id'])
        # Only current decision heads are returned in a position snapshot.
        superseded = {_id(x['supersedes']) for x in decisions if x['supersedes'] is not None}
        decisions = [x for x in decisions if _id(x['decision_id']) not in superseded]
        expected_sources = []
        for src in pos['sources']:
            m = sources[_id(src['local_source_version_id'])]
            expected_sources.append({'source_version_id': m['server_source_version_id'], 'role': src['role'],
                                     'basis': src['basis'], 'decision_id': src['decision_id'], 'expected_revision': m['server_revision']})
        expected_docs = []
        for doc in pos['files']:
            if not doc['attach']: continue
            m = files[_id(doc['local_attachment_version_id'])]
            expected_docs.append({'attachment_version_id': m['server_attachment_version_id'],
                'source_version_id': m['server_source_version_id'], 'attachment_revision': m['attachment_revision'],
                'blob_id': m['blob_id'], 'sha256': doc['sha256'], 'role': doc['role'],
                'basis': doc['basis'], 'decision_id': doc['decision_id']})
        actual = show['position']; summary = actual['summary']; result['server_revision'] = show['revision']
        diffs = result['differences']
        def check(e, a, path): _compare(e, a, path, diffs)
        check(position_id, summary['position_id'], '/position/summary/position_id')
        check(show['revision'], summary['revision'], '/position/summary/revision')
        check(show['revision'], actual['enrichment']['server_revision'], '/position/enrichment/server_revision')
        check(target['target_chat_id'], actual['chat_id'], '/position/chat_id')
        check(target['mapping_revision'], actual['mapping_revision'], '/position/mapping_revision')
        check(card['kind'], actual['kind'], '/position/kind')
        # Group membership is a set; UUID/value associations are stable.
        actual_card = deepcopy(actual['card'])
        for candidate in (card, actual_card):
            candidate['terms']['groups'] = sorted(candidate['terms']['groups'])
            candidate['group_items'] = sorted(candidate['group_items'], key=lambda x: _id(x['item_id']))
        check(card, actual_card, '/position/card')
        check(card['issues'], actual['issues'], '/position/issues')
        primary = [x for x in expected_sources if x['role'] == 'primary']
        if len(primary) != 1: return result
        check(primary[0]['source_version_id'], summary['primary_source_version_id'], '/position/summary/primary_source_version_id')
        for expected, records, key, path in ((expected_sources, actual['source_links'], 'source_version_id', '/position/source_links'),
                                              (expected_docs, actual['documents'], 'attachment_version_id', '/position/documents')):
            actual_links = [x['link'] for x in records]
            check(_entries(expected, key), _entries(actual_links, key), path)
        for record in actual['documents']:
            if record['availability'] != 'available':
                check('available', record['availability'], '/position/documents/' + record['link']['attachment_version_id'] + '/availability')
        check(_entries(decisions, 'decision_id'), _entries(actual['current_decisions'], 'decision_id'), '/position/current_decisions')
        text = actual['client_text']
        check(pos['client_text'], None if text is None else text['text'], '/position/client_text/text')
        if text is not None:
            check(False, text['stale'], '/position/client_text/stale')
        read_enrichment = actual['enrichment']
        for key, value in enrichment.items():
            check('position_enrichment_readback' if key == 'kind' else value, read_enrichment[key], '/position/enrichment/' + key)
        if creation_result.get('outcome') not in ('created', 'existing'):
            return result
        if creation_result['outcome'] == 'existing':
            ref = creation_result['current_position_show']
            if (_id(ref['installation_namespace']) != _id(mapping['installation_namespace'])
                    or _id(ref['position_id']) != _id(position_id)):
                return result
        created = creation_result.get('creation_result') if creation_result['outcome'] == 'existing' else creation_result
        resolution = enrichment['company_resolution']
        if resolution['action'] == 'use_existing':
            check(resolution['existing_company_id'], created['company_id'], '/creation_result/company_id')
        for key, actual_value in (('position_id', summary['position_id']), ('offer_id', summary['offer_id']),
                                  ('term_ids', summary['term_ids']), ('creation_fingerprint', show['creation_fingerprint'])):
            check(created[key], actual_value, '/creation_result/' + key)
        result['status'] = 'mismatch' if diffs else 'match'
        return result
    except (KeyError, TypeError, ValueError, AttributeError):
        result['status'] = 'unavailable'
        return result


def validate_v3(schema, definition, value):
    """Validate a full DTO using only local, frozen project schemas."""
    return _validator(schema, definition).is_valid(value)


from functools import lru_cache
import json
from pathlib import Path


@lru_cache(maxsize=16)
def _validator(schema, definition):
    from jsonschema import Draft202012Validator, FormatChecker
    from referencing import Registry, Resource

    path = Path(__file__).resolve().parent.parent / "Проект-локального-разбора" / "схемы"
    docs = {
        key: json.loads((path / filename).read_text())
        for key, filename in {
            "server": "серверный-api-v3.schema.json",
            "base_server": "серверный-api.schema.json",
            "base_local": "локальный-api.schema.json",
            "local": "локальный-api-v3.schema.json",
            "enrichment": "ocr-dadata-v3.schema.json",
        }.items()
    }
    registry = Registry().with_resources((doc["$id"], Resource.from_contents(doc)) for doc in docs.values())
    return Draft202012Validator({"$ref": docs[schema]["$id"] + "#/$defs/" + definition},
                                registry=registry, format_checker=FormatChecker())
