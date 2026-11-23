import asyncio
import json
import tempfile
import unittest
import uuid
from pathlib import Path

from local_analysis.app import create_app
from local_analysis.claims import ClaimCoordinator
from test_http import call


class SourceOrderTest(unittest.TestCase):
    def test_choice_replay_stale_and_claims(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); events = root / 'archive' / '_события'; events.mkdir(parents=True)
            def event(uid, text, edit=100):
                message = {'message_id': 7, 'date': 50, 'edit_date': edit, 'chat': {'id': 1}, 'text': text}
                (events / f'{uid}.json').write_text(json.dumps({'update': {'update_id': uid, 'edited_message': message}}))
            event(1, 'first'); event(2, 'second')
            origin = 'http://127.0.0.1:8769'
            app = create_app(root/'archive', root/'state.db', namespace=uuid.uuid4(), password='x', origin=origin, ledger_path=root/'ledger.db')
            archive, store = app.state.archive, app.state.store
            async def run():
                _, headers, session = await call(app, 'POST', '/local/v1/login', {'password': 'x'}, [('origin', origin)])
                auth = [('cookie', headers[b'set-cookie'].decode().split(';')[0]), ('origin', origin), ('x-csrf-token', session['csrf_token'])]
                original = archive.index(); first = original[archive.ident('version', 1)]
                chat, mid, vid = first['chat_id'], first['message_id'], first['id']
                path = f'/local/v1/chats/{chat}/messages/{mid}/source-order'
                body = {'expected_fingerprint': first['order_fingerprint'], 'source_version_id': vid, 'reason': 'Сверено с источником'}
                args = auth + [('idempotency-key', 'choice')]
                response = await call(app, 'POST', path, body, args)
                self.assertEqual(response[0], 200)
                self.assertEqual((await call(app, 'POST', path, body, args))[2], response[2])
                selected = archive.index()[vid]; self.assertTrue(selected['current'])
                with store.transaction() as db:
                    self.assertEqual(store.validate_selection(db, chat, [vid], [])[0]['id'], vid)
                    task = {'id': 'task', 'chat_id': chat, 'revision': 'rev', 'state': 'draft', 'message_versions': [vid], 'file_versions': []}
                    db.execute('INSERT INTO tasks VALUES (?,?,?,?,?)', ('task', chat, 'rev', 'draft', store.encode(task)))
                    db.execute('INSERT INTO membership VALUES (?,?,?,?)', ('task', mid, vid, selected['sha256']))
                capture = ClaimCoordinator(store, root/'ledger.db').capture('task', 'rev')
                self.assertEqual(len(capture['components']), 1)
                event(3, 'third')
                self.assertFalse(archive.index()[vid]['current'])
                stale = await call(app, 'POST', path, body, auth+[('idempotency-key', 'stale')])
                self.assertEqual(stale[0], 409)
                with store.connect() as db:
                    self.assertEqual(db.execute('SELECT count(*) FROM source_order_events').fetchone()[0], 1)
                    self.assertEqual(db.execute('SELECT count(*) FROM membership').fetchone()[0], 1)
            asyncio.run(run())
