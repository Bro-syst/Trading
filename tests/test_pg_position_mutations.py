"""Isolated PostgreSQL contract checks for mutable v3 cards."""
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
import platform_pg_positions as positions
import platform_pg_card_edit
import platform_pg_offer_fields
import platform_pg_entity_versions
import platform_pg_sources_v1 as sources
from tests.test_pg_sources_v1 import SourcePostgresTests, sample
from tests.test_pg_v3_route import request


class PositionMutationTests(SourcePostgresTests):
    async def test_mutations_revision_history_and_legacy_text(self):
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
            old_offer = await session.scalar(text('INSERT INTO offers(company_id,message_id) VALUES (:company,:message) RETURNING id'),
                                              {'company': created['company_id'], 'message': source_message})
            old_term = await session.scalar(text("INSERT INTO terms(offer_id,data) VALUES (:offer,:data) RETURNING id"),
                                             {'offer': old_offer, 'data': json.dumps({'category': 'legacy'})})
        unlink_decision = copy.deepcopy(link_decision)
        unlink_decision.update(decision_id=str(uuid4()), supersedes=link_decision['decision_id'])
        unlink_decision['subject']['outcome'] = 'unlink'
        unlink = {**identity, 'expected_revision': '4', 'add_sources': [], 'remove_sources': [],
                  'add_documents': [], 'remove_documents': [{'link_id': record['link_id'], 'expected_revision': record['revision'],
                        'decision_id': unlink_decision['decision_id']}], 'reason': 'reviewed', 'decisions': [unlink_decision]}
        unlinked = await execute('position-links-update', unlink, 'unlink0000000001')
        self.assertEqual(unlinked['revision'], '5')
        self.assertEqual(unlinked['readback']['documents'], [])
        async with self.sessions() as session:
            legacy_unlinked = await platform_pg_card_edit._current_card(session, self.root, '2026-11-21', created['term_ids'][0])
            self.assertEqual(legacy_unlinked['documents'], [])
            other_legacy = await platform_pg_card_edit._current_card(session, self.root, '2026-11-21', old_term)
            self.assertEqual([doc['id'] for doc in other_legacy['documents']], [record['document_id']])
        revised = copy.deepcopy(enrich)
        revised['company']['name'] = 'Revised'
        evidence_name = copy.deepcopy(initial['card']['provenance'][0])
        evidence_name['value'] = 'Revised'
        evidence_name['source']['quote'] = 'Revised'
        evidence_name['source']['start'] = text_value.index('Revised')
        evidence_name['source']['end'] = evidence_name['source']['start'] + len('Revised')
        change_company = {**identity, 'expected_revision': '5',
            'changes': {'company': {'name': 'Revised'},
                        'provenance': [evidence_name] + initial['card']['provenance'][1:] + [evidence]},
            'enrichment': revised, 'reason': 'reviewed', 'decisions': []}
        revised_card = await execute('position-update', change_company, 'update0000000002')
        self.assertEqual(revised_card['readback']['card']['company']['name'], 'Revised')
        self.assertEqual(revised_card['revision'], '6')
        async with self.sessions() as session:
            self.assertEqual(await session.scalar(text('SELECT name FROM companies WHERE id=:id'),
                                                  {'id': created['company_id']}), 'Revised')
        invoice = {'existing_id': None, 'expected_version': None, 'number': None, 'date': None, 'due_date': None,
                   'amount': None, 'currency': None, 'subject': None, 'vat': None, 'description': None,
                   'link_reason': 'reviewed invoice'}
        prior_evidence = [evidence_name] + initial['card']['provenance'][1:] + [evidence]
        to_invoice = {**identity, 'expected_revision': '6', 'reason': 'reviewed type', 'enrichment': revised,
                      'decisions': [], 'changes': {'kind': 'invoice', 'invoice': invoice, 'provenance': prior_evidence}}
        invoiced = await execute('position-update', to_invoice, 'kind000000000001')
        self.assertEqual(invoiced['readback']['kind'], 'invoice')
        self.assertTrue(Draft202012Validator(schema, registry=positions._REGISTRY, format_checker=FormatChecker()).is_valid(invoiced))
        self.assertEqual(invoiced['revision'], '7')
        to_company = {**identity, 'expected_revision': '7', 'reason': 'reviewed type', 'enrichment': revised,
                      'decisions': [], 'changes': {'kind': 'company', 'invoice': None, 'provenance': prior_evidence}}
        company = await execute('position-update', to_company, 'kind000000000002')
        self.assertEqual(company['readback']['kind'], 'company')
        self.assertEqual(company['revision'], '8')
        selected_decisions = []
        extra_evidence = []
        for field, value in (('source_rate', '3'), ('markup_pp', '1'), ('final_rate', '4')):
            identifier = str(uuid4())
            selected = {'decision_id': identifier, 'position_id': initial['position_id'], 'draft_revision': 'r6',
                'actor_ref': 'operator', 'decided_at': '2026-11-22T10:00:00Z', 'reason': 'reviewed',
                'supersedes': None, 'subject': {'type': 'field', 'field': 'terms.' + field, 'item_id': None,
                                               'outcome': 'set', 'value': value}}
            selected_decisions.append(selected)
            extra_evidence.append({'assertion_id': str(uuid4()), 'field': 'terms.' + field, 'item_id': None, 'value': value,
                'source': {'type': 'user', 'reference_id': identifier, 'quote': None, 'start': None, 'end': None,
                           'page': None, 'region': None, 'decision_id': identifier,
                           'scope': [initial['position_id']], 'decided_at': selected['decided_at']}})
        prior_evidence = [evidence_name] + initial['card']['provenance'][1:] + [evidence]
        set_prices = {**identity, 'expected_revision': '8', 'reason': 'reviewed', 'enrichment': revised,
            'decisions': selected_decisions,
            'changes': {'terms': {'source_rate': '3', 'markup_pp': '1', 'final_rate': '4'},
                        'provenance': prior_evidence + extra_evidence}}
        priced = await execute('position-update', set_prices, 'pricing000000001')
        self.assertEqual(priced['revision'], '9')
        async with self.sessions() as session:
            self.assertEqual((await platform_pg_offer_fields.price_info(session, created['term_ids'][0], {'rate': '3'}))['markup'], '1')
        clear_decision = copy.deepcopy(selected_decisions[1])
        clear_decision.update(decision_id=str(uuid4()), supersedes=selected_decisions[1]['decision_id'])
        clear_decision['subject'].update(outcome='clear', value=None)
        clear_evidence = copy.deepcopy(extra_evidence[1])
        clear_evidence['value'] = None
        clear_evidence['source']['decision_id'] = clear_decision['decision_id']
        clear_evidence['source']['reference_id'] = clear_decision['decision_id']
        clear_request = {**identity, 'expected_revision': '9', 'reason': 'reviewed', 'enrichment': revised,
            'decisions': [clear_decision], 'changes': {'terms': {'markup_pp': None},
                'provenance': prior_evidence + [extra_evidence[0], clear_evidence, extra_evidence[2]]}}
        cleared = await execute('position-update', clear_request, 'pricing000000002')
        self.assertIsNone(cleared['readback']['card']['terms']['markup_pp'])
        async with self.sessions() as session:
            self.assertIsNone((await platform_pg_offer_fields.price_info(session, created['term_ids'][0], {'rate': '3'}))['markup'])
            self.assertEqual(await session.scalar(text('SELECT count(*) FROM pricing WHERE term_id=:id'), {'id': created['term_ids'][0]}), 1)
        async with self.sessions.begin() as session:
            second_id = await session.scalar(text("INSERT INTO companies(name,inn,inn_status) VALUES ('Second',NULL,'missing') RETURNING id"))
        selected_identity = copy.deepcopy(revised)
        selected_identity['company']['name'] = 'Second'
        selected_identity['company_resolution'] = {'action': 'use_existing', 'existing_company_id': second_id,
                                                    'existing_company_revision': '1', 'reason': 'reviewed identity'}
        second_evidence = copy.deepcopy(evidence_name)
        second_evidence['value'] = 'Second'
        second_evidence['source']['quote'] = 'Second'
        second_evidence['source']['start'] = text_value.index('Second')
        second_evidence['source']['end'] = second_evidence['source']['start'] + len('Second')
        company_change = {**identity, 'expected_revision': cleared['revision'], 'reason': 'reviewed identity',
            'enrichment': selected_identity, 'decisions': [],
            'changes': {'company': {'existing_id': second_id, 'expected_version': '1', 'name': 'Second'},
                'provenance': [second_evidence] + initial['card']['provenance'][1:] +
                              [evidence, extra_evidence[0], clear_evidence, extra_evidence[2]]}}
        reselected = await execute('position-update', company_change, 'reselect00000001')
        self.assertEqual(reselected['readback']['card']['company']['name'], 'Second')
        async with self.sessions() as session:
            self.assertEqual(await session.scalar(text('SELECT company_id FROM offers WHERE id=:id'),
                                                  {'id': created['offer_id']}), second_id)
        async with self.sessions.begin() as session:
            invoice_one = await session.scalar(text("INSERT INTO invoices(company_id,message_id,data,created_at) VALUES (:company,:message,'{}','test') RETURNING id"),
                                               {'company': second_id, 'message': source_message})
            invoice_two = await session.scalar(text("INSERT INTO invoices(company_id,message_id,data,created_at) VALUES (:company,:message,'{}','test') RETURNING id"),
                                               {'company': second_id, 'message': source_message})
            version_one = await platform_pg_entity_versions.entity_version(session, 'invoice', invoice_one)
            version_two = await platform_pg_entity_versions.entity_version(session, 'invoice', invoice_two)
        invoice_payload = {**invoice, 'existing_id': invoice_one, 'expected_version': version_one}
        remaining_evidence = [second_evidence] + initial['card']['provenance'][1:] + [evidence, extra_evidence[0], clear_evidence, extra_evidence[2]]
        choose_invoice = {**identity, 'expected_revision': reselected['revision'], 'reason': 'reviewed invoice',
            'enrichment': selected_identity, 'decisions': [],
            'changes': {'kind': 'invoice', 'invoice': invoice_payload, 'provenance': remaining_evidence}}
        first_invoice = await execute('position-update', choose_invoice, 'invoice000000001')
        self.assertEqual(first_invoice['readback']['card']['invoice']['existing_id'], invoice_one)
        replacement = {**identity, 'expected_revision': first_invoice['revision'], 'reason': 'reviewed invoice',
            'enrichment': selected_identity, 'decisions': [],
            'changes': {'invoice': {'existing_id': invoice_two, 'expected_version': version_two},
                        'provenance': remaining_evidence}}
        replaced = await execute('position-update', replacement, 'invoice000000002')
        self.assertEqual(replaced['readback']['card']['invoice']['existing_id'], invoice_two)
        async with self.sessions() as session:
            self.assertEqual(await session.scalar(text('SELECT invoice_id FROM invoice_offers WHERE offer_id=:id'),
                                                  {'id': created['offer_id']}), invoice_two)
            self.assertEqual(await session.scalar(text('SELECT count(*) FROM invoices WHERE id IN (:a,:b)'),
                                                  {'a': invoice_one, 'b': invoice_two}), 2)
        async with self.sessions.begin() as session:
            block_id = await session.scalar(text("""INSERT INTO blocks(chat_id,date,items,documents,plan_data,plan_hash,text,created_at)
                VALUES (:chat,'2026-11-21','[]','[]','{}','synthetic','synthetic','synthetic') RETURNING id"""), {'chat': chat['chat_id']})
            await session.execute(text("INSERT INTO sends(block_id,term_id,recorded_at) VALUES (:block,:term,'synthetic')"),
                                  {'block': block_id, 'term': created['term_ids'][0]})
        forbidden = {**identity, 'expected_revision': replaced['revision'], 'reason': 'reviewed type',
                     'enrichment': selected_identity, 'decisions': [],
                     'changes': {'kind': 'company', 'invoice': None, 'provenance': remaining_evidence}}
        with self.assertRaisesRegex(ValueError, 'recorded sends'):
            await execute('position-update', forbidden, 'sentblock0000001')
        async with self.sessions() as session:
            current = await positions.position_show(session, identity, root=self.root)
            self.assertEqual(current['revision'], replaced['revision'])
            self.assertEqual(current['position']['kind'], 'invoice')
        async with self.sessions() as session:
            history = await positions.position_enrichment_history(session, {**identity, 'cursor': None, 'limit': 2})
            self.assertEqual([x['sequence'] for x in history['items']], ['1','2'])
            page = await positions.position_enrichment_history(session, {**identity, 'cursor': history['next_cursor'], 'limit': 2})
            self.assertEqual([x['sequence'] for x in page['items']], ['3','4'])
            current = await positions.position_show(session, identity, root=self.root)
            self.assertEqual(current['creation_fingerprint'], created['creation_fingerprint'])
        with patch.dict('os.environ', {'TRADING_S1_EXPERIMENTAL': '1'}), patch('agent_api.authorize', return_value=True):
            app = platform_pg_api.create_app(self.sessions, source_root=self.root)
            status, shown = await request(app, 'position-enrichment-history', {**identity, 'cursor': None, 'limit': 10})
            self.assertEqual(status, 200, shown)
            audit_identity = {**identity, 'schema_version': 2, 'cursor': None, 'limit': 2}
            status, decisions_page = await request(app, 'position-decisions-list', audit_identity)
            self.assertEqual(status, 200, decisions_page)
            definition = {'$ref': positions._SERVER_SCHEMA['$id'] + '#/$defs/response_position-decisions-list-v2'}
            self.assertTrue(Draft202012Validator(definition, registry=positions._REGISTRY, format_checker=FormatChecker()).is_valid(decisions_page), decisions_page)
            self.assertIsNotNone(decisions_page['next_cursor'])
            status, subsequent = await request(app, 'position-decisions-list', {**audit_identity, 'cursor': decisions_page['next_cursor']})
            self.assertEqual(status, 200, subsequent)
            self.assertNotEqual(decisions_page['items'][0]['decision']['decision_id'], subsequent['items'][0]['decision']['decision_id'])
            status, provenance_page = await request(app, 'position-provenance-history', audit_identity)
            self.assertEqual(status, 200, provenance_page)
            definition = {'$ref': positions._SERVER_SCHEMA['$id'] + '#/$defs/response_position-provenance-history-v2'}
            self.assertTrue(Draft202012Validator(definition, registry=positions._REGISTRY, format_checker=FormatChecker()).is_valid(provenance_page), provenance_page)
            status, error = await request(app, 'position-provenance-history', {**audit_identity, 'cursor': 'invalid'})
            self.assertEqual((status, error['schema_version'], error['error']['code']), (422, 2, 'invalid_input'))
