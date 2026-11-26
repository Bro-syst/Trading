"""Source v1 checks; PostgreSQL tests use an explicit disposable database."""
import base64
import asyncio
import copy
import hashlib
import json
import os
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
from sqlalchemy.exc import DBAPIError

import agent_api
import platform_pg_agent_operations as operations
import platform_pg_migrate
import platform_pg_sources_v1 as sources


def sample():
    raw = {'update_id': 7, 'message': {'message_id': 42, 'chat': {'id': -100001}, 'date': 1795251600, 'caption': 'пример'}}
    return {'schema_version': 1, 'observation': {'archive_namespace': '11111111-1111-4111-8111-111111111111', 'telegram_chat_id': '-100001', 'message_id': '42'},
        'mapping': {'chat_id': 1, 'revision': '1'}, 'event': {'update_id': '7', 'raw_event': raw,
        'raw_sha256': hashlib.sha256(sources.canonical(raw).encode()).hexdigest(),
        'relations': {'album_id': None, 'forward': None, 'channel_post': False, 'replies': []},
        'kind': 'message', 'sent_at': '2026-11-21T10:00:00+01:00', 'edited_at': None,
        'received_at': '2026-11-21T10:00:01+01:00', 'author': None, 'text': 'пример',
        'attachments': [{'attachment_id': '22222222-2222-4222-8222-222222222222',
        'attachment_version_id': '33333333-3333-4333-8333-333333333333', 'name': 'test.pdf', 'mime': 'application/pdf', 'size': None, 'sha256': None}]}}


class SourceValidationTests(unittest.TestCase):
    def test_order_decision_validation(self):
        body = {'schema_version': 1, 'observation_id': str(uuid4()), 'expected_revision': '2',
                'chosen_version_id': str(uuid4()), 'reason': ' Сверено '}
        self.assertEqual(sources.validate_order_decision(body)[-1], 'Сверено')
        for field, value in [('reason', '  '), ('reason', 'x' * 501), ('observation_id', 'invalid'), ('expected_revision', '')]:
            with self.subTest(field=field), self.assertRaises(ValueError):
                sources.validate_order_decision({**body, field: value})

    def test_raw_hash_and_identity(self):
        payload = sample()
        sources.validate_event(payload)
        for mutate in ('hash', 'identity', 'text'):
            item = copy.deepcopy(payload)
            if mutate == 'hash': item['event']['raw_sha256'] = '0' * 64
            if mutate == 'identity': item['observation']['message_id'] = '43'
            if mutate == 'text': item['event']['text'] = 'другое'
            with self.subTest(mutate=mutate), self.assertRaises(ValueError): sources.validate_event(item)

    def test_null_caption_is_distinct(self):
        payload = sample(); raw = payload['event']['raw_event']; del raw['message']['caption']
        payload['event']['text'] = None
        payload['event']['raw_sha256'] = hashlib.sha256(sources.canonical(raw).encode()).hexdigest()
        sources.validate_event(payload)
        payload['event']['text'] = ''
        with self.assertRaises(ValueError): sources.validate_event(payload)

    def test_typed_relations_must_match_raw_event(self):
        payload = sample()
        payload['event']['relations']['album_id'] = 'unobserved'
        with self.assertRaises(ValueError): sources.validate_event(payload)
        payload['event']['raw_event']['message']['media_group_id'] = 'unobserved'
        payload['event']['raw_sha256'] = hashlib.sha256(sources.canonical(payload['event']['raw_event']).encode()).hexdigest()
        sources.validate_event(payload)


@unittest.skipUnless(os.getenv('PG_SLICE_TEST_URL'), 'requires explicitly disposable PostgreSQL')
class SourcePostgresTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        url = make_url(os.environ['PG_SLICE_TEST_URL'])
        if url.drivername != 'postgresql+asyncpg' or not url.database: raise ValueError('invalid disposable DB')
        self.schema = 'test_source_' + uuid4().hex
        self.admin = create_async_engine(url, hide_parameters=True)
        async with self.admin.begin() as conn: await conn.execute(text(f'CREATE SCHEMA {self.schema}'))
        self.engine = create_async_engine(url, hide_parameters=True, connect_args={'server_settings': {'search_path': self.schema}})
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)
        await platform_pg_migrate.migrate(self.engine)
        self.temp = tempfile.TemporaryDirectory(); self.root = Path(self.temp.name).resolve()

    async def asyncTearDown(self):
        self.temp.cleanup(); await self.engine.dispose()
        async with self.admin.begin() as conn: await conn.execute(text(f'DROP SCHEMA {self.schema} CASCADE'))
        await self.admin.dispose()

    async def test_order_decision_cas_history_and_new_event(self):
        async def execute(cmd, data, key): return await operations.execute(self.sessions, cmd, data, key, source_root=self.root)
        chat = await execute('chat', {'name': 'synthetic', 'platform': 'telegram'}, 'create00000000001')
        payload = sample(); payload['mapping']['chat_id'] = chat['chat_id']; obs = payload['observation']
        await execute('source-mapping-set', {'schema_version': 1, 'archive_namespace': obs['archive_namespace'],
            'telegram_chat_id': obs['telegram_chat_id'], 'chat_id': chat['chat_id'], 'expected_revision': None, 'reason': 'test'}, 'mapping000000001')
        await execute('source-event-register', payload, 'register00000001')
        def edit(uid, caption):
            item = copy.deepcopy(payload); raw = item['event']['raw_event']['message']
            raw.update(caption=caption, edit_date=1795251700)
            item['event']['raw_event'] = {'update_id': uid, 'edited_message': raw}
            item['event'].update(update_id=str(uid), kind='edit', text=caption, edited_at='2026-11-21T10:01:40+01:00', attachments=[])
            item['event']['raw_sha256'] = hashlib.sha256(sources.canonical(item['event']['raw_event']).encode()).hexdigest()
            return item
        first = await execute('source-event-register', edit(8, 'first'), 'register00000002')
        second = await execute('source-event-register', edit(9, 'second'), 'register00000003')
        body = {'schema_version': 1, 'observation_id': first['observation_id'], 'expected_revision': second['revision'],
                'chosen_version_id': first['source_version_id'], 'reason': 'Сверено'}
        decision = await execute('source-order-decide', body, 'decision00000001')
        self.assertEqual(decision, await execute('source-order-decide', body, 'decision00000001'))
        with self.assertRaises(agent_api.Conflict): await execute('source-order-decide', body, 'decision00000002')
        async with self.sessions() as session:
            rows = (await session.execute(text('SELECT source_version_id,current_state,original_request FROM s1_source_event WHERE observation_id=:id ORDER BY revision'), {'id': UUID(first['observation_id'])})).mappings().all()
            self.assertEqual([r['current_state'] for r in rows], ['no', 'yes', 'no'])
            self.assertEqual(json.loads(rows[1]['original_request'])['payload'], edit(8, 'first'))
            self.assertEqual(await session.scalar(text('SELECT count(*) FROM s1_source_order_history')), 1)
        await execute('source-event-register', edit(10, 'third'), 'register00000004')
        async with self.sessions() as session:
            states = (await session.execute(text('SELECT current_state FROM s1_source_event WHERE observation_id=:id ORDER BY revision'), {'id': UUID(first['observation_id'])})).scalars().all()
            self.assertEqual(states, ['uncertain'] * 4)
        with self.assertRaises(agent_api.Conflict): await execute('source-order-decide', body, 'decision00000003')

    async def test_register_recover_and_publish(self):
        async def execute(cmd, data, key): return await operations.execute(self.sessions, cmd, data, key, source_root=self.root)
        chat = await execute('chat', {'name': 'synthetic', 'platform': 'telegram'}, 'create00000000001')
        payload = sample(); payload['mapping']['chat_id'] = chat['chat_id']
        obs = payload['observation']
        await execute('source-mapping-set', {'schema_version': 1, 'archive_namespace': obs['archive_namespace'],
            'telegram_chat_id': obs['telegram_chat_id'], 'chat_id': chat['chat_id'], 'expected_revision': None, 'reason': 'test'}, 'mapping000000001')
        registration = await execute('source-event-register', payload, 'register00000001')
        self.assertEqual(registration, await execute('source-event-register', payload, 'register00000001'))
        self.assertEqual(registration, await execute('source-event-register', payload, 'register00000002'))
        changed = copy.deepcopy(payload); changed['event']['attachments'][0]['name'] = 'other.pdf'
        with self.assertRaises(agent_api.Conflict): await execute('source-event-register', changed, 'register00000003')
        async with self.sessions() as session:
            recovered = await sources.event_find(session, {'schema_version': 1, 'archive_namespace': obs['archive_namespace'], 'update_id': '7'})
            self.assertEqual(recovered['original_request']['payload'], payload)
            self.assertEqual(recovered['original_result'], registration)
            message = await session.scalar(text('SELECT message_id FROM s1_source_event WHERE source_version_id=:id'), {'id': UUID(registration['source_version_id'])})
            self.assertIsNotNone(await session.scalar(text('SELECT id FROM messages WHERE id=:id'), {'id': message}))
        with self.assertRaises(DBAPIError):
            async with self.sessions.begin() as session:
                await session.execute(text("UPDATE messages SET text='changed' WHERE id=:id"), {'id': message})
        raw = b'synthetic pdf'; digest = hashlib.sha256(raw).hexdigest()
        stage_request = {'schema_version': 1, 'source_version_id': registration['source_version_id'],
            'attachment_version_id': payload['event']['attachments'][0]['attachment_version_id'], 'name': 'test.pdf',
            'size': len(raw), 'sha256': digest, 'data': base64.b64encode(raw).decode()}
        original_commit = self.sessions.class_.commit
        async def commit_then_lost(session):
            await original_commit(session)
            raise ConnectionError('synthetic lost response')
        with patch.object(self.sessions.class_, 'commit', commit_then_lost):
            with self.assertRaises(RuntimeError): await execute('source-file-stage', stage_request, 'stage00000000001')
        async with self.sessions() as session:
            stage_status = await operations.operation_status(session, {'idempotency_key': 'stage00000000001'})
        stage = await execute('source-file-stage', stage_request, 'stage00000000001')
        self.assertEqual(stage_status['result'], stage)
        publish_request = {'schema_version': 1, 'source_version_id': registration['source_version_id'],
            'attachment_version_id': payload['event']['attachments'][0]['attachment_version_id'], 'blob_id': stage['blob_id'], 'expected_sha256': digest}
        with patch.object(self.sessions.class_, 'commit', commit_then_lost):
            with self.assertRaises(RuntimeError): await execute('source-file-publish', publish_request, 'publish000000001')
        async with self.sessions() as session:
            recovery = await operations.operation_status(session, {'idempotency_key': 'publish000000001'})
            self.assertTrue(recovery['found'])
        published = await execute('source-file-publish', publish_request, 'publish000000001')
        self.assertEqual(recovery['result'], published)
        self.assertEqual(published['state'], 'published')
        async with self.sessions() as session:
            restored = await sources.file_read(session, self.root, {'schema_version': 1, 'attachment_version_id': published['attachment_version_id']})
            self.assertEqual(base64.b64decode(restored['data']), raw)
            found = await sources.source_find(session, self.root, {'schema_version': 1, **obs, 'cursor': None, 'limit': 1})
            self.assertEqual(found['versions'][0]['attachments'][0]['state'], 'published')
            self.assertEqual(found['versions'][0]['text'], 'пример')
            self.assertEqual(found['versions'][0]['update_id'], payload['event']['update_id'])
            self.assertEqual(found['versions'][0]['raw_sha256'], payload['event']['raw_sha256'])
        different = b'different bytes'
        with self.assertRaises(agent_api.Conflict):
            await execute('source-file-stage', {'schema_version': 1, 'source_version_id': registration['source_version_id'],
                'attachment_version_id': payload['event']['attachments'][0]['attachment_version_id'], 'name': 'test.pdf',
                'size': len(different), 'sha256': hashlib.sha256(different).hexdigest(), 'data': base64.b64encode(different).decode()}, 'stage00000000002')

    async def test_concurrent_registration_and_unknown_commit_recovery(self):
        async def execute(cmd, data, key): return await operations.execute(self.sessions, cmd, data, key, source_root=self.root)
        chat = await execute('chat', {'name': 'synthetic', 'platform': 'telegram'}, 'create00000000001')
        payload = sample(); payload['mapping']['chat_id'] = chat['chat_id']; obs = payload['observation']
        await execute('source-mapping-set', {'schema_version': 1, 'archive_namespace': obs['archive_namespace'],
            'telegram_chat_id': obs['telegram_chat_id'], 'chat_id': chat['chat_id'], 'expected_revision': None, 'reason': 'test'}, 'mapping000000001')
        first, second = await asyncio.gather(execute('source-event-register', payload, 'register00000001'),
                                              execute('source-event-register', payload, 'register00000002'))
        self.assertEqual(first, second)
        async with self.sessions() as session:
            self.assertEqual(await session.scalar(text('SELECT count(*) FROM messages')), 1)
            self.assertEqual(await session.scalar(text('SELECT count(*) FROM s1_source_event')), 1)
            recovered = await sources.event_find(session, {'schema_version': 1, 'archive_namespace': obs['archive_namespace'], 'update_id': '7'})
            self.assertEqual(recovered['original_result'], first)

    async def test_edits_are_versioned_and_paginated(self):
        async def execute(cmd, data, key): return await operations.execute(self.sessions, cmd, data, key, source_root=self.root)
        chat = await execute('chat', {'name': 'synthetic', 'platform': 'telegram'}, 'create00000000001')
        payload = sample(); payload['mapping']['chat_id'] = chat['chat_id']; obs = payload['observation']
        await execute('source-mapping-set', {'schema_version': 1, 'archive_namespace': obs['archive_namespace'],
            'telegram_chat_id': obs['telegram_chat_id'], 'chat_id': chat['chat_id'], 'expected_revision': None, 'reason': 'test'}, 'mapping000000001')
        await execute('source-event-register', payload, 'register00000001')
        edit = copy.deepcopy(payload)
        old = edit['event']['raw_event']['message']; old['caption'] = 'исправлено'; old['edit_date'] = 1795251700
        edit['event']['raw_event'] = {'update_id': 8, 'edited_message': old}
        edit['event'].update({'update_id': '8', 'kind': 'edit', 'text': 'исправлено', 'edited_at': '2026-11-21T10:01:40+01:00', 'attachments': []})
        edit['event']['raw_sha256'] = hashlib.sha256(sources.canonical(edit['event']['raw_event']).encode()).hexdigest()
        await execute('source-event-register', edit, 'register00000002')
        query = {'schema_version': 1, **obs, 'cursor': None, 'limit': 1}
        async with self.sessions() as session:
            page = await sources.source_find(session, self.root, query)
            self.assertEqual(page['versions'][0]['current'], 'no')
            self.assertIsNotNone(page['next_cursor'])
            page2 = await sources.source_find(session, self.root, {**query, 'cursor': page['next_cursor']})
            self.assertEqual(page2['versions'][0]['current'], 'yes')
            self.assertEqual(page2['versions'][0]['text'], 'исправлено')
            with self.assertRaises(ValueError):
                await sources.source_find(session, self.root, {**query, 'cursor': page['next_cursor'], 'message_id': '43'})

    async def test_whatsapp_migration_preflight_rejects_corrupt_legacy_evidence(self):
        import platform_pg_wa_migration_audit as audit

        async def execute(command, data, key):
            return await operations.execute(self.sessions, command, data, key, source_root=self.root)
        chat = await execute('chat', {'name': 'synthetic', 'platform': 'telegram'}, 'create00000000001')
        payload = sample()
        payload['mapping']['chat_id'] = chat['chat_id']
        obs = payload['observation']
        await execute('source-mapping-set', {'schema_version': 1, 'archive_namespace': obs['archive_namespace'],
            'telegram_chat_id': obs['telegram_chat_id'], 'chat_id': chat['chat_id'],
            'expected_revision': None, 'reason': 'test'}, 'mapping000000001')
        await execute('source-event-register', payload, 'register00000001')
        async with self.sessions.begin() as session:
            self.assertEqual(await audit.audit_legacy_sources(session, source_root=self.root), {'observations': 1, 'events': 1})
            await session.execute(text("UPDATE s1_source_event SET registration_fingerprint='bad'"))
            with self.assertRaisesRegex(ValueError, 'invalid event evidence'):
                await audit.audit_legacy_sources(session, source_root=self.root)

    async def test_whatsapp_mapping_draft_platform_and_cas(self):
        import platform_pg_wa_mapping as mapping
        import platform_pg_write_gateway as gateway
        import agent_api

        async with self.sessions.begin() as db:
            await db.execute(text('''CREATE TABLE s1_wa_mapping (
                archive_namespace uuid NOT NULL, session_id text NOT NULL, source_chat_id text NOT NULL,
                chat_id bigint NOT NULL REFERENCES chats(id), revision bigint NOT NULL,
                PRIMARY KEY(archive_namespace,session_id,source_chat_id))'''))
            await db.execute(text('''CREATE TABLE s1_wa_mapping_history (
                archive_namespace uuid NOT NULL, session_id text NOT NULL, source_chat_id text NOT NULL,
                chat_id bigint NOT NULL, revision bigint NOT NULL, reason text NOT NULL, actor_ref text NOT NULL)'''))
            instance = str(await db.scalar(text('SELECT instance_ref FROM platform_instance')))
        wa = await operations.execute(self.sessions, 'chat', {'name': 'WA', 'platform': 'whatsapp'}, 'createwa00000001')
        tg = await operations.execute(self.sessions, 'chat', {'name': 'TG', 'platform': 'telegram'}, 'createtg00000001')
        source = {'platform': 'whatsapp', 'archive_namespace': str(uuid4()), 'session_id': 'session', 'source_chat_id': 'group@opaque'}
        payload = {'schema_version': 2, 'instance_ref': instance, 'idempotency_key': str(uuid4()),
                   'source': source, 'chat_id': wa['chat_id'], 'expected_revision': None, 'reason': 'confirmed'}
        async with self.sessions.begin() as db:
            await gateway.acquire(db)
            result = await mapping.mapping_set(db, payload, actor_ref='agent')
            self.assertEqual(result['payload']['result']['mapping'], {'chat_id': wa['chat_id'], 'revision': '1'})
        async with self.sessions.begin() as db:
            await gateway.acquire(db)
            with self.assertRaises(agent_api.Conflict):
                await mapping.mapping_set(db, payload, actor_ref='agent')
            with self.assertRaises(mapping.ChatPlatformConflict):
                await mapping.mapping_set(db, {**payload, 'expected_revision': '1', 'chat_id': tg['chat_id']}, actor_ref='agent')
            result = await mapping.mapping_set(db, {**payload, 'expected_revision': '1'}, actor_ref='agent')
            self.assertEqual(result['payload']['result']['mapping']['revision'], '2')
        async with self.sessions() as db:
            query = {k: payload[k] for k in ('schema_version', 'instance_ref', 'source')}
            self.assertEqual((await mapping.mapping_get(db, query))['payload']['result']['mapping']['revision'], '2')
            self.assertEqual(await db.scalar(text('SELECT count(*) FROM s1_wa_mapping_history')), 2)
            with self.assertRaises(mapping.InstanceMismatch):
                await mapping.mapping_get(db, {**query, 'instance_ref': str(uuid4())})

    async def test_whatsapp_mapping_byte_exact_journal_draft(self):
        import platform_pg_wa_operations as wa_operations
        import agent_api

        import platform_pg_wa_migration_draft as draft
        async with self.engine.begin() as connection:
            await draft.apply_draft(connection, expected_database=make_url(os.environ['PG_SLICE_TEST_URL']).database, source_root=self.root)
            instance = str(await connection.scalar(text('SELECT instance_ref FROM platform_instance')))
        chat = await operations.execute(self.sessions, 'chat', {'name': 'WA', 'platform': 'whatsapp'}, 'createwa00000001')
        async with self.sessions.begin() as db:
            await db.execute(text('UPDATE platform_schema_version SET version=20'))
        key = str(uuid4())
        payload = {'schema_version': 2, 'instance_ref': instance, 'idempotency_key': key,
            'source': {'platform': 'whatsapp', 'archive_namespace': str(uuid4()), 'session_id': 's', 'source_chat_id': 'g'},
            'chat_id': chat['chat_id'], 'expected_revision': None, 'reason': 'test'}
        body = json.dumps({'command': 'wa-source-mapping-set-v2', 'payload': payload}, ensure_ascii=False).encode()
        first, second = await asyncio.gather(wa_operations.execute_mapping(self.sessions, body, key, actor_ref='agent'),
                                             wa_operations.execute_mapping(self.sessions, body, key, actor_ref='agent'))
        self.assertEqual(first, second)
        with self.assertRaises(agent_api.Conflict):
            await wa_operations.execute_mapping(self.sessions, body + b' ', key, actor_ref='agent')
        with self.assertRaises(ValueError):
            await wa_operations.execute_mapping(self.sessions, body, str(uuid4()), actor_ref='agent')
        async with self.sessions() as db:
            self.assertEqual(await db.scalar(text('SELECT count(*) FROM s1_wa_mapping_history')), 1)
            lookup = await wa_operations.operation_get(db, {'schema_version': 2, 'instance_ref': instance, 'idempotency_key': key})
            self.assertEqual(lookup['payload']['result']['operation_sha256'], hashlib.sha256(body).hexdigest())
            self.assertEqual(lookup['payload']['result']['result'], first['payload']['result'])
            missing = await wa_operations.operation_get(db, {'schema_version': 2, 'instance_ref': instance, 'idempotency_key': str(uuid4())})
            self.assertEqual(missing['payload']['result'], {'status': 'unknown'})
        async with self.sessions.begin() as db:
            await db.execute(text("""CREATE FUNCTION reject_wa_journal() RETURNS trigger LANGUAGE plpgsql AS $$
                BEGIN RAISE EXCEPTION 'synthetic failure'; END $$"""))
            await db.execute(text('''CREATE TRIGGER reject_wa_journal BEFORE INSERT ON s1_wa_operation
                FOR EACH ROW EXECUTE FUNCTION reject_wa_journal()'''))
        from sqlalchemy.exc import DBAPIError
        retry_key = str(uuid4())
        changed = {**payload, 'idempotency_key': retry_key, 'expected_revision': '1'}
        retry_body = json.dumps({'command': 'wa-source-mapping-set-v2', 'payload': changed}).encode()
        with self.assertRaises(DBAPIError):
            await wa_operations.execute_mapping(self.sessions, retry_body, retry_key, actor_ref='agent')
        async with self.sessions() as db:
            self.assertEqual(await db.scalar(text('SELECT revision FROM s1_wa_mapping')), 1)
            self.assertEqual(await db.scalar(text('SELECT count(*) FROM s1_wa_mapping_history')), 1)
            self.assertEqual(await db.scalar(text('SELECT count(*) FROM s1_wa_operation')), 1)

    async def test_whatsapp_migration_draft_preserves_legacy_and_rolls_back_corruption(self):
        import platform_pg_wa_migration_draft as draft

        async def execute(command, data, key):
            return await operations.execute(self.sessions, command, data, key, source_root=self.root)
        chat = await execute('chat', {'name': 'TG', 'platform': 'telegram'}, 'create00000000001')
        payload = sample()
        payload['mapping']['chat_id'] = chat['chat_id']
        obs = payload['observation']
        await execute('source-mapping-set', {'schema_version': 1, 'archive_namespace': obs['archive_namespace'],
            'telegram_chat_id': obs['telegram_chat_id'], 'chat_id': chat['chat_id'],
            'expected_revision': None, 'reason': 'test'}, 'mapping000000001')
        result = await execute('source-event-register', payload, 'register00000001')
        query = {'schema_version': 1, 'archive_namespace': obs['archive_namespace'], 'update_id': '7'}
        async with self.sessions() as db:
            before = await sources.event_find(db, query)
        async with self.engine.connect() as db:
            transaction = await db.begin()
            await db.execute(text("UPDATE s1_source_event SET registration_fingerprint='bad'"))
            with self.assertRaisesRegex(ValueError, 'invalid event evidence'):
                await draft.apply_draft(db, expected_database=make_url(os.environ['PG_SLICE_TEST_URL']).database, source_root=self.root)
            await transaction.rollback()
        async with self.engine.begin() as db:
            self.assertIsNone(await db.scalar(text("SELECT to_regclass('s1_wa_mapping')")))
            await draft.apply_draft(db, expected_database=make_url(os.environ['PG_SLICE_TEST_URL']).database, source_root=self.root)
        async with self.sessions() as db:
            self.assertEqual(await sources.event_find(db, query), before)
            self.assertEqual(await db.scalar(text('SELECT state_revision FROM s1_source_observation')), 0)
            self.assertEqual(await db.scalar(text('SELECT count(*) FROM s1_wa_event_id')), 1)
            self.assertEqual(await db.scalar(text('SELECT version FROM platform_schema_version')), 19)
        self.assertEqual(await execute('source-event-register', payload, 'register00000002'), result)

    async def test_whatsapp_draft_v1_state_revision_file_and_replay(self):
        import platform_pg_wa_migration_draft as draft
        import platform_pg_write_gateway as gateway
        async def execute(command, data, key):
            return await operations.execute(self.sessions, command, data, key, source_root=self.root)
        chat = await execute('chat', {'name': 'TG', 'platform': 'telegram'}, 'create00000000001')
        payload = sample(); payload['mapping']['chat_id'] = chat['chat_id']; obs = payload['observation']
        await execute('source-mapping-set', {'schema_version': 1, 'archive_namespace': obs['archive_namespace'],
            'telegram_chat_id': obs['telegram_chat_id'], 'chat_id': chat['chat_id'],
            'expected_revision': None, 'reason': 'test'}, 'mapping000000001')
        registered = await execute('source-event-register', payload, 'register00000001')
        async with self.engine.begin() as db:
            await draft.apply_draft(db, expected_database=make_url(os.environ['PG_SLICE_TEST_URL']).database, source_root=self.root)
            await db.execute(text('UPDATE platform_schema_version SET version=20'))
        edit = copy.deepcopy(payload)
        raw_message = edit['event']['raw_event']['message']
        raw_message['caption'] = 'edit'
        raw_message['edit_date'] = 1795251700
        edit['event']['raw_event'] = {'update_id': 8, 'edited_message': raw_message}
        edit['event'].update(update_id='8', kind='edit', text='edit', edited_at='2026-11-21T10:01:40+01:00', attachments=[])
        edit['event']['raw_sha256'] = hashlib.sha256(sources.canonical(edit['event']['raw_event']).encode()).hexdigest()
        for _ in range(2):
            async with self.sessions.begin() as db:
                await gateway.acquire(db)
                await sources.event_register(db, self.root, edit, [])
        async with self.sessions() as db:
            self.assertEqual(await db.scalar(text('SELECT state_revision FROM s1_source_observation')), 1)
        data = b'synthetic file'; sha = hashlib.sha256(data).hexdigest()
        stage = {'schema_version': 1, 'source_version_id': registered['source_version_id'],
            'attachment_version_id': payload['event']['attachments'][0]['attachment_version_id'],
            'name': 'test.pdf', 'size': len(data), 'sha256': sha, 'data': base64.b64encode(data).decode()}
        async def stage_file():
            async with self.sessions.begin() as db:
                await gateway.acquire(db)
                return await sources.file_stage(db, self.root, stage, [])
        staged = await stage_file()
        await stage_file()
        async with self.sessions() as db:
            self.assertEqual(await db.scalar(text('SELECT state_revision FROM s1_source_observation')), 2)
        publish = {'schema_version': 1, 'blob_id': staged['blob_id'], 'source_version_id': stage['source_version_id'],
                   'attachment_version_id': stage['attachment_version_id'], 'expected_sha256': sha}
        for _ in range(2):
            async with self.sessions.begin() as db:
                await gateway.acquire(db)
                await sources.file_publish(db, self.root, publish)
        async with self.sessions() as db:
            self.assertEqual(await db.scalar(text('SELECT state_revision FROM s1_source_observation')), 3)

    async def test_whatsapp_draft_hides_direct_uuid_from_legacy_source_operations(self):
        import platform_pg_wa_migration_draft as draft
        async def execute(command, data, key):
            return await operations.execute(self.sessions, command, data, key, source_root=self.root)
        chat = await execute('chat', {'name': 'TG', 'platform': 'telegram'}, 'create00000000001')
        payload = sample(); payload['mapping']['chat_id'] = chat['chat_id']; obs = payload['observation']
        await execute('source-mapping-set', {'schema_version': 1, 'archive_namespace': obs['archive_namespace'],
            'telegram_chat_id': obs['telegram_chat_id'], 'chat_id': chat['chat_id'],
            'expected_revision': None, 'reason': 'test'}, 'mapping000000001')
        await execute('source-event-register', payload, 'register00000001')
        wa_obs, wa_event, wa_source, attachment = uuid4(), uuid4(), uuid4(), uuid4()
        ns, event_key, raw = uuid4(), 'a' * 64, b'{}'
        async with self.engine.begin() as db:
            await draft.apply_draft(db, expected_database=make_url(os.environ['PG_SLICE_TEST_URL']).database, source_root=self.root)
            await db.execute(text('UPDATE platform_schema_version SET version=20'))
            await db.execute(text('''INSERT INTO s1_source_observation(id,archive_namespace,platform,wa_session_id,wa_chat_id,wa_message_id)
                VALUES (:id,:ns,'whatsapp','session','group','message')'''), {'id': wa_obs, 'ns': ns})
            await db.execute(text('''INSERT INTO s1_wa_event_identity(archive_namespace,wa_session_id,wa_event_key,event_kind,
                original_request,operation_sha256,original_result) VALUES (:ns,'session',:key,'version',:raw,:sha,:raw)'''),
                {'ns': ns, 'key': event_key, 'raw': raw, 'sha': hashlib.sha256(raw).hexdigest()})
            message_id = await db.scalar(text('''INSERT INTO messages(chat_id,date,time,author,source_id,version,text,path,sha256,registered_at)
                SELECT chat_id,date,time,author,'synthetic-wa',version,text,'synthetic-wa.txt',sha256,registered_at FROM messages LIMIT 1 RETURNING id'''))
            await db.execute(text('''INSERT INTO s1_source_event(event_id,source_version_id,observation_id,message_id,archive_namespace,
                update_id,revision,current_state,original_request,original_result,registration_fingerprint,platform,wa_session_id,wa_event_key,wa_event_kind)
                VALUES (:id,:source,:obs,:message,:ns,NULL,1,'uncertain','{}','{}',:sha,'whatsapp','session',:key,'version')'''),
                {'id': wa_event, 'source': wa_source, 'obs': wa_obs, 'message': message_id, 'ns': ns,
                 'sha': hashlib.sha256(raw).hexdigest(), 'key': event_key})
            await db.execute(text('''INSERT INTO s1_source_attachment(attachment_version_id,attachment_id,source_version_id,name)
                VALUES (:attachment,:id,:source,'wa.pdf')'''), {'attachment': attachment, 'id': uuid4(), 'source': wa_source})
        async with self.sessions.begin() as db:
            with self.assertRaisesRegex(ValueError, 'source missing'):
                await sources.require_telegram_sources(db, [wa_source])
            with self.assertRaisesRegex(ValueError, 'observation not found'):
                await sources.order_decide(db, {'schema_version': 1, 'observation_id': str(wa_obs), 'expected_revision': '1',
                    'chosen_version_id': str(wa_source), 'reason': 'test'})
            result = await sources.file_find(db, self.root, {'schema_version': 1, 'source_version_id': str(wa_source),
                'attachment_version_id': str(attachment)})
            self.assertEqual(result, {'schema_version': 1, 'found': False})
            with self.assertRaisesRegex(ValueError, 'attachment not found'):
                await sources.file_read(db, self.root, {'schema_version': 1, 'attachment_version_id': str(attachment)})

    async def test_whatsapp_draft_message_registration_and_recovery(self):
        import platform_pg_wa_migration_draft as draft
        import platform_pg_wa_operations as wa_ops
        import platform_pg_wa_events as events
        import agent_api
        fixtures = json.loads((Path(__file__).resolve().parent.parent / 'Проект-WhatsApp-контракта' / 'fixtures.json').read_text())
        request = copy.deepcopy(next(item['value'] for item in fixtures if item['valid'] and item['definition'] == 'request_wa-source-event-register-v2'))
        wa = await operations.execute(self.sessions, 'chat', {'name': 'WA', 'platform': 'whatsapp'}, 'createwa00000001')
        async with self.engine.begin() as db:
            await draft.apply_draft(db, expected_database=make_url(os.environ['PG_SLICE_TEST_URL']).database, source_root=self.root)
            instance = str(await db.scalar(text('SELECT instance_ref FROM platform_instance')))
            await db.execute(text('UPDATE platform_schema_version SET version=20'))
        key = str(uuid4()); source = request['payload']['observation']
        source['archive_namespace'] = str(uuid4())
        request['payload'].update(instance_ref=instance, idempotency_key=key, mapping={'chat_id': wa['chat_id'], 'revision': '1'})
        mapping_data = {'schema_version': 2, 'instance_ref': instance, 'idempotency_key': str(uuid4()),
            'source': {key: source[key] for key in ('platform', 'archive_namespace', 'session_id', 'source_chat_id')},
            'chat_id': wa['chat_id'], 'expected_revision': None, 'reason': 'test'}
        mapping_raw = json.dumps({'command': 'wa-source-mapping-set-v2', 'payload': mapping_data}, ensure_ascii=False).encode()
        await wa_ops.execute_mapping(self.sessions, mapping_raw, mapping_data['idempotency_key'], actor_ref='agent')
        attachment_id, attachment_version = str(uuid4()), str(uuid4())
        file_data = b'synthetic wa file'
        file_sha = hashlib.sha256(file_data).hexdigest()
        manifest = {'file_id': attachment_id, 'version_id': attachment_version, 'filename': 'sample.pdf',
                    'mime_type': 'application/pdf', 'size': len(file_data), 'sha256': file_sha}
        request['payload']['event']['attachments'] = [manifest]
        message = request['payload']['event']['raw_event']['payload']
        message['hasMedia'] = True
        message['media'] = {'filename': 'sample.pdf', 'mimetype': 'application/pdf'}
        digest = events._event_hash(json.dumps(request, ensure_ascii=False).encode())
        request['payload']['event']['event_key'] = request['payload']['event']['raw_sha256'] = digest
        raw = json.dumps(request, ensure_ascii=False).encode()
        first, second = await asyncio.gather(wa_ops.execute_event(self.sessions, self.root, raw, key),
                                              wa_ops.execute_event(self.sessions, self.root, raw, key))
        self.assertEqual(first, second)
        self.assertEqual(first['payload']['result']['observation_state_revision'], '1')
        async with self.sessions() as db:
            lookup = await wa_ops.operation_get(db, {'schema_version': 2, 'instance_ref': instance, 'idempotency_key': key})
            self.assertEqual(lookup['payload']['result']['event_identity']['observation'], source)
            self.assertEqual(await db.scalar(text('SELECT count(*) FROM s1_source_event WHERE platform=\'whatsapp\'')), 1)
            import platform_pg_messages
            message_id = await db.scalar(text("SELECT message_id FROM s1_source_event WHERE platform='whatsapp'"))
            with self.assertRaisesRegex(ValueError, 'message not found'):
                await platform_pg_messages.message_show(db, self.root, {'message_id': message_id})
            with self.assertRaisesRegex(ValueError, 'message not found'):
                await platform_pg_messages.source_read(db, self.root, {'message_id': message_id})
            with self.assertRaisesRegex(ValueError, 'message not found'):
                await platform_pg_messages.browser_message_show(db, self.root, message_id)
            readback = await events.event_get(db, {'schema_version': 2, 'instance_ref': instance,
                'event_id': first['payload']['result']['event_id']})
            self.assertEqual(readback['payload']['result']['event'], request['payload']['event'])
            observation = await events.observation_get(db, {'schema_version': 2, 'instance_ref': instance, 'observation': source})
            self.assertEqual(observation['payload']['result']['current_state'], 'current')
            self.assertEqual(observation['payload']['result']['event_ids'], [first['payload']['result']['event_id']])
            self.assertEqual(readback['payload']['result']['mapping'], request['payload']['mapping'])
            from jsonschema import Draft202012Validator, FormatChecker
            schema = json.loads((Path(__file__).resolve().parent.parent / 'Проект-WhatsApp-контракта' / 'source-v2.schema.json').read_text())
            Draft202012Validator({'$ref': '#/$defs/response_wa-source-event-get-v2', '$defs': schema['$defs']},
                                 format_checker=FormatChecker()).validate(readback)
        stage_key = str(uuid4())
        stage_request = {'command': 'wa-source-file-stage-v2', 'payload': {'schema_version': 2, 'instance_ref': instance,
            'idempotency_key': stage_key, 'event_id': first['payload']['result']['event_id'], 'attachment': manifest,
            'data_base64': base64.b64encode(file_data).decode(), 'expected_observation_state_revision': '1',
            'expected_attachment_revision': '1'}}
        stage_raw = json.dumps(stage_request, ensure_ascii=False).encode()
        staged = await wa_ops.execute_file(self.sessions, self.root, stage_raw, stage_key)
        self.assertEqual(await wa_ops.execute_file(self.sessions, self.root, stage_raw, stage_key), staged)
        self.assertEqual(staged['payload']['result']['observation_state_revision'], '2')
        publish_key = str(uuid4())
        publish_request = {'command': 'wa-source-file-publish-v2', 'payload': {'schema_version': 2, 'instance_ref': instance,
            'idempotency_key': publish_key, 'event_id': first['payload']['result']['event_id'], 'version_id': attachment_version,
            'blob_id': staged['payload']['result']['blob_id'], 'expected_sha256': file_sha,
            'expected_observation_state_revision': '2', 'expected_attachment_revision': '2'}}
        published = await wa_ops.execute_file(self.sessions, self.root, json.dumps(publish_request).encode(), publish_key)
        self.assertEqual(published['payload']['result']['observation_state_revision'], '3')
        for definition, value in [('response_wa-source-file-stage-v2', staged), ('response_wa-source-file-publish-v2', published)]:
            Draft202012Validator({'$ref': '#/$defs/' + definition, '$defs': schema['$defs']},
                                 format_checker=FormatChecker()).validate(value)
        async with self.sessions() as db:
            lookup = await wa_ops.operation_get(db, {'schema_version': 2, 'instance_ref': instance, 'idempotency_key': stage_key})
            self.assertEqual(lookup['payload']['result']['event_identity']['observation'], source)
            self.assertEqual(await db.scalar(text('SELECT state_revision FROM s1_source_observation WHERE platform=\'whatsapp\'')), 3)
            import platform_pg_wa_files as wa_files
            common = {'schema_version': 2, 'instance_ref': instance, 'event_id': first['payload']['result']['event_id'],
                      'version_id': attachment_version}
            file_info = await wa_files.read_file(db, self.root, {'command': 'wa-source-file-get-v2', 'payload': common})
            self.assertEqual(file_info['payload']['result']['attachment'], manifest)
            self.assertEqual(file_info['payload']['result']['server_state'], 'published')
            download = await wa_files.read_file(db, self.root, {'command': 'wa-source-file-read-v2',
                'payload': {**common, 'blob_id': staged['payload']['result']['blob_id']}})
            self.assertEqual(base64.b64decode(download['payload']['result']['data_base64']), file_data)
        late_key = str(uuid4())
        late_manifest = {**manifest, 'version_id': str(uuid4())}
        late = {'command': 'wa-source-attachment-register-v2', 'payload': {'schema_version': 2, 'instance_ref': instance,
            'idempotency_key': late_key, 'event_id': first['payload']['result']['event_id'], 'expected_event_revision': '1',
            'attachment': late_manifest, 'expected_observation_state_revision': '3'}}
        late_raw = json.dumps(late).encode()
        registered_late = await wa_ops.execute_file(self.sessions, self.root, late_raw, late_key)
        self.assertEqual(registered_late['payload']['result']['observation_state_revision'], '4')
        self.assertEqual(await wa_ops.execute_file(self.sessions, self.root, late_raw, late_key), registered_late)
        Draft202012Validator({'$ref': '#/$defs/response_wa-source-attachment-register-v2', '$defs': schema['$defs']},
                             format_checker=FormatChecker()).validate(registered_late)
        stale = copy.deepcopy(publish_request); stale['payload']['idempotency_key'] = str(uuid4())
        with self.assertRaises(agent_api.Conflict):
            await wa_ops.execute_file(self.sessions, self.root, json.dumps(stale).encode(), stale['payload']['idempotency_key'])
        different = copy.deepcopy(request); different['payload']['idempotency_key'] = str(uuid4())
        with self.assertRaises(agent_api.Conflict):
            await wa_ops.execute_event(self.sessions, self.root, json.dumps(different, ensure_ascii=False).encode(), different['payload']['idempotency_key'])
        unsupported = copy.deepcopy(request); unsupported['payload']['idempotency_key'] = str(uuid4()); unsupported['payload']['event']['kind'] = 'edit'
        with self.assertRaises((events.UnsupportedSourceFormat, ValueError)):
            await wa_ops.execute_event(self.sessions, self.root, json.dumps(unsupported, ensure_ascii=False).encode(), unsupported['payload']['idempotency_key'])
        edit = copy.deepcopy(request); edit_key = str(uuid4())
        edit['payload']['idempotency_key'] = edit_key
        edit_event = edit['payload']['event']
        edit_event.update(kind='edit', text='edited', edited_at='2026-11-26T10:01:00Z', attachments=[])
        edit_event['raw_event']['event'] = 'message.edited'
        edit_event['raw_event']['payload'].update(body='edited', editedTimestamp=1795687260)
        digest = events._event_hash(json.dumps(edit, ensure_ascii=False).encode())
        edit_event['event_key'] = edit_event['raw_sha256'] = digest
        edit_raw = json.dumps(edit, ensure_ascii=False).encode()
        edited = await wa_ops.execute_event(self.sessions, self.root, edit_raw, edit_key)
        self.assertEqual(edited['payload']['result']['event_revision'], '2')
        self.assertEqual(edited['payload']['result']['observation_state_revision'], '5')
        self.assertEqual(await wa_ops.execute_event(self.sessions, self.root, edit_raw, edit_key), edited)
        uncertain = copy.deepcopy(edit); uncertain_key = str(uuid4())
        uncertain['payload']['idempotency_key'] = uncertain_key
        uncertain_event = uncertain['payload']['event']
        uncertain_event.update(text='another edit', edited_at=None)
        uncertain_event['raw_event']['payload'].update(body='another edit')
        del uncertain_event['raw_event']['payload']['editedTimestamp']
        digest = events._event_hash(json.dumps(uncertain, ensure_ascii=False).encode())
        uncertain_event['event_key'] = uncertain_event['raw_sha256'] = digest
        recorded = await wa_ops.execute_event(self.sessions, self.root, json.dumps(uncertain, ensure_ascii=False).encode(), uncertain_key)
        self.assertEqual(recorded['payload']['result']['event_revision'], '3')
        self.assertEqual(recorded['payload']['result']['observation_state_revision'], '6')
        async with self.sessions() as db:
            observed = await events.observation_get(db, {'schema_version': 2, 'instance_ref': instance, 'observation': source})
            self.assertEqual(observed['payload']['result']['current_state'], 'uncertain')
            self.assertEqual(await db.scalar(text("SELECT count(*) FROM s1_source_event WHERE platform='whatsapp' AND current_state='uncertain'")), 3)
        vectors = json.loads((Path(__file__).resolve().parent.parent / 'Проект-WhatsApp-контракта' / 'event-vectors.json').read_text())
        revoked = copy.deepcopy(request); revoke_key = str(uuid4())
        revoked['payload']['idempotency_key'] = revoke_key
        raw_revoke = copy.deepcopy(vectors['revocation']['raw'])
        raw_revoke['payload']['before']['id'] = source['source_message_id']
        raw_revoke['payload']['before']['from'] = source['source_chat_id']
        raw_revoke['session'] = source['session_id']
        revoke_event = revoked['payload']['event']
        revoke_event.update(kind='delete', raw_event=raw_revoke, sent_at=None, edited_at=None, author=None, text=None,
                            attachments=[], relations=[])
        digest = events._event_hash(json.dumps(revoked, ensure_ascii=False).encode())
        revoke_event['event_key'] = revoke_event['raw_sha256'] = digest
        with self.assertRaises(events.UnsupportedSourceFormat):
            await wa_ops.execute_event(self.sessions, self.root, json.dumps(revoked, ensure_ascii=False).encode(), revoke_key)
        raw_revoke['payload']['revokedMessageId'] = source['source_message_id']
        digest = events._event_hash(json.dumps(revoked, ensure_ascii=False).encode())
        revoke_event['event_key'] = revoke_event['raw_sha256'] = digest
        revoke_raw = json.dumps(revoked, ensure_ascii=False).encode()
        deleted = await wa_ops.execute_event(self.sessions, self.root, revoke_raw, revoke_key)
        self.assertEqual(deleted['payload']['result']['observation_state_revision'], '7')
        self.assertEqual(await wa_ops.execute_event(self.sessions, self.root, revoke_raw, revoke_key), deleted)
        async with self.sessions() as db:
            observed = await events.observation_get(db, {'schema_version': 2, 'instance_ref': instance, 'observation': source})
            self.assertEqual(observed['payload']['result']['current_state'], 'uncertain')
            self.assertEqual(await db.scalar(text('SELECT count(*) FROM s1_source_blob')), 1)
            revoke_lookup = await wa_ops.operation_get(db, {'schema_version': 2, 'instance_ref': instance, 'idempotency_key': revoke_key})
            self.assertEqual(revoke_lookup['payload']['result']['result'], deleted['payload']['result'])
            read_revoke = await events.event_get(db, {'schema_version': 2, 'instance_ref': instance,
                'event_id': deleted['payload']['result']['event_id']})
            self.assertEqual(read_revoke['payload']['result']['event'], revoke_event)
            import platform_pg_wa_queries as wa_pages
            find = {'command': 'wa-source-find-v2', 'payload': {'schema_version': 2, 'instance_ref': instance,
                'source': {k: source[k] for k in ('platform', 'archive_namespace', 'session_id', 'source_chat_id')},
                'cursor': None, 'limit': 1}}
            history = {'command': 'wa-source-history-v2', 'payload': {'schema_version': 2, 'instance_ref': instance,
                'observation_id': first['payload']['result']['observation_id'], 'cursor': None, 'limit': 1}}
            with patch.dict(os.environ, {'AGENT_API_KEY': 'synthetic-key'}):
                found = await wa_pages.pages(db, find)
                self.assertEqual(found['payload']['result']['observation_ids'], [first['payload']['result']['observation_id']])
                self.assertIsNone(found['payload']['result']['next_cursor'])
                page = await wa_pages.pages(db, history)
                cursor = page['payload']['result']['next_cursor']
                self.assertIsNotNone(cursor)
                with self.assertRaises(ValueError):
                    await wa_pages.pages(db, {'command': history['command'], 'payload': {**history['payload'], 'cursor': cursor, 'limit': 2}})
                with self.assertRaises(ValueError):
                    await wa_pages.pages(db, {'command': history['command'], 'payload': {**history['payload'], 'cursor': cursor[:-2] + 'xx'}})
                seen = page['payload']['result']['event_ids']
                while cursor:
                    page = await wa_pages.pages(db, {'command': history['command'], 'payload': {**history['payload'], 'cursor': cursor}})
                    seen.extend(page['payload']['result']['event_ids'])
                    cursor = page['payload']['result']['next_cursor']
                self.assertEqual(sorted(seen), sorted([first['payload']['result']['event_id'], edited['payload']['result']['event_id'],
                                                     recorded['payload']['result']['event_id'], deleted['payload']['result']['event_id']]))
                self.assertEqual(page['payload']['result']['current_state'], 'uncertain')
                signed = wa_pages._encode(UUID(instance), 'wa-source-find-v2', ['x' * 512, 'y' * 512], 1, uuid4())
                self.assertLessEqual(len(signed), 512)
                with patch.dict(os.environ, {'AGENT_API_KEY': 'rotated-key'}):
                    with self.assertRaises(ValueError):
                        wa_pages._decode(signed, UUID(instance), 'wa-source-find-v2', ['x' * 512, 'y' * 512], 1)
            Draft202012Validator({'$ref': '#/$defs/response_wa-source-event-get-v2', '$defs': schema['$defs']},
                                 format_checker=FormatChecker()).validate(read_revoke)
        precise = copy.deepcopy(request); precise_key = str(uuid4())
        precise['payload']['idempotency_key'] = precise_key
        precise['payload']['observation']['source_message_id'] = 'precise-synthetic-message'
        precise['payload']['event']['raw_event']['payload'].update(id='precise-synthetic-message', hasMedia=False, media=None,
                                                                   precise='replace-with-exact-number')
        precise['payload']['event']['attachments'] = []
        def exact_bytes(value):
            return json.dumps(value, ensure_ascii=False).encode().replace(b'"replace-with-exact-number"', b'1.234567890123456789')
        digest = events._event_hash(exact_bytes(precise))
        precise['payload']['event']['event_key'] = precise['payload']['event']['raw_sha256'] = digest
        exact_raw = exact_bytes(precise)
        exact_result = await wa_ops.execute_event(self.sessions, self.root, exact_raw, precise_key)
        async with self.sessions() as db:
            response = await events.event_get(db, {'schema_version': 2, 'instance_ref': instance,
                'event_id': exact_result['payload']['result']['event_id']})
            response_raw = await events.event_response_bytes(db, response, exact_result['payload']['result']['event_id'])
            self.assertIn(b'1.234567890123456789', response_raw)
        reply = copy.deepcopy(request); reply_key = str(uuid4())
        reply['payload']['idempotency_key'] = reply_key
        reply['payload']['observation']['source_message_id'] = 'reply-synthetic-message'
        reply_event = reply['payload']['event']; reply_event['attachments'] = []
        reply_event['raw_event']['payload'].update(id='reply-synthetic-message', hasMedia=False, media=None,
            replyTo={'id': source['source_message_id'], 'body': 'quoted text'})
        reply_event['relations'] = [{'type': 'reply', 'source_chat_id': source['source_chat_id'],
                                     'source_message_id': source['source_message_id']}]
        digest = events._event_hash(json.dumps(reply, ensure_ascii=False).encode())
        reply_event['event_key'] = reply_event['raw_sha256'] = digest
        with self.assertRaises(events.UnsupportedSourceFormat):
            await wa_ops.execute_event(self.sessions, self.root, json.dumps(reply, ensure_ascii=False).encode(), reply_key)
        reply_event['relations'] = [{'type': 'unknown'}]
        reply_result = await wa_ops.execute_event(self.sessions, self.root, json.dumps(reply, ensure_ascii=False).encode(), reply_key)
        async with self.sessions() as db:
            reply_back = await events.event_get(db, {'schema_version': 2, 'instance_ref': instance,
                'event_id': reply_result['payload']['result']['event_id']})
            self.assertEqual(reply_back['payload']['result']['event']['relations'], [{'type': 'unknown'}])
        # A journal failure after source-file publication must roll back both.
        async with self.sessions.begin() as db:
            await db.execute(text("""CREATE FUNCTION reject_event_journal() RETURNS trigger LANGUAGE plpgsql AS $$
                BEGIN RAISE EXCEPTION 'synthetic failure'; END $$"""))
            await db.execute(text("""CREATE TRIGGER reject_event_journal BEFORE INSERT ON s1_wa_operation
                FOR EACH ROW EXECUTE FUNCTION reject_event_journal()"""))
        broken = copy.deepcopy(request); broken_key = str(uuid4())
        broken['payload']['idempotency_key'] = broken_key
        broken['payload']['observation']['source_message_id'] = 'new-synthetic-message'
        broken['payload']['event']['raw_event']['payload']['id'] = 'new-synthetic-message'
        broken['payload']['event']['attachments'] = []
        broken['payload']['event']['raw_event']['payload'].update(hasMedia=False, media=None)
        digest = events._event_hash(json.dumps(broken, ensure_ascii=False).encode())
        broken['payload']['event']['event_key'] = broken['payload']['event']['raw_sha256'] = digest
        before_files = {p for p in self.root.rglob('*') if p.is_file()}
        with self.assertRaises(DBAPIError):
            await wa_ops.execute_event(self.sessions, self.root, json.dumps(broken, ensure_ascii=False).encode(), broken_key)
        self.assertEqual({p for p in self.root.rglob('*') if p.is_file()}, before_files)
        async with self.sessions() as db:
            self.assertEqual(await db.scalar(text("SELECT count(*) FROM s1_source_observation WHERE platform='whatsapp'")), 3)
