"""Synthetic v20 checks; never connect to an existing user instance."""
import json
import os
from pathlib import Path
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError

import platform_pg_agent_operations as operations
import platform_pg_card_search as cards
import platform_pg_chats as chats
import platform_pg_documents as documents
import platform_pg_queue as queue
import platform_pg_wa_events as events
import platform_pg_wa_migration_draft as migration
import platform_pg_wa_operations as wa_ops
from tests.test_pg_sources_v1 import SourcePostgresTests


class WALegacyIsolation(SourcePostgresTests):
    async def test_legacy_queue_search_and_document_do_not_expose_wa(self):
        wa = await operations.execute(self.sessions, 'chat', {'name': 'WA', 'platform': 'whatsapp'}, 'createwa00000001')
        receiver = await operations.execute(self.sessions, 'chat', {'name': 'recipient', 'platform': 'telegram'}, 'receiver00000001')
        async with self.sessions.begin() as db:
            await db.execute(text('UPDATE chats SET recipient=1 WHERE id=:id'), {'id': receiver['chat_id']})
        fixtures = json.loads((Path(__file__).resolve().parent.parent / 'Проект-WhatsApp-контракта' / 'fixtures.json').read_text())
        request = next(item['value'] for item in fixtures if item['valid'] and item['definition'] == 'request_wa-source-event-register-v2')
        async with self.engine.begin() as db:
            await migration.apply_draft(db, expected_database=make_url(os.environ['PG_SLICE_TEST_URL']).database, source_root=self.root)
            instance = str(await db.scalar(text('SELECT instance_ref FROM platform_instance')))
            await db.execute(text('UPDATE platform_schema_version SET version=20'))
        key = str(uuid4()); observation = request['payload']['observation']
        observation['archive_namespace'] = str(uuid4())
        request['payload'].update(instance_ref=instance, idempotency_key=key, mapping={'chat_id': wa['chat_id'], 'revision': '1'})
        source = {name: observation[name] for name in ('platform', 'archive_namespace', 'session_id', 'source_chat_id')}
        mapping = {'schema_version': 2, 'instance_ref': instance, 'idempotency_key': str(uuid4()), 'source': source,
                   'chat_id': wa['chat_id'], 'expected_revision': None, 'reason': 'test'}
        await wa_ops.execute_mapping(self.sessions, json.dumps({'command': 'wa-source-mapping-set-v2', 'payload': mapping}, ensure_ascii=False).encode(),
                                     mapping['idempotency_key'], actor_ref='synthetic')
        result = await wa_ops.execute_event(self.sessions, self.root, json.dumps(request, ensure_ascii=False).encode(), key)
        async with self.sessions.begin() as db:
            message = await db.scalar(text('SELECT message_id FROM s1_source_event WHERE event_id=:id'),
                                      {'id': UUID(result['payload']['result']['event_id'])})
            company = await db.scalar(text("INSERT INTO companies(name,inn_status) VALUES ('Synthetic', 'missing') RETURNING id"))
            offer = await db.scalar(text('INSERT INTO offers(company_id,message_id) VALUES (:company,:message) RETURNING id'),
                                    {'company': company, 'message': message})
            term = await db.scalar(text("INSERT INTO terms(offer_id,data) VALUES (:offer,'{}') RETURNING id"), {'offer': offer})
            telegram_message = await db.scalar(text("""INSERT INTO messages(chat_id,date,version,text,path,sha256,registered_at)
                VALUES (:chat,'2026-11-26',1,'telegram primary','synthetic-telegram.txt','hash','now') RETURNING id"""),
                {'chat': receiver['chat_id']})
            telegram_offer = await db.scalar(text('INSERT INTO offers(company_id,message_id) VALUES (:company,:message) RETURNING id'),
                                             {'company': company, 'message': telegram_message})
            telegram_term = await db.scalar(text("INSERT INTO terms(offer_id,data) VALUES (:offer,'{}') RETURNING id"), {'offer': telegram_offer})
            position_namespace, position_id = uuid4(), uuid4()
            with self.assertRaises(DBAPIError):
                async with db.begin_nested():
                    await db.execute(text("""INSERT INTO s1_position(installation_namespace,position_id,creation_fingerprint,snapshot,
                        creation_result,confirmation_request,offer_id,term_id,company_id,company_revision,contract_version)
                        VALUES (:ns,:position,'fingerprint','{}','{}','{}',:offer,:term,:company,1,4)"""),
                        {'ns': uuid4(), 'position': uuid4(), 'offer': telegram_offer, 'term': telegram_term, 'company': company})
            await db.execute(text("SELECT set_config('trading.wa_position_write','on',true)"))
            await db.execute(text("""INSERT INTO s1_position(installation_namespace,position_id,creation_fingerprint,snapshot,
                creation_result,confirmation_request,offer_id,term_id,company_id,company_revision,contract_version)
                VALUES (:ns,:position,'fingerprint','{}','{}','{}',:offer,:term,:company,1,4)"""),
                {'ns': position_namespace, 'position': position_id, 'offer': telegram_offer, 'term': telegram_term, 'company': company})
            await db.execute(text("SELECT set_config('trading.wa_position_write','off',true)"))
            legacy_offer = await db.scalar(text('INSERT INTO offers(company_id,message_id) VALUES (:company,:message) RETURNING id'),
                                           {'company': company, 'message': telegram_message})
            legacy_term = await db.scalar(text("INSERT INTO terms(offer_id,data) VALUES (:offer,'{}') RETURNING id"),
                                          {'offer': legacy_offer})
            document = await db.scalar(text("""INSERT INTO documents(message_id,company_id,name,path,sha256)
                VALUES (:message,:company,'synthetic.pdf','synthetic.pdf','hash') RETURNING id"""),
                {'message': message, 'company': company})
            wa_invoice = await db.scalar(text("""INSERT INTO invoices(company_id,message_id,data,created_at)
                VALUES (:company,:message,'{"number":"SYNTHETIC-1"}','now') RETURNING id"""),
                {'company': company, 'message': message})
            await db.execute(text("INSERT INTO invoice_offers(offer_id,invoice_id,reason) VALUES (:offer,:invoice,'synthetic')"),
                             {'offer': offer, 'invoice': wa_invoice})
            legacy_invoice = await db.scalar(text("""INSERT INTO invoices(company_id,message_id,data,created_at)
                VALUES (:company,:message,'{"number":"SYNTHETIC-1"}','now') RETURNING id"""),
                {'company': company, 'message': telegram_message})
            await db.execute(text("SELECT set_config('trading.wa_position_write','on',true)"))
            await db.execute(text('UPDATE s1_position SET invoice_id=:invoice WHERE term_id=:term'),
                             {'invoice': legacy_invoice, 'term': telegram_term})
            await db.execute(text("SELECT set_config('trading.wa_position_write','off',true)"))
            deal = await db.scalar(text("""INSERT INTO deals(term_id,executor_chat_id,offer,state,status,archived,created_at,updated_at)
                VALUES (:term,:chat,'{}'::jsonb,'{}'::jsonb,'created',false,now(),now()) RETURNING id"""),
                {'term': telegram_term, 'chat': receiver['chat_id']})
        async with self.sessions.begin() as db:
            await queue.sync_tasks(db, receiver['chat_id'], '2026-11-26')
            self.assertEqual(await db.scalar(text('SELECT count(*) FROM tasks')), 1)
            self.assertEqual([row['term_id'] for row in await queue.queue(db, self.root, receiver['chat_id'], '2026-11-26')], [legacy_term])
            self.assertEqual([row['term_id'] for row in (await cards.search(db, self.root, {'date': '2026-11-26'}))['items']], [legacy_term])
            self.assertEqual([row['count'] for row in await chats.sources(db, '2026-11-26')], [1])
            self.assertEqual(await documents.documents(db, self.root, company), [])
            import platform_pg_deal_source
            import platform_pg_deals
            self.assertIsNone(await platform_pg_deal_source.read(db, telegram_term))
            self.assertEqual((await platform_pg_deals.list_deals(db, {}))['total'], 0)
            with self.assertRaises(platform_pg_deals.DealError) as error:
                await platform_pg_deals.detail(db, deal)
            self.assertEqual(error.exception.status, 404)
            with self.assertRaisesRegex(ValueError, 'message not found'):
                await documents.agent_document_read(db, self.root, {'document_id': document})
            import platform_pg_invoices
            import platform_pg_prior_card
            import platform_pg_entity_versions
            import platform_pg_positions
            import platform_pg_positions_v2
            import agent_api
            with self.assertRaisesRegex(ValueError, 'message not found'):
                await platform_pg_invoices.invoice_show(db, self.root, wa_invoice)
            with self.assertRaises(agent_api.Conflict):
                await platform_pg_invoices.agent_update(db, {'invoice_id': legacy_invoice, 'reason': 'synthetic', 'data': {}}, check_version=False)
            for entity, identifier in (('document', document), ('invoice', wa_invoice), ('offer', offer), ('term', telegram_term)):
                with self.subTest(entity=entity), self.assertRaises(ValueError):
                    await platform_pg_entity_versions.entity_version(db, entity, identifier)
            identity = {'installation_namespace': str(position_namespace), 'position_id': str(position_id), 'cursor': None, 'limit': 10}
            with self.assertRaises(LookupError):
                await platform_pg_positions.position_show(db, {'schema_version': 3,
                    'installation_namespace': str(position_namespace), 'position_id': str(position_id)}, root=self.root)
            with self.assertRaises(LookupError):
                await platform_pg_positions_v2.position_show(db, {'schema_version': 2,
                    'installation_namespace': str(position_namespace), 'position_id': str(position_id)}, root=self.root)
            with self.assertRaises(LookupError):
                await platform_pg_positions.position_enrichment_history(db, {**identity, 'schema_version': 3})
            for command in ('position-decisions-list', 'position-provenance-history'):
                with self.subTest(command=command), self.assertRaises(LookupError):
                    await platform_pg_positions.position_audit_history(db, command, {**identity, 'schema_version': 2})
            self.assertNotIn(wa_invoice, [row['id'] for row in await platform_pg_invoices.invoice_matches(db, legacy_invoice)])
            previous = await platform_pg_prior_card.find(db, {'schema_version': 3, 'chat_id': receiver['chat_id'],
                'filter': {'kind': 'by_term', 'term_id': telegram_term}})
            self.assertEqual(previous['items'], [])
            await db.execute(text("""INSERT INTO history(entity,entity_id,action,data,at)
                VALUES ('term',:term,'import','WA-private','now'),('company',:company,'edit','legacy-keep','now')"""),
                {'term': term, 'company': company})
            issue = await db.scalar(text("""INSERT INTO history(entity,entity_id,action,data,at)
                VALUES ('document_issue',:invoice,'open',:data,'now') RETURNING id"""),
                {'invoice': legacy_invoice, 'data': json.dumps({'invoice_id': legacy_invoice})})
            await db.execute(text("SELECT set_config('trading.wa_position_write','on',true)"))
            await db.execute(text("""INSERT INTO history(entity,entity_id,action,data,at)
                VALUES ('document_issue',:issue,'resolve','{}','now')"""), {'issue': issue})
            await db.execute(text("""INSERT INTO history(entity,entity_id,action,data,at)
                VALUES ('company',:company,'edit','WA-company-private','now')"""), {'company': company})
            await db.execute(text("SELECT set_config('trading.wa_position_write','off',true)"))
            block_id = await db.scalar(text("""INSERT INTO blocks(chat_id,date,items,documents,plan_data,plan_hash,text,created_at)
                VALUES (:chat,'2026-11-26',:items,:documents,'[]','hash','private','now') RETURNING id"""),
                {'chat': receiver['chat_id'], 'items': json.dumps([{'term_id': term}]), 'documents': json.dumps([{'id': document}])})
            await db.execute(text("INSERT INTO web_blocks(block_id,version) VALUES (:id,'1')"), {'id': block_id})
            import platform_pg_blocks
            with self.assertRaisesRegex(ValueError, 'недоступны'):
                await platform_pg_blocks.block(db, self.root, block_id)
            import platform_pg_history
            import platform_pg_review
            history = await platform_pg_history.agent_history(db)
            self.assertIn('legacy-keep', [item['data'] for item in history['history']])
            self.assertNotIn('WA-private', [item['data'] for item in history['history']])
            self.assertNotIn('WA-company-private', [item['data'] for item in history['history']])
            self.assertEqual(history['blocks'], [])
            review = await platform_pg_review.review(db, self.root)
            self.assertNotIn(term, [row['term_id'] for row in review['items']])
            self.assertNotIn(telegram_term, [row['term_id'] for row in review['items']])
            self.assertEqual(review['documents'], [])
            self.assertIn(issue, [row['id'] for row in review['document_issues']])
            self.assertIn(issue, [row['id'] for row in await platform_pg_invoices.invoice_issues(db, self.root, legacy_invoice)])
            status = await platform_pg_review.status(db, self.root)
            self.assertEqual(status['blocks'], [])

    async def test_migration_rejects_missing_legacy_blob_and_preserves_it_after_repair(self):
        import base64
        import hashlib
        import platform_pg_sources_v1 as sources
        from tests.test_pg_sources_v1 import sample

        async def execute(command, payload, key):
            return await operations.execute(self.sessions, command, payload, key, source_root=self.root)
        chat = await execute('chat', {'name': 'Telegram', 'platform': 'telegram'}, 'create00000000001')
        payload = sample(); payload['mapping']['chat_id'] = chat['chat_id']; obs = payload['observation']
        await execute('source-mapping-set', {'schema_version': 1, 'archive_namespace': obs['archive_namespace'],
            'telegram_chat_id': obs['telegram_chat_id'], 'chat_id': chat['chat_id'], 'expected_revision': None, 'reason': 'test'}, 'mapping000000001')
        registered = await execute('source-event-register', payload, 'register00000001')
        raw = b'published legacy synthetic file'; digest = hashlib.sha256(raw).hexdigest()
        version = payload['event']['attachments'][0]['attachment_version_id']
        staged = await execute('source-file-stage', {'schema_version': 1, 'source_version_id': registered['source_version_id'],
            'attachment_version_id': version, 'name': 'test.pdf', 'size': len(raw), 'sha256': digest,
            'data': base64.b64encode(raw).decode()}, 'stage00000000001')
        await execute('source-file-publish', {'schema_version': 1, 'source_version_id': registered['source_version_id'],
            'attachment_version_id': version, 'blob_id': staged['blob_id'], 'expected_sha256': digest}, 'publish000000001')
        async with self.sessions() as db:
            path = await db.scalar(text('SELECT path FROM s1_source_blob'))
            before = await sources.event_find(db, {'schema_version': 1, 'archive_namespace': obs['archive_namespace'], 'update_id': '7'})
        actual_file = self.root / path
        actual_file.write_bytes(b'corrupt synthetic bytes')
        with self.assertRaisesRegex(ValueError, 'invalid event evidence'):
            async with self.engine.begin() as db:
                await migration.apply_draft(db, expected_database=make_url(os.environ['PG_SLICE_TEST_URL']).database, source_root=self.root)
        async with self.sessions() as db:
            self.assertIsNone(await db.scalar(text("SELECT to_regclass('s1_wa_mapping')")))
        actual_file.write_bytes(raw)
        async with self.engine.begin() as db:
            await migration.apply_draft(db, expected_database=make_url(os.environ['PG_SLICE_TEST_URL']).database, source_root=self.root)
        async with self.sessions() as db:
            after = await sources.event_find(db, {'schema_version': 1, 'archive_namespace': obs['archive_namespace'], 'update_id': '7'})
            read = await sources.file_read(db, self.root, {'schema_version': 1, 'attachment_version_id': version})
            self.assertEqual(before, after)
            self.assertEqual(base64.b64decode(read['data']), raw)
