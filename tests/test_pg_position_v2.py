import base64
import copy
import hashlib
import json
from uuid import uuid4
from unittest.mock import patch

from jsonschema import Draft202012Validator, FormatChecker
from sqlalchemy import text

import platform_pg_agent_operations as operations
import platform_pg_api
import platform_pg_entity_versions
import platform_pg_positions as v3
import platform_pg_positions_v2 as v2
import platform_pg_sources_v1 as sources
from tests.test_pg_sources_v1 import SourcePostgresTests, sample
from tests.test_pg_v3_route import request as http_request


class Version2PositionTests(SourcePostgresTests):
    async def test_v2_create_show_and_protect_v3(self):
        async def execute(command, payload, key):
            return await operations.execute(self.sessions, command, payload, key, source_root=self.root)

        chat = await execute('chat', {'name': 'synthetic', 'platform': 'telegram'}, 'v2chat00000000001')
        event = sample()
        event['mapping']['chat_id'] = chat['chat_id']
        identity = event['observation']
        original = 'Пример 123456789 40700000000000000007 1234567'
        event['event']['text'] = original
        event['event']['raw_event']['message']['caption'] = original
        event['event']['raw_sha256'] = hashlib.sha256(sources.canonical(event['event']['raw_event']).encode()).hexdigest()
        await execute('source-mapping-set', {'schema_version': 1, 'archive_namespace': identity['archive_namespace'],
            'telegram_chat_id': identity['telegram_chat_id'], 'chat_id': chat['chat_id'],
            'expected_revision': None, 'reason': 'test'}, 'v2mapping00000001')
        reg = await execute('source-event-register', event, 'v2source000000001')
        examples = json.loads((v3._SCHEMA_ROOT / 'серверный-api-v3.примеры.json').read_text())
        p = copy.deepcopy(examples[0]['value']['payload'])
        p['schema_version'] = 2
        p.pop('enrichment')
        p['position_id'] = str(uuid4())
        p['target'] = {'chat_id': chat['chat_id'], 'mapping_revision': '1'}
        p['source_links'] = [{'source_version_id': reg['source_version_id'], 'role': 'primary',
                              'basis': 'telegram', 'decision_id': None, 'expected_revision': reg['revision']}]
        p['card']['bank'] = {'bik': '123456789', 'account': '40700000000000000007', 'check': 'valid', 'decision': None}
        p['card']['provenance'] = []
        p['decisions'] = []
        p['documents'] = []
        for field, value in (('company.name', 'Пример'), ('bank.bik', '123456789'), ('bank.account', '40700000000000000007')):
            start = original.index(value)
            p['card']['provenance'].append({'assertion_id': str(uuid4()), 'field': field, 'value': value, 'item_id': None,
                'source': {'type': 'message', 'reference_id': reg['source_version_id'], 'quote': value, 'start': start,
                           'end': start + len(value), 'page': None, 'region': None, 'decision_id': None, 'scope': [], 'decided_at': None}})
        async with self.sessions.begin() as session:
            result = await v2.position_confirm(session, self.root, p, [])
        validator = Draft202012Validator({'$ref': v3._SERVER_SCHEMA['$id'] + '#/$defs/response_position-confirm-v2'},
                                        registry=v3._REGISTRY, format_checker=FormatChecker())
        self.assertEqual(list(validator.iter_errors(result)), [])
        self.assertEqual(result['schema_version'], 2)
        self.assertNotIn('enrichment', result['readback'])
        async with self.sessions.begin() as session:
            again = await v2.position_confirm(session, self.root, p, [])
            self.assertEqual(again['outcome'], 'existing')
            show = await v2.position_show(session, {'schema_version': 2, 'installation_namespace': p['installation_namespace'],
                                                   'position_id': p['position_id']}, root=self.root)
            self.assertEqual(show['position']['card'], p['card'])
            request = {'schema_version': 2, 'installation_namespace': p['installation_namespace'],
                       'position_id': p['position_id'], 'expected_revision': show['revision'],
                       'expected_text_revision': None, 'text': 'synthetic text'}
            changed = await v2.position_text_save(session, self.root, request)
            self.assertEqual(changed['schema_version'], 2)
            self.assertEqual(changed['readback']['client_text']['text'], 'synthetic text')
            self.assertNotIn('enrichment', changed['readback'])
            validator = Draft202012Validator({'$ref': v3._SERVER_SCHEMA['$id'] + '#/$defs/response_position-text-save-v2'},
                                             registry=v3._REGISTRY, format_checker=FormatChecker())
            self.assertEqual(list(validator.iter_errors(changed)), [])
            decision_id = str(uuid4())
            decided = '2026-11-21T10:00:00Z'
            evidence = {'assertion_id': str(uuid4()), 'field': 'terms.conditions', 'value': 'changed', 'item_id': None,
                'source': {'type': 'user', 'reference_id': decision_id, 'quote': None, 'start': None,
                           'end': None, 'page': None, 'region': None, 'decision_id': decision_id,
                           'scope': [p['position_id']], 'decided_at': decided}}
            decision = {'decision_id': decision_id, 'position_id': p['position_id'], 'draft_revision': '1',
                'actor_ref': 'synthetic', 'decided_at': decided, 'supersedes': None, 'reason': 'test',
                'subject': {'type': 'field', 'field': 'terms.conditions', 'item_id': None,
                            'outcome': 'set', 'value': 'changed'}}
            update = {'schema_version': 2, 'installation_namespace': p['installation_namespace'],
                      'position_id': p['position_id'], 'expected_revision': changed['revision'],
                      'changes': {'terms': {'conditions': 'changed'},
                                  'provenance': p['card']['provenance'] + [evidence]},
                      'decisions': [decision], 'reason': 'test'}
            updated = await v2.position_update(session, self.root, update, [])
            self.assertEqual(updated['readback']['card']['terms']['conditions'], 'changed')
            validator = Draft202012Validator({'$ref': v3._SERVER_SCHEMA['$id'] + '#/$defs/response_position-update-v2'},
                                             registry=v3._REGISTRY, format_checker=FormatChecker())
            self.assertEqual(list(validator.iter_errors(updated)), [])
            with self.assertRaises(v2.UnsupportedPositionVersion):
                await v2.ensure_version(session, p, 3)
            with self.assertRaises(v2.UnsupportedPositionVersion):
                await v3.position_show(session, {'schema_version': 3, 'installation_namespace': p['installation_namespace'],
                                                 'position_id': p['position_id']}, root=self.root)
            row = await session.scalar(text('SELECT contract_version FROM s1_position WHERE position_id=:id'),
                                       {'id': __import__('uuid').UUID(p['position_id'])})
            self.assertEqual(row, 2)
        attachment = event['event']['attachments'][0]['attachment_version_id']
        file_bytes = b'synthetic v2 document'
        digest = hashlib.sha256(file_bytes).hexdigest()
        staged = await execute('source-file-stage', {'schema_version': 1, 'source_version_id': reg['source_version_id'],
            'attachment_version_id': attachment, 'name': 'test.pdf', 'size': len(file_bytes), 'sha256': digest,
            'data': base64.b64encode(file_bytes).decode()}, 'v2stage0000000001')
        published = await execute('source-file-publish', {'schema_version': 1, 'source_version_id': reg['source_version_id'],
            'attachment_version_id': attachment, 'blob_id': staged['blob_id'], 'expected_sha256': digest}, 'v2publish00000001')
        doc_decision_id = str(uuid4())
        subject = {'type': 'document_link', 'source_version_id': reg['source_version_id'],
                   'attachment_version_id': attachment, 'sha256': digest, 'role': 'company', 'outcome': 'confirm'}
        doc_decision = {'decision_id': doc_decision_id, 'position_id': p['position_id'], 'draft_revision': '1',
            'actor_ref': 'synthetic', 'decided_at': '2026-11-21T10:00:00Z', 'supersedes': None,
            'reason': 'checked', 'subject': subject}
        link = {'source_version_id': reg['source_version_id'], 'attachment_version_id': attachment,
                'attachment_revision': published['revision'], 'blob_id': staged['blob_id'], 'sha256': digest,
                'role': 'company', 'basis': 'user', 'decision_id': doc_decision_id}
        links = {'schema_version': 2, 'installation_namespace': p['installation_namespace'], 'position_id': p['position_id'],
                 'expected_revision': updated['revision'], 'add_sources': [], 'remove_sources': [],
                 'add_documents': [link], 'remove_documents': [], 'reason': 'synthetic', 'decisions': [doc_decision]}
        with patch.dict('os.environ', {'TRADING_S1_EXPERIMENTAL': '1', 'AGENT_API_KEY': 'a' * 48}), patch('agent_api.authorize', return_value=True):
            app = platform_pg_api.create_app(self.sessions, source_root=self.root)
            status, added = await http_request(app, 'position-links-update', links, execute=True, key='v2linksadd000001')
            self.assertEqual((status, added.get('schema_version')), (200, 2), added)
            self.assertEqual(len(added['readback']['documents']), 1)
            validator = Draft202012Validator({'$ref': v3._SERVER_SCHEMA['$id'] + '#/$defs/response_position-links-update-v2'},
                registry=v3._REGISTRY, format_checker=FormatChecker())
            self.assertEqual(list(validator.iter_errors(added)), [])
            record = added['readback']['documents'][0]
            unlink_id = str(uuid4())
            unlink = {**doc_decision, 'decision_id': unlink_id, 'supersedes': doc_decision_id,
                      'reason': 'explicit unlink', 'subject': {**subject, 'outcome': 'unlink'}}
            remove = {**links, 'expected_revision': added['revision'], 'add_documents': [], 'decisions': [unlink],
                      'remove_documents': [{'link_id': record['link_id'], 'expected_revision': record['revision'],
                                            'decision_id': unlink_id}]}
            status, removed = await http_request(app, 'position-links-update', remove, execute=True, key='v2linksremove001')
            self.assertEqual((status, removed.get('schema_version')), (200, 2), removed)
            self.assertEqual(removed['readback']['documents'], [])
            status, stale = await http_request(app, 'position-links-update', links, execute=True, key='v2linksstale0001')
            self.assertEqual(status, 409, stale)
            status, shown = await http_request(app, 'position-show', {'schema_version': 2,
                'installation_namespace': p['installation_namespace'], 'position_id': p['position_id']})
            self.assertEqual(status, 200, shown)
            self.assertEqual(shown['position']['documents'], [])
            for command in ('position-decisions-list', 'position-provenance-history'):
                status, history = await http_request(app, command, {'schema_version': 2,
                    'installation_namespace': p['installation_namespace'], 'position_id': p['position_id'],
                    'cursor': None, 'limit': 100})
                self.assertEqual(status, 200, history)
                self.assertTrue(history['items'], history)
                validator = Draft202012Validator({'$ref': v3._SERVER_SCHEMA['$id'] + '#/$defs/response_' + command + '-v2'},
                    registry=v3._REGISTRY, format_checker=FormatChecker())
                self.assertEqual(list(validator.iter_errors(history)), [])
            status, invalid = await http_request(app, 'position-show', {'schema_version': 2,
                'installation_namespace': p['installation_namespace'], 'position_id': 'invalid'})
            self.assertEqual(status, 422, invalid)
        large_rate = copy.deepcopy(p)
        large_rate['position_id'] = str(uuid4())
        large_rate['card']['terms']['source_rate'] = '1234567'
        start = original.index('1234567', original.index('40700000000000000007') + 20)
        large_rate['card']['provenance'].append({'assertion_id': str(uuid4()), 'field': 'terms.source_rate',
            'value': '1234567', 'item_id': None, 'source': {'type': 'message',
            'reference_id': reg['source_version_id'], 'quote': '1234567', 'start': start, 'end': start + 7,
            'page': None, 'region': None, 'decision_id': None, 'scope': [], 'decided_at': None}})
        async with self.sessions.begin() as session:
            large = await v2.position_confirm(session, self.root, large_rate, [])
            self.assertEqual(large['readback']['card']['terms']['source_rate'], '1234567')
        async with self.sessions.begin() as session:
            company_id = result['company_id']
            version = await platform_pg_entity_versions.entity_version(session, 'company', company_id)
            existing = copy.deepcopy(p)
            existing['position_id'] = str(uuid4())
            existing['card']['company']['existing_id'] = company_id
            existing['card']['company']['expected_version'] = version
            reused = await v2.position_confirm(session, self.root, existing, [])
            self.assertEqual(reused['company_id'], company_id)
            self.assertEqual(reused['readback']['card']['company']['expected_version'], version)
            reread = await v2.position_show(session, {'schema_version': 2,
                'installation_namespace': existing['installation_namespace'], 'position_id': existing['position_id']},
                root=self.root)
            self.assertEqual(reread['position']['card']['company']['expected_version'], version)
            self.assertEqual((await v2.position_confirm(session, self.root, existing, []))['outcome'], 'existing')
        async with self.sessions.begin() as session:
            await session.execute(text('UPDATE companies SET name=name WHERE id=:id'), {'id': company_id})
        stale = copy.deepcopy(existing)
        stale['position_id'] = str(uuid4())
        with self.assertRaises(v3.PositionConflict):
            async with self.sessions.begin() as session:
                await v2.position_confirm(session, self.root, stale, [])
