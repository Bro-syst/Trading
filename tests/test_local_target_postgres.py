"""Synthetic mapping exercises the local and existing server agent routes."""
import asyncio
import json
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from fastapi import FastAPI
from sqlalchemy import text

from local_analysis.app import create_app
from local_analysis.submission import AgentTarget, DefiniteRejection
from local_analysis.target_config import TargetClient
from tests.local_analysis.test_http import call as local_call
from tests.test_local_publication_postgres import call as server_call
from tests.test_pg_sources_v1 import SourcePostgresTests
import platform_pg_agent_operations as operations
import platform_pg_api


class TargetMappingPostgresTest(SourcePostgresTests):
    async def test_mapping_round_trip(self):
        chat = await operations.execute(self.sessions, 'chat', {'name': 'Synthetic mapping', 'platform': 'telegram'},
                                        'testtargetchat01', source_root=self.root)
        async with self.sessions() as session:
            instance = str(await session.scalar(text('SELECT instance_ref FROM platform_instance')))
        namespace = str(uuid4())
        archive = self.root / 'archive'
        events = archive / '_события'
        events.mkdir(parents=True)
        event = {'update_id': 1, 'message': {'message_id': 2, 'date': 1700000000,
                 'chat': {'id': -100001}, 'text': 'synthetic'}}
        (events / '1.json').write_text(json.dumps({'update': event, 'received_at': '2026-11-22T10:00:00Z'}))
        other_event = {'update_id': 2, 'message': {'message_id': 3, 'date': 1700000001,
                       'chat': {'id': -100002}, 'text': 'synthetic other'}}
        (events / '2.json').write_text(json.dumps({'update': other_event, 'received_at': '2026-11-22T10:00:00Z'}))
        remote = FastAPI()
        loop = asyncio.get_running_loop()
        dropped = []
        def transport(mode, body, key):
            result = asyncio.run_coroutine_threadsafe(server_call(remote, mode, body, key), loop).result(timeout=20)
            if json.loads(body)['command'] == 'source-mapping-set' and not dropped:
                dropped.append(key)
                raise TimeoutError()
            return result
        target = TargetClient(AgentTarget('https://synthetic.invalid', instance, 'x' * 48, transport=transport))
        env = {'TRADING_S1_EXPERIMENTAL': '1', 'AGENT_API_KEY': 'x' * 48, 'AGENT_API_PROXY_HOST': 'agent-test.invalid'}
        with patch.dict('os.environ', env):
            platform_pg_api.register_agent_routes(remote, self.sessions, source_root=self.root)
            app = create_app(archive, self.root / 'local/state.db', namespace=namespace, password='synthetic',
                             origin='http://127.0.0.1:8769', ledger_path=self.root / 'ledger.db', target_client=target)
            async def request(method, path, body=None, headers=()):
                return await asyncio.to_thread(lambda: asyncio.run(local_call(app, method, path, body, headers)))
            _, headers, session = await request('POST', '/local/v1/login', {'password': 'synthetic'},
                                                [('origin', 'http://127.0.0.1:8769')])
            auth = [('origin', 'http://127.0.0.1:8769'), ('x-csrf-token', session['csrf_token']),
                    ('cookie', headers[b'set-cookie'].decode().split(';')[0])]
            _, _, chats = await request('GET', '/local/v1/chats', headers=auth)
            cid = next(chat['id'] for chat in chats['items'] if chat['telegram_chat_id'] == '-100001')
            other_cid = next(chat['id'] for chat in chats['items'] if chat['telegram_chat_id'] == '-100002')
            status, _, result = await request('GET', '/local/v1/target-chats', headers=auth)
            self.assertEqual(status, 200)
            self.assertEqual(result['items'][0]['name'], 'Synthetic mapping')
            body = {'archive_chat_id': cid, 'target_chat_id': chat['chat_id'], 'expected_revision': None, 'reason': 'test'}
            status, _, first = await request('POST', '/local/v1/mappings', body, auth + [('idempotency-key', 'map-id')])
            self.assertEqual(status, 503, first)
            with patch.object(target, 'chat', side_effect=DefiniteRejection('not_found')):
                status, _, unavailable = await request('POST', '/local/v1/mappings', body, auth + [('idempotency-key', 'map-id')])
            self.assertEqual((status, unavailable['code']), (503, 'server_unavailable'))
            with patch.object(target, 'set_mapping', side_effect=DefiniteRejection('stale_revision')):
                status, _, stale_after_timeout = await request('POST', '/local/v1/mappings', body, auth + [('idempotency-key', 'map-id')])
            self.assertEqual((status, stale_after_timeout['code']), (503, 'server_unavailable'))
            with app.state.store.connect() as db:
                self.assertEqual(db.execute('SELECT state FROM mapping_operations WHERE key=?', ('map-id',)).fetchone()['state'], 'sending')
            another_attempt = {**body, 'reason': 'different attempt'}
            status, _, still_blocked = await request('POST', '/local/v1/mappings', another_attempt, auth + [('idempotency-key', 'another-key')])
            self.assertEqual((status, still_blocked['code']), (409, 'blocked'))
            changed = {**body, 'archive_chat_id': other_cid}
            status, _, collision = await request('POST', '/local/v1/mappings', changed, auth + [('idempotency-key', 'map-id')])
            self.assertEqual((status, collision['code']), (409, 'idempotency_conflict'))
            with app.state.store.transaction() as db:
                db.execute("INSERT INTO metadata(key,value) VALUES ('restore_barrier','required')")
            status, _, blocked = await request('POST', '/local/v1/mappings', body, auth + [('idempotency-key', 'map-id')])
            self.assertEqual((status, blocked['code']), (409, 'snapshot_changed'))
            with app.state.store.transaction() as db:
                db.execute("DELETE FROM metadata WHERE key='restore_barrier'")
            async with self.sessions() as session:
                self.assertEqual(await session.scalar(text("SELECT count(*) FROM operations WHERE key LIKE 'agent:%'")), 2)
            status, _, first = await request('POST', '/local/v1/mappings', body, auth + [('idempotency-key', 'map-id')])
            self.assertEqual(status, 200, first)
            self.assertEqual(first['mapping']['revision'], '1')
            status, _, again = await request('POST', '/local/v1/mappings', body, auth + [('idempotency-key', 'map-id')])
            self.assertEqual((status, again), (200, first))
            invalid = {**body, 'archive_chat_id': other_cid, 'target_chat_id': chat['chat_id'] + 10000}
            status, _, notfound = await request('POST', '/local/v1/mappings', invalid, auth + [('idempotency-key', 'missing-target')])
            self.assertEqual((status, notfound['code']), (404, 'not_found'))
            valid_other = {**body, 'archive_chat_id': other_cid}
            status, _, success = await request('POST', '/local/v1/mappings', valid_other, auth + [('idempotency-key', 'other-valid')])
            self.assertEqual(status, 200, success)
            stale = {**body, 'expected_revision': 'bad'}
            status, _, _ = await request('POST', '/local/v1/mappings', stale, auth + [('idempotency-key', 'map-stale')])
            self.assertEqual(status, 409)
        async with self.sessions() as session:
            rows = (await session.execute(text('SELECT chat_id,revision FROM s1_source_mapping'))).mappings().all()
            self.assertEqual([(row['chat_id'], row['revision']) for row in rows], [(chat['chat_id'], 1)] * 2)
