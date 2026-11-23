"""Company reassociation keeps old company documents and v3 link history."""
import base64
import copy
import hashlib
import json
from unittest.mock import AsyncMock, patch
from uuid import uuid4
from sqlalchemy import text
from jsonschema import Draft202012Validator, FormatChecker

import platform_pg_agent_operations as operations
import platform_pg_positions as positions
import platform_pg_card_edit
import platform_pg_sources_v1 as sources
from tests.test_pg_sources_v1 import SourcePostgresTests, sample

class CompanyDocumentTests(SourcePostgresTests):
    async def test_company_relink_preserves_other_offers_and_document_bytes(self):
        async def execute(command, payload, key):
            return await operations.execute(self.sessions, command, payload, key, source_root=self.root)

        chat = await execute('chat', {'name': 'Synthetic', 'platform': 'telegram'}, 'create00000000001')
        event = sample()
        event['mapping']['chat_id'] = chat['chat_id']
        obs = event['observation']
        text_value = 'Synthetic 123456789 40700000000000000007 Revised Second'
        event['event']['text'] = text_value
        event['event']['raw_event']['message']['caption'] = text_value
        event['event']['raw_sha256'] = hashlib.sha256(sources.canonical(event['event']['raw_event']).encode()).hexdigest()
        await execute('source-mapping-set', {'schema_version': 1, 'archive_namespace': obs['archive_namespace'],
                      'telegram_chat_id': obs['telegram_chat_id'], 'chat_id': chat['chat_id'],
                      'expected_revision': None, 'reason': 'test'}, 'mapping000000001')
        reg = await execute('source-event-register', event, 'register00000001')
        file_bytes = b'synthetic bytes'
        file_hash = hashlib.sha256(file_bytes).hexdigest()
        attachment_id = event['event']['attachments'][0]['attachment_version_id']
        stage = await execute('source-file-stage', {'schema_version': 1, 'attachment_version_id': attachment_id,
            'source_version_id': reg['source_version_id'], 'name': 'test.pdf', 'size': len(file_bytes),
            'sha256': file_hash, 'data': base64.b64encode(file_bytes).decode()}, 'stage00000000001')
        published = await execute('source-file-publish', {'schema_version': 1, 'attachment_version_id': attachment_id,
            'source_version_id': reg['source_version_id'], 'blob_id': stage['blob_id'], 'expected_sha256': file_hash}, 'publish000000001')
        examples = json.loads((positions._SCHEMA_ROOT / 'серверный-api-v3.примеры.json').read_text())
        initial = copy.deepcopy(examples[0]['value']['payload'])
        initial['installation_namespace'] = obs['archive_namespace']
        initial['position_id'] = str(uuid4())
        initial['target'] = {'chat_id': chat['chat_id'], 'mapping_revision': '1'}
        initial['enrichment']['position_id'] = initial['position_id']
        initial['enrichment']['company']['name'] = 'Synthetic'
        initial['card']['company']['name'] = 'Synthetic'
        initial['card']['bank'] = {'bik': '123456789', 'account': '40700000000000000007', 'check': 'valid', 'decision': None}
        initial['source_links'] = [{'source_version_id': reg['source_version_id'], 'role': 'primary',
                                   'basis': 'telegram', 'decision_id': None, 'expected_revision': reg['revision']}]
        initial['documents'], initial['decisions'], initial['card']['provenance'] = [], [], []
        for field, value in (('company.name', 'Synthetic'), ('bank.bik', '123456789'), ('bank.account', '40700000000000000007')):
            offset = text_value.index(value)
            initial['card']['provenance'].append({'assertion_id': str(uuid4()), 'field': field, 'value': value, 'item_id': None,
                'source': {'type': 'message', 'reference_id': reg['source_version_id'], 'quote': value,
                           'start': offset, 'end': offset + len(value), 'page': None, 'region': None,
                           'decision_id': None, 'scope': [], 'decided_at': None}})
        created = await execute('position-confirm', initial, 'confirm000000001')
        identity = {'schema_version': 3, 'installation_namespace': obs['archive_namespace'], 'position_id': initial['position_id']}
        text_request = {**identity, 'expected_revision': '1', 'expected_text_revision': None, 'text': 'Synthetic client text'}
        saved = await execute('position-text-save', text_request, 'text000000000001')
        self.assertEqual(saved['revision'], '2')
        text_schema = {'$ref': positions._SERVER_SCHEMA['$id'] + '#/$defs/response_position-text-save-v3'}
        self.assertTrue(Draft202012Validator(text_schema, registry=positions._REGISTRY, format_checker=FormatChecker()).is_valid(saved))
        self.assertEqual(saved['readback']['client_text']['text'], 'Synthetic client text')
        self.assertEqual(saved, await execute('position-text-save', text_request, 'text000000000001'))
        with self.assertRaises(positions.PositionConflict):
            await execute('position-text-save', text_request, 'text000000000002')
        enrich = copy.deepcopy(initial['enrichment'])
        noop = {**identity, 'expected_revision': '2', 'changes': {'provenance': initial['card']['provenance']},
                'reason': 'unchanged', 'decisions': [], 'enrichment': enrich}
        with self.assertRaisesRegex(ValueError, 'unchanged card'):
            await execute('position-update', noop, 'noop000000000001')
        with self.assertRaisesRegex(ValueError, 'empty card section'):
            await execute('position-update', {**noop, 'changes': {'terms': {}, 'provenance': initial['card']['provenance']}}, 'noop000000000002')
        decision_id = str(uuid4())
        decision = {'decision_id': decision_id, 'position_id': initial['position_id'], 'draft_revision': 'r2',
                    'actor_ref': 'operator', 'decided_at': '2026-11-22T10:00:00Z', 'reason': 'reviewed',
                    'supersedes': None, 'subject': {'type': 'field', 'field': 'terms.conditions', 'item_id': None,
                                                   'outcome': 'set', 'value': 'Synthetic terms'}}
        evidence = {'assertion_id': str(uuid4()), 'field': 'terms.conditions', 'item_id': None, 'value': 'Synthetic terms',
                    'source': {'type': 'user', 'reference_id': decision_id, 'quote': None, 'start': None, 'end': None,
                               'page': None, 'region': None, 'decision_id': decision_id,
                               'scope': [initial['position_id']], 'decided_at': decision['decided_at']}}
        update = {**identity, 'expected_revision': '2', 'changes': {'terms': {'conditions': 'Synthetic terms'},
                  'provenance': initial['card']['provenance'] + [evidence]}, 'reason': 'reviewed', 'decisions': [decision], 'enrichment': enrich}
        updated = await execute('position-update', update, 'update0000000001')
        self.assertEqual(updated['revision'], '3')
        self.assertEqual(updated['readback']['documents'], [])
        self.assertEqual(updated['readback']['card']['terms']['conditions'], 'Synthetic terms')
        self.assertEqual(updated['readback']['current_decisions'], [decision])
        self.assertTrue(updated['readback']['client_text']['stale'])
        schema = {'$ref': positions._SERVER_SCHEMA['$id'] + '#/$defs/response_position-update-v3'}
        self.assertTrue(Draft202012Validator(schema, registry=positions._REGISTRY, format_checker=FormatChecker()).is_valid(updated))
        document_link = {'source_version_id': reg['source_version_id'], 'attachment_version_id': attachment_id,
                         'attachment_revision': published['revision'], 'blob_id': stage['blob_id'], 'sha256': file_hash,
                         'role': 'company', 'basis': 'user', 'decision_id': str(uuid4())}
        link_decision = {'decision_id': document_link['decision_id'], 'position_id': initial['position_id'],
                         'draft_revision': 'r3', 'actor_ref': 'operator', 'decided_at': '2026-11-22T10:00:01Z',
                         'reason': 'reviewed', 'supersedes': None,
                         'subject': {'type': 'document_link', 'source_version_id': reg['source_version_id'],
                                     'attachment_version_id': attachment_id, 'sha256': file_hash, 'role': 'company',
                                     'outcome': 'confirm'}}
        link = {**identity, 'expected_revision': '3', 'add_sources': [], 'remove_sources': [],
                'add_documents': [document_link], 'remove_documents': [], 'reason': 'reviewed', 'decisions': [link_decision]}
        linked = await execute('position-links-update', link, 'link000000000001')
        self.assertEqual(linked['revision'], '4')
        link_schema = {'$ref': positions._SERVER_SCHEMA['$id'] + '#/$defs/response_position-links-update-v3'}
        self.assertTrue(Draft202012Validator(link_schema, registry=positions._REGISTRY, format_checker=FormatChecker()).is_valid(linked))
        record = linked['readback']['documents'][0]
        self.assertEqual(record['link']['sha256'], file_hash)
        async with self.sessions() as session:
            legacy_linked = await platform_pg_card_edit._current_card(session, self.root, '2026-11-21', created['term_ids'][0])
            self.assertEqual([doc['id'] for doc in legacy_linked['documents']], [record['document_id']])
        async with self.sessions.begin() as session:
            source_message = await session.scalar(text('SELECT message_id FROM s1_source_event WHERE source_version_id=:id'),
                                                  {'id': reg['source_version_id']})
            legacy_offer = await session.scalar(text('INSERT INTO offers(company_id,message_id) VALUES (:company,:message) RETURNING id'),
                                               {'company': created['company_id'], 'message': source_message})
            legacy_term = await session.scalar(text("INSERT INTO terms(offer_id,data) VALUES (:offer,:data) RETURNING id"),
                                              {'offer': legacy_offer, 'data': json.dumps({'category': 'legacy'})})
            target_id = await session.scalar(text("INSERT INTO companies(name,inn_status) VALUES ('Second','missing') RETURNING id"))
        revised = copy.deepcopy(enrich)
        revised['company']['name'] = 'Second'
        revised['company_resolution'] = {'action': 'use_existing', 'existing_company_id': target_id,
                                          'existing_company_revision': '1', 'reason': 'reviewed'}
        evidence_name = copy.deepcopy(initial['card']['provenance'][0])
        evidence_name['value'] = 'Second'
        evidence_name['source']['quote'] = 'Second'
        evidence_name['source']['start'] = text_value.index('Second')
        evidence_name['source']['end'] = evidence_name['source']['start'] + len('Second')
        update_company = {**identity, 'expected_revision': '4', 'reason': 'reviewed',
            'enrichment': revised, 'decisions': [],
            'changes': {'company': {'existing_id': target_id, 'expected_version': '1', 'name': 'Second'},
                        'provenance': [evidence_name] + initial['card']['provenance'][1:] + [evidence]}}
        old_files = {item for item in self.root.rglob('*') if item.is_file()}
        with patch.object(positions, '_store_update', new=AsyncMock(side_effect=RuntimeError('synthetic rollback'))):
            with self.assertRaisesRegex(RuntimeError, 'synthetic rollback'):
                await execute('position-update', update_company, 'rollback00000001')
        self.assertEqual(old_files, {item for item in self.root.rglob('*') if item.is_file()})
        async with self.sessions() as session:
            self.assertEqual(await session.scalar(text('SELECT company_id FROM offers WHERE id=:id'), {'id':created['offer_id']}), created['company_id'])
            self.assertEqual(await session.scalar(text('SELECT count(*) FROM documents')), 1)
        changed = await execute('position-update', update_company, 'companymove00001')
        self.assertEqual(await execute('position-update', update_company, 'companymove00001'), changed)
        with self.assertRaises(positions.PositionConflict):
            await execute('position-update', update_company, 'companymove00002')
        self.assertEqual(changed['readback']['card']['company']['name'], 'Second')
        new_doc = changed['readback']['documents'][0]
        self.assertNotEqual(new_doc['document_id'], record['document_id'])
        self.assertEqual(new_doc['link'], record['link'])
        self.assertEqual(new_doc['revision'], '2')
        async with self.sessions() as session:
            old_card = await platform_pg_card_edit._current_card(session, self.root, '2026-11-21', legacy_term)
            new_card = await platform_pg_card_edit._current_card(session, self.root, '2026-11-21', created['term_ids'][0])
            self.assertEqual([doc['id'] for doc in old_card['documents']], [record['document_id']])
            self.assertEqual([doc['id'] for doc in new_card['documents']], [new_doc['document_id']])
            rows = (await session.execute(text('SELECT id,path,sha256,company_id FROM documents ORDER BY id'))).mappings().all()
            self.assertEqual(len(rows), 2)
            self.assertEqual([row['company_id'] for row in rows], [created['company_id'], target_id])
            for row in rows:
                self.assertEqual((self.root / row['path']).read_bytes(), file_bytes)
                self.assertEqual(row['sha256'], file_hash)
            history = await session.scalar(text("SELECT count(*) FROM history WHERE entity='document' AND entity_id=:id AND action='company_relink'"),
                                           {'id': new_doc['document_id']})
            self.assertEqual(history, 1)

    async def test_company_relink_with_replacement_invoice_and_documents(self):
        async def execute(command, payload, key):
            return await operations.execute(self.sessions, command, payload, key, source_root=self.root)

        chat = await execute('chat', {'name': 'Synthetic', 'platform': 'telegram'}, 'create00000000001')
        event = sample()
        event['mapping']['chat_id'] = chat['chat_id']
        obs = event['observation']
        text_value = 'Synthetic 123456789 40700000000000000007 Revised Second'
        event['event']['text'] = text_value
        event['event']['raw_event']['message']['caption'] = text_value
        event['event']['raw_sha256'] = hashlib.sha256(sources.canonical(event['event']['raw_event']).encode()).hexdigest()
        await execute('source-mapping-set', {'schema_version': 1, 'archive_namespace': obs['archive_namespace'],
                      'telegram_chat_id': obs['telegram_chat_id'], 'chat_id': chat['chat_id'],
                      'expected_revision': None, 'reason': 'test'}, 'mapping000000001')
        reg = await execute('source-event-register', event, 'register00000001')
        file_bytes = b'synthetic bytes'
        file_hash = hashlib.sha256(file_bytes).hexdigest()
        attachment_id = event['event']['attachments'][0]['attachment_version_id']
        stage = await execute('source-file-stage', {'schema_version': 1, 'attachment_version_id': attachment_id,
            'source_version_id': reg['source_version_id'], 'name': 'test.pdf', 'size': len(file_bytes),
            'sha256': file_hash, 'data': base64.b64encode(file_bytes).decode()}, 'stage00000000001')
        published = await execute('source-file-publish', {'schema_version': 1, 'attachment_version_id': attachment_id,
            'source_version_id': reg['source_version_id'], 'blob_id': stage['blob_id'], 'expected_sha256': file_hash}, 'publish000000001')
        examples = json.loads((positions._SCHEMA_ROOT / 'серверный-api-v3.примеры.json').read_text())
        initial = copy.deepcopy(examples[0]['value']['payload'])
        initial['installation_namespace'] = obs['archive_namespace']
        initial['position_id'] = str(uuid4())
        initial['target'] = {'chat_id': chat['chat_id'], 'mapping_revision': '1'}
        initial['enrichment']['position_id'] = initial['position_id']
        initial['enrichment']['company']['name'] = 'Synthetic'
        initial['card']['company']['name'] = 'Synthetic'
        initial['card']['bank'] = {'bik': '123456789', 'account': '40700000000000000007', 'check': 'valid', 'decision': None}
        initial['source_links'] = [{'source_version_id': reg['source_version_id'], 'role': 'primary',
                                   'basis': 'telegram', 'decision_id': None, 'expected_revision': reg['revision']}]
        initial['documents'], initial['decisions'], initial['card']['provenance'] = [], [], []
        for field, value in (('company.name', 'Synthetic'), ('bank.bik', '123456789'), ('bank.account', '40700000000000000007')):
            offset = text_value.index(value)
            initial['card']['provenance'].append({'assertion_id': str(uuid4()), 'field': field, 'value': value, 'item_id': None,
                'source': {'type': 'message', 'reference_id': reg['source_version_id'], 'quote': value,
                           'start': offset, 'end': offset + len(value), 'page': None, 'region': None,
                           'decision_id': None, 'scope': [], 'decided_at': None}})
        initial['card']['kind'] = 'invoice'
        initial['card']['invoice'] = {'existing_id': None, 'expected_version': None, 'number': None, 'date': None,
            'due_date': None, 'amount': None, 'currency': None, 'subject': None, 'vat': None,
            'description': None, 'link_reason': 'synthetic invoice'}
        created = await execute('position-confirm', initial, 'confirm000000001')
        identity = {'schema_version': 3, 'installation_namespace': obs['archive_namespace'], 'position_id': initial['position_id']}
        text_request = {**identity, 'expected_revision': '1', 'expected_text_revision': None, 'text': 'Synthetic client text'}
        saved = await execute('position-text-save', text_request, 'text000000000001')
        self.assertEqual(saved['revision'], '2')
        text_schema = {'$ref': positions._SERVER_SCHEMA['$id'] + '#/$defs/response_position-text-save-v3'}
        self.assertTrue(Draft202012Validator(text_schema, registry=positions._REGISTRY, format_checker=FormatChecker()).is_valid(saved))
        self.assertEqual(saved['readback']['client_text']['text'], 'Synthetic client text')
        self.assertEqual(saved, await execute('position-text-save', text_request, 'text000000000001'))
        with self.assertRaises(positions.PositionConflict):
            await execute('position-text-save', text_request, 'text000000000002')
        enrich = copy.deepcopy(initial['enrichment'])
        noop = {**identity, 'expected_revision': '2', 'changes': {'provenance': initial['card']['provenance']},
                'reason': 'unchanged', 'decisions': [], 'enrichment': enrich}
        with self.assertRaisesRegex(ValueError, 'unchanged card'):
            await execute('position-update', noop, 'noop000000000001')
        with self.assertRaisesRegex(ValueError, 'empty card section'):
            await execute('position-update', {**noop, 'changes': {'terms': {}, 'provenance': initial['card']['provenance']}}, 'noop000000000002')
        decision_id = str(uuid4())
        decision = {'decision_id': decision_id, 'position_id': initial['position_id'], 'draft_revision': 'r2',
                    'actor_ref': 'operator', 'decided_at': '2026-11-22T10:00:00Z', 'reason': 'reviewed',
                    'supersedes': None, 'subject': {'type': 'field', 'field': 'terms.conditions', 'item_id': None,
                                                   'outcome': 'set', 'value': 'Synthetic terms'}}
        evidence = {'assertion_id': str(uuid4()), 'field': 'terms.conditions', 'item_id': None, 'value': 'Synthetic terms',
                    'source': {'type': 'user', 'reference_id': decision_id, 'quote': None, 'start': None, 'end': None,
                               'page': None, 'region': None, 'decision_id': decision_id,
                               'scope': [initial['position_id']], 'decided_at': decision['decided_at']}}
        update = {**identity, 'expected_revision': '2', 'changes': {'terms': {'conditions': 'Synthetic terms'},
                  'provenance': initial['card']['provenance'] + [evidence]}, 'reason': 'reviewed', 'decisions': [decision], 'enrichment': enrich}
        updated = await execute('position-update', update, 'update0000000001')
        self.assertEqual(updated['revision'], '3')
        self.assertEqual(updated['readback']['documents'], [])
        self.assertEqual(updated['readback']['card']['terms']['conditions'], 'Synthetic terms')
        self.assertEqual(updated['readback']['current_decisions'], [decision])
        self.assertTrue(updated['readback']['client_text']['stale'])
        schema = {'$ref': positions._SERVER_SCHEMA['$id'] + '#/$defs/response_position-update-v3'}
        self.assertTrue(Draft202012Validator(schema, registry=positions._REGISTRY, format_checker=FormatChecker()).is_valid(updated))
        document_link = {'source_version_id': reg['source_version_id'], 'attachment_version_id': attachment_id,
                         'attachment_revision': published['revision'], 'blob_id': stage['blob_id'], 'sha256': file_hash,
                         'role': 'invoice', 'basis': 'user', 'decision_id': str(uuid4())}
        link_decision = {'decision_id': document_link['decision_id'], 'position_id': initial['position_id'],
                         'draft_revision': 'r3', 'actor_ref': 'operator', 'decided_at': '2026-11-22T10:00:01Z',
                         'reason': 'reviewed', 'supersedes': None,
                         'subject': {'type': 'document_link', 'source_version_id': reg['source_version_id'],
                                     'attachment_version_id': attachment_id, 'sha256': file_hash, 'role': 'invoice',
                                     'outcome': 'confirm'}}
        link = {**identity, 'expected_revision': '3', 'add_sources': [], 'remove_sources': [],
                'add_documents': [document_link], 'remove_documents': [], 'reason': 'reviewed', 'decisions': [link_decision]}
        linked = await execute('position-links-update', link, 'link000000000001')
        self.assertEqual(linked['revision'], '4')
        link_schema = {'$ref': positions._SERVER_SCHEMA['$id'] + '#/$defs/response_position-links-update-v3'}
        self.assertTrue(Draft202012Validator(link_schema, registry=positions._REGISTRY, format_checker=FormatChecker()).is_valid(linked))
        record = linked['readback']['documents'][0]
        self.assertEqual(record['link']['sha256'], file_hash)
        async with self.sessions() as session:
            legacy_linked = await platform_pg_card_edit._current_card(session, self.root, '2026-11-21', created['term_ids'][0])
            self.assertEqual([doc['id'] for doc in legacy_linked['documents']], [record['document_id']])
        import platform_pg_entity_versions
        async with self.sessions.begin() as session:
            source_message = await session.scalar(text('SELECT message_id FROM s1_source_event WHERE source_version_id=:id'),
                                                  {'id': reg['source_version_id']})
            target_id = await session.scalar(text("INSERT INTO companies(name,inn_status) VALUES ('Second','missing') RETURNING id"))
            invoice_id = await session.scalar(text("INSERT INTO invoices(company_id,message_id,data,created_at) VALUES (:company,:message,'{}','test') RETURNING id"),
                                              {'company': target_id, 'message': source_message})
            version = await platform_pg_entity_versions.entity_version(session, 'invoice', invoice_id)
        revised = copy.deepcopy(enrich)
        revised['company']['name'] = 'Second'
        revised['company_resolution'] = {'action': 'use_existing', 'existing_company_id': target_id,
                                          'existing_company_revision': '1', 'reason': 'reviewed'}
        evidence_name = copy.deepcopy(initial['card']['provenance'][0])
        evidence_name['value'] = 'Second'
        evidence_name['source']['quote'] = 'Second'
        evidence_name['source']['start'] = text_value.index('Second')
        evidence_name['source']['end'] = evidence_name['source']['start'] + len('Second')
        request = {**identity, 'expected_revision': '4', 'reason': 'reviewed', 'enrichment': revised, 'decisions': [],
            'changes': {'company': {'existing_id': target_id, 'expected_version': '1', 'name': 'Second'},
                        'invoice': {'existing_id': invoice_id, 'expected_version': version},
                        'provenance': [evidence_name] + initial['card']['provenance'][1:] + [evidence]}}
        wrong_invoice = copy.deepcopy(request)
        wrong_invoice['changes']['invoice']['expected_version'] = '0' * 64
        with self.assertRaises(positions.PositionConflict):
            await execute('position-update', wrong_invoice, 'companyinvoicebad')
        changed = await execute('position-update', request, 'companyinvoice001')
        self.assertEqual(await execute('position-update', request, 'companyinvoice001'), changed)
        new_doc = changed['readback']['documents'][0]
        self.assertEqual(changed['readback']['card']['invoice']['existing_id'], invoice_id)
        self.assertNotEqual(new_doc['document_id'], record['document_id'])
        async with self.sessions() as session:
            docs = (await session.execute(text("SELECT d.id,d.company_id,dc.invoice_id,d.path FROM documents d "
                "JOIN document_classification dc ON dc.document_id=d.id ORDER BY d.id"))).mappings().all()
            self.assertEqual([(d['company_id'],d['invoice_id']) for d in docs],
                             [(created['company_id'],created['invoice_id']), (target_id,invoice_id)])
            self.assertTrue(all((self.root / d['path']).read_bytes() == file_bytes for d in docs))
            self.assertEqual(await session.scalar(text("SELECT invoice_id FROM invoice_offers WHERE offer_id=:id"),
                                                  {'id': created['offer_id']}), invoice_id)
