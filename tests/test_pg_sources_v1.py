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
