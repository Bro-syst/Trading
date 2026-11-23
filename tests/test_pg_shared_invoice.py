"""Shared invoice updates preserve all positions and existing legacy links."""
import asyncio
import copy
import hashlib
import json
from uuid import uuid4

from sqlalchemy import text
from jsonschema import Draft202012Validator, FormatChecker
import platform_pg_agent_operations as operations
import platform_pg_entity_versions
import platform_pg_invoices
import platform_pg_positions as positions
import platform_pg_sources_v1 as sources
from tests.test_pg_sources_v1 import SourcePostgresTests, sample


class SharedInvoiceTest(SourcePostgresTests):
    async def test_shared_invoice_positions_and_legacy_edit(self):
        async def execute(command, payload, key):
            return await operations.execute(self.sessions, command, payload, key, source_root=self.root)

        chat = await execute('chat', {'name': 'synthetic', 'platform': 'telegram'}, 'sharedchat0000001')
        event = sample()
        event['mapping']['chat_id'] = chat['chat_id']
        text_value = 'Пример 123456789 40700000000000000007 OLD NEW'
        event['event']['text'] = text_value
        event['event']['raw_event']['message']['caption'] = text_value
        event['event']['attachments'] = []
        event['event']['raw_sha256'] = hashlib.sha256(sources.canonical(event['event']['raw_event']).encode()).hexdigest()
        obs = event['observation']
        await execute('source-mapping-set', {'schema_version': 1, 'archive_namespace': obs['archive_namespace'],
            'telegram_chat_id': obs['telegram_chat_id'], 'chat_id': chat['chat_id'], 'expected_revision': None,
            'reason': 'synthetic'}, 'sharedmapping001')
        registered = await execute('source-event-register', event, 'sharedsource0001')
        async with self.sessions.begin() as session:
            company = await session.scalar(text("INSERT INTO companies(name,inn_status) VALUES ('Пример','missing') RETURNING id"))
            source_id = await session.scalar(text('SELECT message_id FROM s1_source_event WHERE source_version_id=:id'),
                                             {'id': registered['source_version_id']})
            invoice = await session.scalar(text("INSERT INTO invoices(company_id,message_id,data,created_at) VALUES (:company,:source,:data,'test') RETURNING id"),
                {'company': company, 'source': source_id, 'data': json.dumps({'number': 'OLD'})})
            legacy_offer = await session.scalar(text('INSERT INTO offers(company_id,message_id) VALUES (:company,:source) RETURNING id'),
                                                {'company': company, 'source': source_id})
            legacy_term = await session.scalar(text("INSERT INTO terms(offer_id,data) VALUES (:offer,'{}') RETURNING id"), {'offer': legacy_offer})
            await session.execute(text("INSERT INTO invoice_offers(offer_id,invoice_id,reason) VALUES (:offer,:invoice,'legacy')"),
                                  {'offer': legacy_offer, 'invoice': invoice})
            invoice_revision = await platform_pg_entity_versions.entity_version(session, 'invoice', invoice)

        example = json.loads((positions._SCHEMA_ROOT / 'серверный-api-v3.примеры.json').read_text())[0]['value']['payload']
        def make_position():
            payload = copy.deepcopy(example)
            payload['installation_namespace'] = obs['archive_namespace']
            payload['position_id'] = str(uuid4())
            payload['target'] = {'chat_id': chat['chat_id'], 'mapping_revision': '1'}
            payload['source_links'] = [{'source_version_id': registered['source_version_id'], 'role': 'primary',
                                        'basis': 'telegram', 'decision_id': None, 'expected_revision': registered['revision']}]
            payload['documents'] = []; payload['decisions'] = []
            payload['card']['kind'] = 'invoice'
            payload['card']['company'].update(existing_id=company, expected_version='1', name='Пример', inn=None, inn_status='missing')
            payload['card']['bank'] = {'bik':'123456789', 'account':'40700000000000000007', 'check':'valid', 'decision':None}
            payload['card']['invoice'] = {'existing_id':invoice, 'expected_version':invoice_revision, 'number':'OLD', 'date':None,
                'due_date':None, 'amount':None, 'currency':None, 'subject':None, 'vat':None, 'description':None, 'link_reason':'synthetic'}
            payload['enrichment']['position_id'] = payload['position_id']
            payload['enrichment']['company'].update(name='Пример', inn=None, kpp=None, ogrn=None)
            payload['enrichment']['company_resolution'] = {'action':'use_existing', 'existing_company_id':company,
                                                            'existing_company_revision':'1', 'reason':'synthetic'}
            payload['enrichment']['dadata_assessment'] = None
            payload['client_text'] = {'text':'synthetic client text', 'expected_revision':None}
            payload['card']['provenance'] = []
            for field, value in (('company.name','Пример'), ('bank.bik','123456789'),
                                 ('bank.account','40700000000000000007'), ('invoice.number','OLD')):
                start = text_value.index(value)
                payload['card']['provenance'].append({'assertion_id':str(uuid4()), 'field':field, 'value':value, 'item_id':None,
                    'source':{'type':'message', 'reference_id':registered['source_version_id'], 'quote':value,
                              'start':start, 'end':start + len(value), 'page':None, 'region':None,
                              'decision_id':None, 'scope':[], 'decided_at':None}})
            return payload

        first, second = make_position(), make_position()
        a = await execute('position-confirm', first, 'sharedconfirm001')
        b = await execute('position-confirm', second, 'sharedconfirm002')
        async with self.sessions.begin() as session:
            block = await session.scalar(text("""INSERT INTO blocks(chat_id,date,items,documents,plan_data,plan_hash,text,created_at)
                VALUES (:chat,'2026-11-21','[]','[]','{}','synthetic','sent original','synthetic') RETURNING id"""),
                {'chat': chat['chat_id']})
            await session.execute(text("""INSERT INTO sends(block_id,term_id,actual_text,actual_hash,recorded_at)
                VALUES (:block,:term,'sent original','original-hash','synthetic')"""),
                {'block': block, 'term': a['term_ids'][0]})
        evidence = copy.deepcopy(first['card']['provenance'])
        field = evidence[-1]
        field['value'] = 'NEW'; field['source']['quote'] = 'NEW'
        field['source']['start'] = text_value.index('NEW'); field['source']['end'] = field['source']['start'] + 3
        request = {'schema_version':3, 'installation_namespace':obs['archive_namespace'], 'position_id':first['position_id'],
                   'expected_revision':'1', 'reason':'operator', 'enrichment':first['enrichment'], 'decisions':[],
                   'changes':{'invoice':{'number':'NEW'}, 'provenance':evidence}}
        competing = {**request, 'position_id':second['position_id'], 'enrichment':second['enrichment']}
        outcomes = await asyncio.gather(execute('position-update', request, 'sharedupdate0001'),
                                        execute('position-update', competing, 'sharedupdate0002'), return_exceptions=True)
        self.assertEqual(sum(isinstance(item, positions.PositionConflict) for item in outcomes), 1, outcomes)
        changed = next(item for item in outcomes if isinstance(item, dict))
        self.assertEqual(changed['readback']['card']['invoice']['number'], 'NEW')
        winner = changed['position_id']
        other_id = second['position_id'] if winner == first['position_id'] else first['position_id']
        async with self.sessions() as session:
            other = await positions.position_show(session, {'schema_version':3, 'installation_namespace':obs['archive_namespace'],
                                                             'position_id':other_id}, root=self.root)
            self.assertEqual(other['revision'], '2')
            self.assertEqual(other['position']['card']['invoice']['number'], 'NEW')
            self.assertTrue(other['position']['client_text']['stale'])
            schema = {'$ref': positions._SERVER_SCHEMA['$id'] + '#/$defs/response_position-show-v3'}
            validator = Draft202012Validator(schema, registry=positions._REGISTRY, format_checker=FormatChecker())
            self.assertEqual(list(validator.iter_errors(other)), [])
            self.assertTrue(any(issue['code']=='shared_invoice_changed' for issue in other['position']['issues']))
            self.assertFalse(any(p['field']=='invoice.number' for p in other['position']['card']['provenance']))
            self.assertEqual(await session.scalar(text('SELECT count(*) FROM s1_position_history WHERE position_id=:id'),
                                                  {'id':other_id}), 2)
        async with self.sessions.begin() as session:
            before = await platform_pg_entity_versions.entity_version(session, 'invoice', invoice)
        await execute('invoice-update', {'invoice_id':invoice, 'expected_version':before,
                                        'data':{'number':'LEGACY'}, 'reason':'legacy'}, 'legacyupdate0001')
        async with self.sessions() as session:
            for position_id in (first['position_id'], second['position_id']):
                position = await positions.position_show(session, {'schema_version':3, 'installation_namespace':obs['archive_namespace'],
                                                                    'position_id':position_id}, root=self.root)
                self.assertEqual(position['position']['card']['invoice']['number'], 'LEGACY')
                self.assertTrue(position['position']['client_text']['stale'])
            self.assertEqual(await session.scalar(text('SELECT count(*) FROM invoice_offers WHERE invoice_id=:id'),
                                                  {'id':invoice}), 3)
            self.assertEqual(await session.scalar(text('SELECT offer_id FROM terms WHERE id=:id'), {'id':legacy_term}), legacy_offer)
        async with self.sessions.begin() as session:
            offer = (await session.execute(text('SELECT * FROM offers WHERE id=:id'), {'id': legacy_offer})).mappings().one()
            await platform_pg_invoices._invoice_to_company(session, offer, legacy_term)
        async with self.sessions() as session:
            self.assertEqual(await session.scalar(text('SELECT count(*) FROM invoice_offers WHERE invoice_id=:id'),
                                                  {'id':invoice}), 2)
            for position_id in (first['position_id'], second['position_id']):
                current = await positions.position_show(session, {'schema_version':3, 'installation_namespace':obs['archive_namespace'],
                                                                   'position_id':position_id}, root=self.root)
                self.assertEqual(current['position']['card']['invoice']['number'], 'LEGACY')

        async with self.sessions() as session:
            sent = (await session.execute(text('SELECT actual_text,actual_hash FROM sends WHERE term_id=:id'),
                                          {'id': a['term_ids'][0]})).mappings().one()
            self.assertEqual((sent['actual_text'], sent['actual_hash']), ('sent original', 'original-hash'))
