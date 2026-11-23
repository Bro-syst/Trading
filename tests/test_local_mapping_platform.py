"""A chat of another platform is refused before any write, and the next choice is not blocked."""
import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from uuid import uuid4

from local_analysis.app import create_app
from tests.local_analysis.test_http import call

ORIGIN = 'http://127.0.0.1:8769'
INSTANCE = str(uuid4())


class StubTarget:
    """Synthetic server: two portal chats, one of them registered as WhatsApp."""
    class agent:
        instance_ref = INSTANCE

    def __init__(self):
        self.written = []
        self.chats_by_id = {1: ('Ромашка', 'telegram'), 2: ('Ромашка WA', 'whatsapp'), 3: ('Без платформы', 'unknown')}

    def chat(self, chat_id):
        name, platform = self.chats_by_id[chat_id]
        return {'id': chat_id, 'name': name, 'platform': platform, 'revision': 'v1', 'instance_ref': INSTANCE}

    def set_mapping(self, namespace, telegram_chat_id, chat_id, expected_revision, reason, key):
        self.written.append(chat_id)
        return '1'


class MappingPlatformTest(unittest.TestCase):
    def test_unsupported_platform_is_refused_without_writing(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            events = root / 'archive' / '_события'
            events.mkdir(parents=True)
            update = {'update_id': 1, 'message': {'message_id': 1, 'date': 1700000000, 'chat': {'id': -100, 'title': 'Чат'}, 'text': 'x'}}
            (events / '1.json').write_text(json.dumps({'update': update, 'received_at': '2026-11-22T10:00:00Z'}))
            target = StubTarget()
            app = create_app(root / 'archive', root / 'state.sqlite', namespace=str(uuid4()), password='synthetic',
                             origin=ORIGIN, target_client=target, ledger_path=root / 'ledger.db')

            async def scenario():
                _, headers, _ = await call(app, 'POST', '/local/v1/login', {'password': 'synthetic'}, [('origin', ORIGIN)])
                cookie = ('cookie', headers[b'set-cookie'].decode().split(';')[0])
                _, _, session = await call(app, 'GET', '/local/v1/session', headers=[cookie])
                auth = [('origin', ORIGIN), ('x-csrf-token', session['csrf_token']), cookie]
                _, _, chats = await call(app, 'GET', '/local/v1/chats', headers=auth)
                archive_chat = chats['items'][0]['id']

                async def attach(target_id, key, reason='проверка'):
                    body = {'archive_chat_id': archive_chat, 'target_chat_id': target_id, 'expected_revision': None, 'reason': reason}
                    return await call(app, 'POST', '/local/v1/mappings', body, auth + [('idempotency-key', key)])

                for target_id, key in ((2, 'wa'), (3, 'unknown')):
                    status, _, body = await attach(target_id, key)
                    self.assertEqual((status, body['code']), (422, 'target_platform_unsupported'))
                self.assertEqual(target.written, [])
                with app.state.store.connect() as db:
                    states = [r[0] for r in db.execute('SELECT state FROM mapping_operations ORDER BY rowid')]
                self.assertEqual(states, ['rejected', 'rejected'])
                # The same key replays the refusal; a different choice goes through.
                status, _, body = await attach(2, 'wa')
                self.assertEqual((status, body['code']), (422, 'target_platform_unsupported'))
                status, _, body = await attach(1, 'telegram')
                self.assertEqual((status, body['mapping']['target_chat_id']), (200, 1))
                self.assertEqual(target.written, [1])
            asyncio.run(scenario())


if __name__ == '__main__':
    unittest.main()
