"""Isolated A→B replacement with real archive projections and fake delivery."""
import json
import os
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.engine import make_url
from starlette.datastructures import QueryParams

import collector
import platform_pg_telegram as telegram
import platform_pg_telegram_archive as archive
import platform_pg_telegram_bindings as bindings
import platform_pg_telegram_operations as operations
import platform_pg_telegram_files as files
import platform_pg_telegram_routes as routes
import platform_pg_telegram_preview as preview
import platform_pg_telegram_roles as roles
import platform_pg_telegram_worker as worker
import test_telegram_stage3_roles as previous
import test_telegram_stage6_preview as stage6


def _safe_database():
    try:
        url = make_url(previous.URL)
        return (url.drivername == 'postgresql+asyncpg' and url.host in ('127.0.0.1', 'localhost', '::1')
                and url.database in ('telegram_stage1_synthetic_20261123', 'telegram_f26b_synthetic_20261125'))
    except Exception:
        return False


@unittest.skipUnless(_safe_database(), 'requires explicitly named isolated local database')
class StageEightSwitch(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = previous.StageThree.asyncSetUp
    asyncTearDown = previous.StageThree.asyncTearDown
    setup_data = stage6.StageSix.setup_data

    async def test_switch_preserves_history_and_fences_same_chat_until_review(self):
        root, key, old_binding = await self.setup_data()
        async with self.sessions() as db:
            old_ns = str(await db.scalar(text('SELECT archive_namespace FROM telegram_bindings WHERE binding_id=CAST(:id AS uuid)'), {'id': old_binding}))
        new_ns = str(uuid4())
        archive_a = root / 'archive-a'; archive_a.mkdir()
        archive_b = root / 'archive-b'; archive_b.mkdir()
        registry = root / 'archive-registry.json'
        def configure(active):
            registry.write_text(json.dumps({'version': 1, 'archives': [
                {'archive_namespace': old_ns, 'root': str(archive_a), 'label': 'A', 'role': 'active' if active == 'A' else 'historical'},
                {'archive_namespace': new_ns, 'root': str(archive_b), 'label': 'B', 'role': 'active' if active == 'B' else 'historical'}]}))
            registry.chmod(0o600)
        def write_event(path, namespace, bot, update_id, chat_id):
            run = str(uuid4())
            identity = {'archive_namespace': namespace, 'bot_id': bot, 'run_id': run}
            collector.save_json(path / '_состояние' / 'collector-identity.json', {'archive_namespace': namespace, 'bot_id': bot})
            collector.save_json(path / '_состояние' / 'подтверждённые-запуски' / (run + '.json'),
                                {**identity, 'confirmed_at': '2026-11-23T12:00:00+00:00', 'evidence': 'collector_get_me'})
            writer = collector.Collector(path, ZoneInfo('UTC'), object())
            writer.identity = identity
            writer.accept({'update_id': update_id, 'message': {'message_id': update_id,
                'chat': {'id': chat_id, 'type': 'group', 'title': 'Same title'}, 'date': 1790000000, 'text': 'fake'}})
        configure('A')
        write_event(archive_a, old_ns, '42', 1, -55)
        with patch.dict(os.environ, {'TRADING_TELEGRAM_ARCHIVE_REGISTRY': str(registry)}):
            route = await routes.get_route(self.sessions, 1)
            route_body = {'recipient_ids': [2], 'expected_revision': route['revision']}
            async def save_route(db): return await routes.update_route(db, 1, route_body, 'operator')
            self.assertEqual((await roles.execute(self.sessions, key, str(uuid4()), 'PUT:routes:1', route_body, save_route))[0], 200)
            file_bytes = b'synthetic file for switched bot'
            file_key = str(uuid4())
            async def upload(db): return await files.save_bytes(db, root, file_key, 'synthetic.txt', 'text/plain', file_bytes)
            uploaded = await roles.execute(self.sessions, key, file_key, 'POST:file', {'name': 'synthetic.txt'}, upload, success_status=201)
            self.assertEqual(uploaded[0], 201)
            file_id = uploaded[1]['file']['file_id']
            async def enqueue(binding_ids, file_ids=()):
                saved = await preview.preview(self.sessions, root, {'binding_ids': binding_ids, 'text': 'hello', 'file_ids': list(file_ids),
                    'delivery_mode': 'separate', 'caption_file_id': None})
                for recipient in saved['recipients']:
                    parts = recipient['parts']
                    self.assertEqual(parts[0]['text'], 'hello')
                    if file_ids:
                        self.assertEqual([part['kind'] for part in parts], ['text', 'file'])
                        self.assertEqual(parts[1]['file']['file_id'], file_id)
                body, key_id = {'preview_id': saved['preview_id'], 'expected_revision': saved['revision']}, str(uuid4())
                async def create(db): return await operations.create(db, root, key_id, body)
                result = await roles.execute(self.sessions, key, key_id, 'POST:send', body, create, success_status=202)
                self.assertEqual(result[0], 202, result)
                return result[1]['operation_id']
            old_op = await enqueue([old_binding])
            class Fake:
                calls = []
                async def check(self, token, chat): return True
                async def send(self, token, chat, part, attachment):
                    self.calls.append((token, chat, part['kind'], attachment))
                    if token == 'fake:token': return {'trusted': True, 'body': {'ok': True, 'result': {'message_id': 0}}}
                    return {'trusted': True, 'body': {'ok': True, 'result': {'message_id': 100}}}
            fake = Fake()
            first = worker.Worker(self.engine, root, fake)
            self.assertTrue(await first.start())
            self.assertTrue(await first.run_once())
            await first.stop()
            old = (await operations.get(self.sessions, operation_id=old_op))['operation']
            old_part = old['recipients'][0]['parts'][0]
            self.assertEqual(old['status'], 'unknown')
            status = await telegram.status(self.sessions, False)
            change = {'action': 'connect', 'token': 'fake:new', 'expected_revision': status['bot_settings_revision']}
            async def get_me(_token): return {'bot_id': '99', 'username': None, 'display_name': 'B'}
            self.assertEqual((await telegram.command(self.sessions, key, str(uuid4()), 'bot', change, get_me_fn=get_me))[0], 200)
            configure('B')
            write_event(archive_b, new_ns, '99', 2, -55)
            write_event(archive_b, new_ns, '99', 3, -66)
            rows = archive.candidates(archive.registry(), '99', QueryParams('scope=all'))['items']
            self.assertTrue(any(r['provenance']['observer_bot_id'] == '42' for r in rows))
            new_candidates = {r['telegram_chat_id']: r for r in rows if r['provenance']['observer_bot_id'] == '99'}
            self.assertEqual(set(new_candidates), {'-55', '-66'})
            async def bind(chat, internal):
                candidate = new_candidates[chat]
                role = await roles.get_roles(self.sessions, internal)
                body = {'action': 'bind', 'binding_id': candidate['binding_id'], 'expected_revision': candidate['revision'],
                        'internal_chat_id': internal, 'expected_chat_revision': role['revision'], 'source': role['source'],
                        'source_action': 'preserve', 'recipient': True, 'reason': 'verified B event'}
                async def update(db):
                    fresh = await bindings.candidate_for_bind(db, candidate['binding_id'])
                    return await bindings.update_binding(db, body, 'operator', fresh)
                result = await roles.execute(self.sessions, key, str(uuid4()), 'POST:binding', body, update)
                self.assertEqual(result[0], 200, result)
                return candidate['binding_id']
            same, independent = await bind('-55', 2), await bind('-66', 3)
            self.assertEqual((await routes.get_route(self.sessions, 1))['recipient_ids'], [2])
            new_op = await enqueue([same, independent], [file_id])
            runner = worker.Worker(self.engine, root, fake)
            self.assertTrue(await runner.start())
            async with self.sessions.begin() as db:
                await db.execute(text("UPDATE telegram_delivery_rate SET next_at='-infinity'"))
                await db.execute(text("UPDATE telegram_delivery_chat_rate SET next_at='-infinity'"))
            self.assertTrue(await runner.run_once())
            self.assertEqual(fake.calls, [('fake:token', '-55', 'text', None), ('fake:new', '-66', 'text', None)])
            async with self.sessions.begin() as db:
                await db.execute(text("UPDATE telegram_delivery_rate SET next_at='-infinity'"))
                await db.execute(text("UPDATE telegram_delivery_chat_rate SET next_at='-infinity'"))
            self.assertTrue(await runner.run_once())
            self.assertEqual(fake.calls[-1], ('fake:new', '-66', 'file', file_bytes))
            async with self.sessions.begin() as db:
                await db.execute(text("UPDATE telegram_delivery_rate SET next_at='-infinity'"))
                await db.execute(text("UPDATE telegram_delivery_chat_rate SET next_at='-infinity'"))
            self.assertFalse(await runner.run_once())
            await worker.observe_late(self.sessions, old_part['attempts'][0]['attempt_id'], 'accepted', '123')
            self.assertFalse(await runner.run_once())
            self.assertEqual(len(fake.calls), 3)
            old = (await operations.get(self.sessions, operation_id=old_op))['operation']
            decision = {'action': 'confirm_sent', 'part_id': old_part['part_id'], 'binding_id': None,
                        'attempt_id': old_part['attempts'][0]['attempt_id'], 'resolution': None, 'observation_ids': [],
                        'reason': 'reviewed late accepted fact', 'expected_revision': old['revision']}
            async def resolve(db): return await operations.resolve(db, root, old_op, decision, 'operator')
            self.assertEqual((await roles.execute(self.sessions, key, str(uuid4()), 'POST:resolve', decision, resolve))[0], 200)
            async with self.sessions.begin() as db:
                await db.execute(text("UPDATE telegram_delivery_rate SET next_at='-infinity'"))
                await db.execute(text("UPDATE telegram_delivery_chat_rate SET next_at='-infinity'"))
            self.assertTrue(await runner.run_once())
            self.assertEqual(fake.calls[-1], ('fake:new', '-55', 'text', None))
            async with self.sessions.begin() as db:
                await db.execute(text("UPDATE telegram_delivery_rate SET next_at='-infinity'"))
                await db.execute(text("UPDATE telegram_delivery_chat_rate SET next_at='-infinity'"))
            self.assertTrue(await runner.run_once())
            self.assertEqual(fake.calls[-1], ('fake:new', '-55', 'file', file_bytes))
            delivered = (await operations.get(self.sessions, operation_id=new_op))['operation']
            self.assertEqual(delivered['status'], 'completed')
            self.assertTrue(all([part['status'] for part in recipient['parts']] == ['accepted', 'accepted']
                                for recipient in delivered['recipients']))
            async with self.sessions() as db:
                old_row = (await db.execute(text('SELECT lifecycle,bot_id FROM telegram_bindings WHERE binding_id=CAST(:id AS uuid)'), {'id': old_binding})).one()
                self.assertEqual((old_row.lifecycle, old_row.bot_id), ('historical', '42'))
            history = await operations.list_operations(self.sessions, QueryParams({'internal_chat_id': '2'}))
            self.assertEqual({item['bot_id'] for item in history['items']}, {'42', '99'})
            await runner.stop()
