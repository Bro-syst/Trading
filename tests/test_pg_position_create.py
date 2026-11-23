import copy
import base64
import hashlib
import json
import unittest
from uuid import UUID, uuid4
from unittest.mock import patch
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

import platform_pg_positions as positions
import platform_pg_card_edit
import platform_pg_sources_v1 as sources
from tests.test_pg_sources_v1 import SourcePostgresTests, sample
import web_core
import platform_pg_api
import platform_pg_entity_versions
from tests.test_pg_v3_route import request
from jsonschema import Draft202012Validator, FormatChecker


class PositionPostgresTests(SourcePostgresTests):
    async def test_confirm_and_show_two_positions(self):
        async def execute(cmd, data, key):
            import platform_pg_agent_operations as operations
            return await operations.execute(self.sessions, cmd, data, key, source_root=self.root)
        chat = await execute('chat', {'name': 'synthetic position', 'platform': 'telegram'}, 'create00000000001')
        event = sample(); event['mapping']['chat_id'] = chat['chat_id']; obs = event['observation']
        bank = {'bik': '123456789', 'account': None, 'check': 'valid', 'decision': None}
        for digit in range(10):
            account = '407' + '0'*16 + str(digit)
            if web_core.bank_key_status({'bik': bank['bik'], 'account': account}) == 'valid': bank['account'] = account; break
        original = 'Пример ' + bank['bik'] + ' ' + bank['account'] + ' Новое имя'
        event['event']['text'] = original
        raw = event['event']['raw_event']; raw['message']['caption'] = original
        event['event']['raw_sha256'] = hashlib.sha256(sources.canonical(raw).encode()).hexdigest()
        await execute('source-mapping-set', {'schema_version': 1, 'archive_namespace': obs['archive_namespace'],
            'telegram_chat_id': obs['telegram_chat_id'], 'chat_id': chat['chat_id'], 'expected_revision': None, 'reason': 'test'}, 'mapping000000001')
        reg = await execute('source-event-register', event, 'register00000001')
        document_bytes = b'synthetic document'; document_hash = hashlib.sha256(document_bytes).hexdigest()
        attachment = event['event']['attachments'][0]['attachment_version_id']
        stage = await execute('source-file-stage', {'schema_version': 1, 'attachment_version_id': attachment,
            'source_version_id': reg['source_version_id'], 'name': 'test.pdf', 'size': len(document_bytes),
            'sha256': document_hash, 'data': base64.b64encode(document_bytes).decode()}, 'stage00000000001')
        published = await execute('source-file-publish', {'schema_version': 1, 'attachment_version_id': attachment,
            'source_version_id': reg['source_version_id'], 'blob_id': stage['blob_id'], 'expected_sha256': document_hash}, 'publish000000001')
        examples = json.loads((positions._SCHEMA_ROOT / 'серверный-api-v3.примеры.json').read_text())
        payload = copy.deepcopy(examples[0]['value']['payload'])
        payload['position_id'] = str(uuid4()); payload['target'] = {'chat_id': chat['chat_id'], 'mapping_revision': '1'}
        payload['source_links'] = [{'source_version_id': reg['source_version_id'], 'role': 'primary', 'basis': 'telegram', 'decision_id': None, 'expected_revision': reg['revision']}]
        payload['card']['bank'] = bank; payload['card']['provenance'] = []; payload['decisions'] = []
        payload['client_text'] = {'text': 'Подтверждённый текст', 'expected_revision': None}
        payload['documents'] = [{'attachment_version_id': attachment, 'source_version_id': reg['source_version_id'],
            'attachment_revision': published['revision'], 'blob_id': stage['blob_id'], 'sha256': document_hash,
            'role': 'company', 'basis': 'telegram', 'decision_id': None}]
        payload['enrichment']['position_id'] = payload['position_id']
        async with self.sessions() as session:
            instance = await session.scalar(text('SELECT instance_ref FROM platform_instance'))
        payload['enrichment']['dadata_assessment'] = {'kind': 'dadata_assessment', 'assessment_id': str(uuid4()),
            'position_id': payload['position_id'], 'position_revision': payload['enrichment']['position_revision'],
            'target_instance_ref': str(instance), 'identity_snapshot': copy.deepcopy(payload['enrichment']['company']),
            'lookup_request_id': None, 'checked_at': None, 'status': 'not_checked', 'candidates': [],
            'selected_candidate_index': None, 'selection_reason': None, 'error_code': None}
        for field, value in (('company.name', 'Пример'), ('bank.bik', bank['bik']), ('bank.account', bank['account'])):
            start = original.index(value)
            payload['card']['provenance'].append({'assertion_id': str(uuid4()), 'field': field, 'value': value, 'item_id': None,
                'source': {'type': 'message', 'reference_id': reg['source_version_id'], 'quote': value, 'start': start,
                           'end': start + len(value), 'page': None, 'region': None, 'decision_id': None, 'scope': [], 'decided_at': None}})
        decision_id = str(uuid4()); decided_at = '2026-11-21T10:00:00+01:00'
        payload['card']['terms']['conditions'] = 'Условие подтверждено'
        payload['decisions'] = [{'decision_id': decision_id, 'position_id': payload['position_id'], 'draft_revision': '7',
            'actor_ref': 'operator', 'decided_at': decided_at, 'supersedes': None, 'reason': 'проверено',
            'subject': {'type': 'field', 'field': 'terms.conditions', 'item_id': None, 'outcome': 'set', 'value': 'Условие подтверждено'}}]
        payload['card']['provenance'].append({'assertion_id': str(uuid4()), 'field': 'terms.conditions',
            'value': 'Условие подтверждено', 'item_id': None,
            'source': {'type': 'user', 'reference_id': decision_id, 'quote': None, 'start': None, 'end': None,
                'page': None, 'region': None, 'decision_id': decision_id, 'scope': [payload['position_id']], 'decided_at': decided_at}})
        def reassign_position(value):
            value['position_id'] = str(uuid4()); value['enrichment']['position_id'] = value['position_id']
            value['enrichment']['dadata_assessment']['position_id'] = value['position_id']
            value['decisions'][0]['position_id'] = value['position_id']
            value['decisions'][0]['decision_id'] = str(uuid4())
            value['card']['provenance'][-1]['source']['decision_id'] = value['decisions'][0]['decision_id']
            value['card']['provenance'][-1]['source']['reference_id'] = value['decisions'][0]['decision_id']
            value['card']['provenance'][-1]['source']['scope'] = [value['position_id']]
        async def confirm(p):
            async with self.sessions.begin() as session:
                return await positions.position_confirm(session, self.root, p, [])
        with patch.dict('os.environ', {'TRADING_S1_EXPERIMENTAL': '1'}), patch('agent_api.authorize', return_value=True):
            app = platform_pg_api.create_app(self.sessions, source_root=self.root)
            status, created = await request(app, 'position-confirm', payload, execute=True, key='confirm000000000')
            self.assertEqual(status, 200)
        self.assertEqual(created['outcome'], 'created')
        self.assertEqual(created['readback']['client_text']['text'], 'Подтверждённый текст')
        async with self.sessions() as session:
            legacy = await platform_pg_card_edit._current_card(session, self.root, '2026-11-21', created['term_ids'][0])
            self.assertEqual(legacy['public_text']['text'], 'Подтверждённый текст')
            self.assertFalse(legacy['public_text']['stale'])
        validator = Draft202012Validator({'$ref': positions._SERVER_SCHEMA['$id'] + '#/$defs/response_position-confirm-v3'},
                                         registry=positions._REGISTRY, format_checker=FormatChecker())
        self.assertEqual(list(validator.iter_errors(created)), [])
        for statement in ('UPDATE terms SET data=data WHERE id=:id',
                          "INSERT INTO pricing(term_id,markup,reason,recorded_at) VALUES (:id,'1','test','test')",
                          "INSERT INTO history(entity,entity_id,action,data,at) VALUES ('public_text',:id,'save','{}','test')"):
            with self.assertRaises(DBAPIError) as raised:
                async with self.sessions.begin() as session:
                    await session.execute(text(statement), {'id': created['term_ids'][0]})
            self.assertEqual(raised.exception.orig.sqlstate, 'P0409')
        async with self.sessions.begin() as session:
            await session.execute(text("UPDATE companies SET name='Новое имя' WHERE id=:id"), {'id': created['company_id']})
            await session.execute(text("UPDATE documents SET status='unverified' WHERE company_id=:id"), {'id': created['company_id']})
        with self.assertRaises(platform_pg_card_edit.UnsupportedPositionVersion):
            async with self.sessions.begin() as session:
                await platform_pg_card_edit._lock_card(session, created['term_ids'][0])
        replay = await confirm(payload)
        self.assertEqual(replay['outcome'], 'existing')
        changed = copy.deepcopy(payload); changed['card']['terms']['conditions'] = 'changed'
        with self.assertRaises(positions.PositionConflict): await confirm(changed)
        with patch.dict('os.environ', {'TRADING_S1_EXPERIMENTAL': '1'}), patch('agent_api.authorize', return_value=True):
            app = platform_pg_api.create_app(self.sessions, source_root=self.root)
            status, result = await request(app, 'position-confirm', payload, execute=True, key='confirm000000001')
            self.assertEqual((status, result['outcome']), (200, 'existing'))
            status, recovery = await request(app, 'operation-status', {'idempotency_key': 'confirm000000000'})
            self.assertEqual((status, recovery['found'], recovery['result']), (200, True, created))
            status, result = await request(app, 'position-confirm', changed, execute=True, key='confirm000000002')
            self.assertEqual((status, result['error']['code']), (409, 'position_conflict'))
            status, result = await request(app, 'position-show', {'schema_version': 3, 'installation_namespace': payload['installation_namespace'], 'position_id': payload['position_id']})
            self.assertEqual((status, result['position']['card']), (200, payload['card']))
            failing = copy.deepcopy(payload); reassign_position(failing)
            failing['documents'][0]['role'] = 'invoice'
            files_before = {p for p in self.root.rglob('*') if p.is_file()}
            async with self.sessions() as session:
                counts_before = tuple([await session.scalar(text('SELECT count(*) FROM ' + table)) for table in ('companies', 'offers', 'terms', 'documents', 's1_position')])
            status, _ = await request(app, 'position-confirm', failing, execute=True, key='fail000000000001')
            self.assertEqual(status, 422)
            self.assertEqual({p for p in self.root.rglob('*') if p.is_file()}, files_before)
            async with self.sessions() as session:
                counts_after = tuple([await session.scalar(text('SELECT count(*) FROM ' + table)) for table in ('companies', 'offers', 'terms', 'documents', 's1_position')])
            self.assertEqual(counts_before, counts_after)
        async with self.sessions() as session:
            read = await positions.position_show(session, {'schema_version': 3, 'installation_namespace': payload['installation_namespace'], 'position_id': payload['position_id']}, root=self.root)
            self.assertEqual(read['position']['card'], payload['card'])
            self.assertEqual(read['position']['current_decisions'], payload['decisions'])
            self.assertEqual(read['position']['enrichment']['position_revision'], payload['enrichment']['position_revision'])
            self.assertEqual(read['position']['enrichment']['assessment_freshness'], 'stale')
        payload2 = copy.deepcopy(payload); reassign_position(payload2)
        created2 = await confirm(payload2)
        self.assertNotEqual(created2['offer_id'], created['offer_id'])
        self.assertNotEqual(created2['readback']['documents'][0]['document_id'], created['readback']['documents'][0]['document_id'])
        payload3 = copy.deepcopy(payload2); reassign_position(payload3)
        payload3['card']['kind'] = 'invoice'; payload3['documents'][0]['role'] = 'invoice'
        payload3['card']['invoice'] = {'existing_id': None, 'expected_version': None, 'number': None, 'date': None,
            'due_date': None, 'amount': None, 'currency': None, 'subject': None, 'vat': None,
            'description': None, 'link_reason': 'связь подтверждена'}
        created3 = await confirm(payload3)
        self.assertIsNotNone(created3['invoice_id'])
        async with self.sessions() as session:
            classification = await session.scalar(text('SELECT classification FROM document_classification WHERE document_id=:id'),
                {'id': created3['readback']['documents'][0]['document_id']})
            self.assertEqual(classification, 'invoice')
            company_revision = await session.scalar(text('SELECT revision FROM companies WHERE id=:id'), {'id': created['company_id']})
        payload4 = copy.deepcopy(payload); reassign_position(payload4)
        payload4['enrichment']['company']['name'] = 'Новое имя'
        payload4['enrichment']['dadata_assessment']['identity_snapshot']['name'] = 'Новое имя'
        payload4['enrichment']['company_resolution'] = {'action': 'use_existing', 'existing_company_id': created['company_id'],
            'existing_company_revision': str(company_revision), 'reason': 'выбор оператора'}
        payload4['card']['company']['existing_id'] = created['company_id']
        payload4['card']['company']['expected_version'] = str(company_revision)
        payload4['card']['company']['name'] = 'Новое имя'
        evidence = payload4['card']['provenance'][0]; evidence['value'] = 'Новое имя'
        evidence['source']['quote'] = 'Новое имя'; evidence['source']['start'] = original.index('Новое имя')
        evidence['source']['end'] = evidence['source']['start'] + len('Новое имя')
        linked = await confirm(payload4)
        self.assertEqual(linked['company_id'], created['company_id'])
        async with self.sessions.begin() as session:
            source_message = await session.scalar(text('SELECT message_id FROM s1_source_event WHERE source_version_id=:id'), {'id': UUID(reg['source_version_id'])})
            old_invoice = await session.scalar(text("INSERT INTO invoices(company_id,message_id,data,created_at) VALUES (:company,:message,'{}','test') RETURNING id"),
                {'company': created['company_id'], 'message': source_message})
            invoice_revision = await platform_pg_entity_versions.entity_version(session, 'invoice', old_invoice)
        payload5 = copy.deepcopy(payload4); reassign_position(payload5)
        payload5['card']['kind'] = 'invoice'; payload5['documents'][0]['role'] = 'invoice'
        payload5['card']['invoice'] = {'existing_id': old_invoice, 'expected_version': invoice_revision, 'number': None,
            'date': None, 'due_date': None, 'amount': None, 'currency': None, 'subject': None, 'vat': None,
            'description': None, 'link_reason': 'связь подтверждена'}
        invoice_position = await confirm(payload5)
        self.assertEqual(invoice_position['invoice_id'], old_invoice)
        async with self.sessions() as session:
            self.assertEqual(await session.scalar(text('SELECT data FROM invoices WHERE id=:id'), {'id': old_invoice}), '{}')
            self.assertEqual(await session.scalar(text('SELECT count(*) FROM invoice_offers WHERE invoice_id=:id'), {'id': old_invoice}), 1)
        stale = copy.deepcopy(payload4); reassign_position(stale)
        async with self.sessions.begin() as session:
            await session.execute(text('UPDATE companies SET name=name WHERE id=:id'), {'id': created['company_id']})
        with self.assertRaises(positions.PositionConflict): await confirm(stale)
