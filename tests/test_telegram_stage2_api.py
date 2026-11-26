"""Client-only HTTP diagnostics, using a temporary archive and no external calls."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4
from zoneinfo import ZoneInfo

from fastapi import FastAPI, HTTPException, Request
from httpx import ASGITransport, AsyncClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'telegram-collector'))
import collector
import fastapi_pg_telegram as api
import platform_pg_telegram as service
import platform_pg_telegram_bindings as bindings


class DiagnosticsHTTP(unittest.IsolatedAsyncioTestCase):
    async def test_client_routes_show_candidates_and_safe_failures(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            store = root / 'archive'
            store.mkdir()
            ns = str(uuid4())
            registry = root / 'registry.json'
            registry.write_text(json.dumps({'version': 1, 'archives': [{'archive_namespace': ns, 'root': str(store), 'label': 'test', 'role': 'active'}]}))
            registry.chmod(0o600)
            writer = collector.Collector(store, ZoneInfo('UTC'), object())
            writer.accept({'update_id': 1, 'message': {'message_id': 1, 'chat': {'id': -9007199254740993, 'title': 'Example', 'type': 'group'}}})
            async def access(request: Request):
                if request.headers.get('x-employee') != 'yes':
                    raise HTTPException(401)
                request.state.trading_actor = {'id': 'test'}
            db = SimpleNamespace(execute=AsyncMock(return_value=SimpleNamespace(scalar_one=lambda: None)))
            @asynccontextmanager
            async def sessions():
                yield db
            app = FastAPI()
            app.include_router(api.pg_telegram(sessions, access))
            base = {'bot': None, 'bot_settings_revision': 'rev', 'collector': service.collector(),
                    'quarantine': {'receiving': {'state': 'unknown', 'restrictions': [], 'checked_at': None},
                                   'delivery': {'state': 'unknown', 'restrictions': [], 'checked_at': None}},
                    'local_token_reveal_allowed': False,
                    'upload_limits': {'max_files': 10, 'max_file_bytes': 10485760, 'max_total_bytes': 20971520}}
            with patch.dict(os.environ, {'TRADING_TELEGRAM_ARCHIVE_REGISTRY': str(registry)}), \
                 patch.object(service, 'status', new_callable=AsyncMock, return_value=base), \
                 patch.object(bindings.chats, 'pin_schema', new_callable=AsyncMock), \
                 patch.object(bindings, '_snapshots', new_callable=AsyncMock, return_value=([], {})):
                async with AsyncClient(transport=ASGITransport(app=app), base_url='http://local') as client:
                    self.assertEqual((await client.get(api.PREFIX + '/chats')).status_code, 401)
                    headers = {'x-employee': 'yes'}
                    status = await client.get(api.PREFIX + '/status', headers=headers)
                    self.assertEqual(status.status_code, 200)
                    self.assertEqual(status.json()['collector']['archive_access'], 'available')
                    self.assertEqual(status.json()['collector']['identity'], 'unknown')
                    self.assertEqual(status.json()['quarantine']['delivery']['state'], 'unknown')
                    listed = await client.get(api.PREFIX + '/archives', headers=headers)
                    self.assertEqual(listed.json()['items'][0]['archive_namespace'], ns)
                    self.assertNotIn(str(store), listed.text)
                    chats = await client.get(api.PREFIX + '/chats', headers=headers)
                    self.assertEqual(chats.json()['items'][0]['telegram_chat_id'], '-9007199254740993')
                    self.assertEqual(chats.json()['items'][0]['provenance']['identity'], 'unknown')
                    self.assertNotIn(str(store), chats.text)
                    self.assertEqual((await client.get(api.PREFIX + '/chats?cursor=bad', headers=headers)).json()['code'], 'invalid_cursor')
                    self.assertEqual((await client.get(api.PREFIX + '/chats?limit=0', headers=headers)).json()['code'], 'invalid_request')
                    (store / '_события' / '1.json').write_text('{broken')
                    response = await client.get(api.PREFIX + '/chats', headers=headers)
                    self.assertEqual((response.status_code, response.json()['code']), (503, 'archive_unavailable'))
                    self.assertNotIn(str(store), response.text)
                    status = await client.get(api.PREFIX + '/status', headers=headers)
                    self.assertIn('archive_read_incomplete', status.json()['collector']['limitations'])
                    registry.write_text('{bad')
                    status = await client.get(api.PREFIX + '/status', headers=headers)
                    self.assertEqual(status.status_code, 200)
                    self.assertEqual(status.json()['collector']['archive_access'], 'unavailable')
                    self.assertEqual(status.json()['collector']['limitations'], ['archive_registry_unavailable'])
                    for path in ('/archives', '/chats'):
                        failed = await client.get(api.PREFIX + path, headers=headers)
                        self.assertEqual((failed.status_code, failed.json()['code']), (503, 'archive_unavailable'))
                        self.assertNotIn(str(root), failed.text)
                with patch.object(service, 'status', new_callable=AsyncMock, side_effect=RuntimeError('private path')), \
                     patch.object(bindings, '_snapshots', new_callable=AsyncMock, side_effect=RuntimeError('private path')):
                    async with AsyncClient(transport=ASGITransport(app=app), base_url='http://local') as client:
                        for path in ('/status', '/chats'):
                            failed = await client.get(api.PREFIX + path, headers={'x-employee': 'yes'})
                            self.assertEqual((failed.status_code, failed.json()['code']), (503, 'storage_unavailable'))
                            self.assertNotIn('private path', failed.text)
