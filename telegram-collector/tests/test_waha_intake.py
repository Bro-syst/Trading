"""Synthetic tests only; no running WAHA or production archive."""
import hashlib
import hmac
import http.client
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from waha_canonical import canonical, Rejected, MAX_BODY
from waha_webhook import Intake
from waha_server import Handler, ThreadingHTTPServer
import waha_projection
from waha_projection import rebuild

SECRET = b'synthetic-secret'
GROUP = '123@g.us'


def body(**payload):
    return json.dumps({'event': 'message.any', 'session': 'test', 'payload': payload}, ensure_ascii=False).encode()


def signature(raw):
    return hmac.new(SECRET, raw, hashlib.sha512).hexdigest()


class IntakeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.intake = Intake(self.tmp.name, 'test', [GROUP], SECRET)

    def tearDown(self):
        self.intake.close(); self.tmp.cleanup()

    def deliver(self, raw):
        return self.intake.receive(raw, signature(raw), 'sha512')

    def events(self):
        return sorted((Path(self.tmp.name) / '_события').glob('*.json'))

    def test_durable_raw_and_duplicate_deliveries(self):
        raw = body(id='opaque', **{'from': GROUP, 'fromMe': False, 'body': 'Тест'})
        self.assertEqual(self.deliver(raw), 204)
        self.assertEqual(self.deliver(raw), 204)
        items = self.events()
        self.assertEqual(len(items), 2)
        metadata = [json.loads(p.read_text()) for p in items]
        self.assertEqual(metadata[0]['event_key'], metadata[1]['event_key'])
        for item in metadata:
            actual = (items[0].parent / item['raw_file']).read_bytes()
            self.assertEqual(actual, raw)
            self.assertEqual(hashlib.sha256(actual).hexdigest(), item['raw_bytes_sha256'])

    def test_filter_auth_and_ambiguous_group(self):
        items = [body(id='1', **{'from': 'private@c.us', 'to': GROUP, 'fromMe': False}),
                 body(id='2', **{'from': GROUP, 'to': 'other@g.us', 'fromMe': True}),
                 body(id='3', **{'from': 'other@g.us', 'fromMe': False})]
        for raw in items:
            self.assertEqual(self.deliver(raw), 204)
        valid = body(id='4', **{'from': GROUP, 'fromMe': False})
        self.assertEqual(self.intake.receive(valid, 'x', 'sha512'), 401)
        self.assertEqual(self.intake.receive(valid, 'é', 'sha512'), 401)
        self.assertEqual(self.events(), [])
        outgoing = body(id='5', **{'from': GROUP, 'fromMe': True})
        self.assertEqual(self.deliver(outgoing), 204)
        self.assertEqual(len(self.events()), 1)

    def test_unlinked_action_and_service_state_are_safe(self):
        edit = json.dumps({'event':'message.edited','session':'test','payload':{'id':'unverified_id','editedMessageId':'A1','body':'private'}}).encode()
        self.assertEqual(self.deliver(edit), 204)
        status = json.dumps({'event':'session.status','session':'test','payload':{'status':'WORKING','secret':'private'}}).encode()
        self.assertEqual(self.deliver(status), 204)
        self.assertEqual(self.events(), [])
        state = [p for p in (Path(self.tmp.name) / '_состояние').glob('*.json') if p.name != 'приём.json']
        self.assertEqual(len(state), 1)
        self.assertNotIn('private', state[0].read_text())

    def test_storage_error_and_writer_lock(self):
        with self.assertRaises(RuntimeError):
            Intake(self.tmp.name, 'test', [GROUP], SECRET)
        raw = body(id='1', **{'from': GROUP, 'fromMe': False})
        with patch('waha_webhook._publish', side_effect=OSError('disk')):
            self.assertEqual(self.deliver(raw), 503)
        self.assertEqual(self.events(), [])

    def test_http_path_and_size(self):
        try:
            server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        except PermissionError:
            self.skipTest('sandbox disallows binding a local TCP socket')
        server.intake = self.intake
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        try:
            conn = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=2)
            conn.request('POST', '/waha/webhook', headers={'Content-Length': str(MAX_BODY + 1)})
            self.assertEqual(conn.getresponse().status, 413)
            conn.close()
            raw = body(id='1', **{'from': GROUP, 'fromMe': False})
            conn = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=2)
            conn.request('POST', '/waha/webhook', raw, {'X-Webhook-Hmac':signature(raw), 'X-Webhook-Hmac-Algorithm':'sha512'})
            self.assertEqual(conn.getresponse().status, 204); conn.close()
            self.assertEqual(len(self.events()), 1)
        finally:
            server.shutdown(); server.server_close(); thread.join()

    def test_projection_dedup_and_corruption(self):
        raw = body(id='opaque', timestamp=1795593600, **{'from': GROUP, 'fromMe': False, 'body': 'Счёт', 'hasMedia': True})
        self.deliver(raw); self.deliver(raw)
        result = rebuild(self.tmp.name)
        self.assertEqual(result, {'messages': 1, 'issues': 0})
        projections = list(Path(self.tmp.name).glob('*/чат-*/сообщение-*/сообщение.json'))
        self.assertEqual(len(projections), 1)
        projection = json.loads(projections[0].read_text())
        self.assertEqual(len(projection['versions']), 1)
        md = projections[0].with_name('сообщение.md').read_text()
        self.assertIn('pending', md)
        self.assertIn('Счёт', md)
        self.assertIn('Время сообщения (исходный timestamp): 1795593600', md)
        self.assertIn('Время сообщения UTC: 2026-11-25T08:00:00+00:00', md)
        self.assertIn('Время сообщения (Europe/Podgorica): 2026-11-25T09:00:00+01:00', md)
        meta = json.loads(self.events()[0].read_text())
        (self.events()[0].parent / meta['raw_file']).write_bytes(b'corrupt')
        self.assertEqual(rebuild(self.tmp.name)['issues'], 1)

    def test_readable_versions_actions_and_missing_reply(self):
        common = {'from': GROUP, 'fromMe': False, 'participant': 'author@lid'}
        self.deliver(body(id='one', timestamp=1795593600, body='first', chatName='Группа', authorName='Автор', replyTo={'id': 'missing'}, **common))
        self.deliver(body(id='one', timestamp=1795593600, body='second', **common))
        edit = json.dumps({'event': 'message.edited', 'session': 'test', 'payload': {
            'from': GROUP, 'id': 'action', 'editedMessageId': 'one', 'body': 'edited'}}).encode()
        self.deliver(edit)
        self.assertEqual(rebuild(self.tmp.name), {'messages': 1, 'issues': 1})
        view = next(Path(self.tmp.name).glob('*/чат-*/сообщение-*/сообщение.md')).read_text()
        self.assertIn('first', view)
        self.assertIn('second', view)
        self.assertIn('author@lid', view)
        self.assertIn('Группа', view)
        self.assertIn('Автор', view)
        self.assertIn('не найдено', view)
        actions = (Path(self.tmp.name) / '_представления' / 'действия.md').read_text()
        self.assertIn('edited', actions)
        self.assertIn('не установлены', actions)

    def test_action_only_archive_is_readable(self):
        edit = json.dumps({'event': 'message.edited', 'session': 'test', 'payload': {
            'from': GROUP, 'id': 'action', 'body': 'edited'}}).encode()
        self.deliver(edit)
        self.assertEqual(rebuild(self.tmp.name), {'messages': 0, 'issues': 1})
        self.assertIn('edited', (Path(self.tmp.name) / '_представления' / 'действия.md').read_text())

    def test_attachments_are_versioned_and_survive_source_corruption(self):
        for text, contents in [('one', b'file-one'), ('two', b'file-two')]:
            self.deliver(body(id='same', timestamp=1795593600, body=text, hasMedia=True,
                              **{'from': GROUP, 'fromMe': False}))
            event = next(p for p in self.events() if json.loads(p.read_bytes())['event_key'] not in
                         {d.name for d in (Path(self.tmp.name) / '_состояние' / 'файлы').glob('*')})
            key = json.loads(event.read_bytes())['event_key']
            directory = Path(self.tmp.name) / '_состояние' / 'файлы' / key
            directory.mkdir(parents=True)
            (directory / 'content').write_bytes(contents)
            (directory / 'status.json').write_text(json.dumps({'state': 'saved', 'size': len(contents),
                                                                 'sha256': hashlib.sha256(contents).hexdigest()}))
        rebuild(self.tmp.name)
        view = next(Path(self.tmp.name).glob('*/чат-*/сообщение-*/сообщение.md'))
        files = list(view.parent.glob('вложения/*.bin'))
        self.assertEqual({p.read_bytes() for p in files}, {b'file-one', b'file-two'})
        for file in files:
            self.assertIn(f'(вложения/{file.name})', view.read_text())
        state_content = next(Path(self.tmp.name).glob('_состояние/файлы/*/content'))
        state_content.write_bytes(b'corrupt')
        rebuild(self.tmp.name)
        self.assertIn('corrupt', view.read_text())
        self.assertEqual({p.read_bytes() for p in files}, {b'file-one', b'file-two'})

    def test_attachment_publication_recovers_and_refuses_unowned_file(self):
        self.deliver(body(id='same', timestamp=1795593600, hasMedia=True,
                          **{'from': GROUP, 'fromMe': False}))
        key = json.loads(self.events()[0].read_bytes())['event_key']
        directory = Path(self.tmp.name) / '_состояние' / 'файлы' / key
        directory.mkdir(parents=True)
        (directory / 'content').write_bytes(b'file')
        (directory / 'status.json').write_text(json.dumps({'state': 'saved', 'size': 4,
                                                           'sha256': hashlib.sha256(b'file').hexdigest()}))
        original_link = waha_projection.os.link
        def interrupted(source, target):
            original_link(source, target)
            if str(target).endswith('.bin'): raise SystemExit()
        with patch('waha_projection.os.link', side_effect=interrupted):
            with self.assertRaises(SystemExit): rebuild(self.tmp.name)
        rebuild(self.tmp.name)
        file = next(Path(self.tmp.name).glob('*/чат-*/сообщение-*/вложения/*.bin'))
        self.assertEqual(file.read_bytes(), b'file')
        file.unlink(); file.write_bytes(b'foreign')
        with self.assertRaises(ValueError): rebuild(self.tmp.name)
        self.assertEqual(file.read_bytes(), b'foreign')
        self.assertEqual((directory / 'content').read_bytes(), b'file')

    def test_projection_allocation_cleanup_limits_growth_and_preserves_untracked(self):
        stage = Path(self.tmp.name) / '_представления' / '.staging'
        for i in range(5):
            raw = body(id=f'id{i}', timestamp=1795593600, **{'from': GROUP, 'fromMe': False})
            self.deliver(raw); rebuild(self.tmp.name)
            manifest = json.loads((stage.parent / 'проекции.json').read_bytes())
            self.assertEqual(len(list(stage.glob('*.blob'))), len(manifest['owned']))
        unknown = stage / ('f' * 32 + '.blob'); unknown.write_bytes(b'unowned')
        rebuild(self.tmp.name)
        self.assertEqual(unknown.read_bytes(), b'unowned')
        self.assertEqual(len(list(stage.glob('*.blob'))), 13)

    def test_cleanup_recovers_after_commit_interruption(self):
        first = body(id='first', timestamp=1795593600, **{'from': GROUP, 'fromMe': False})
        self.deliver(first); rebuild(self.tmp.name)
        second = body(id='second', timestamp=1795593600, **{'from': GROUP, 'fromMe': False})
        self.deliver(second)
        with patch('waha_projection._collect_allocations', side_effect=SystemExit):
            with self.assertRaises(SystemExit): rebuild(self.tmp.name)
        stage = Path(self.tmp.name) / '_представления' / '.staging'
        manifest = json.loads((stage.parent / 'проекции.json').read_bytes())
        self.assertEqual(manifest['state'], 'current')
        self.assertGreater(len(list(stage.glob('*.blob'))), len(manifest['owned']))
        rebuild(self.tmp.name)
        self.assertEqual(len(list(stage.glob('*.blob'))), len(manifest['owned']))

    def test_unknown_partial_allocation_is_never_removed(self):
        self.deliver(body(id='first', timestamp=1795593600, **{'from': GROUP, 'fromMe': False}))
        with patch('waha_projection._save_allocations', side_effect=SystemExit):
            with self.assertRaises(SystemExit): rebuild(self.tmp.name)
        stage = Path(self.tmp.name) / '_представления' / '.staging'
        orphan = next(stage.glob('*.blob'))
        contents = orphan.read_bytes()
        rebuild(self.tmp.name)
        self.assertEqual(orphan.read_bytes(), contents)

    def test_owned_file_replaced_with_identical_bytes_is_not_deleted(self):
        raw = body(id='opaque', timestamp=1795593600, **{'from': GROUP, 'fromMe': False})
        self.deliver(raw)
        rebuild(self.tmp.name)
        view = next(Path(self.tmp.name).glob('*/чат-*/сообщение-*/сообщение.md'))
        same = view.read_bytes()
        view.unlink(); view.write_bytes(same)
        meta = json.loads(self.events()[0].read_text())
        (self.events()[0].parent / meta['raw_file']).write_bytes(b'broken')
        with self.assertRaises(ValueError): rebuild(self.tmp.name)
        self.assertEqual(view.read_bytes(), same)

    def test_identical_unowned_file_never_becomes_owned(self):
        root = Path(self.tmp.name).resolve()
        relative = '2026-01-01/чат-' + 'a'*64 + '/сообщение-' + 'b'*64 + '/сообщение.md'
        foreign = root / relative
        foreign.parent.mkdir(parents=True)
        foreign.write_bytes(b'identical')
        with self.assertRaises(ValueError):
            waha_projection._publish_views(root, {relative: b'identical'})
        self.assertEqual(foreign.read_bytes(), b'identical')
        self.assertFalse((root/'_представления'/'проекции.json').exists())

    def test_identical_file_created_during_interrupted_publish_is_not_owned(self):
        root = Path(self.tmp.name).resolve()
        relative = '2026-01-01/чат-' + 'a'*64 + '/сообщение-' + 'b'*64 + '/сообщение.md'
        with patch('waha_projection.os.link', side_effect=SystemExit):
            with self.assertRaises(SystemExit):
                waha_projection._publish_views(root, {relative: b'identical'})
        foreign = root / relative
        foreign.parent.mkdir(parents=True, exist_ok=True)
        foreign.write_bytes(b'identical')
        with self.assertRaises(ValueError):
            waha_projection._publish_views(root, {})
        self.assertEqual(foreign.read_bytes(), b'identical')

    def test_rebuild_lock_prevents_concurrent_scans(self):
        entered = threading.Event(); resume = threading.Event()
        original = waha_projection._rebuild
        def paused(root, timezone):
            entered.set(); resume.wait(3)
            return original(root, timezone)
        errors = []
        def run():
            try: rebuild(self.tmp.name)
            except Exception as exc: errors.append(exc)
        with patch('waha_projection._rebuild', side_effect=paused):
            thread = threading.Thread(target=run); thread.start()
            self.assertTrue(entered.wait(3))
            try:
                with self.assertRaises(RuntimeError): rebuild(self.tmp.name)
            finally:
                resume.set(); thread.join(3)
        self.assertFalse(thread.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual(rebuild(self.tmp.name)['messages'], 0)

    def test_rebuild_removes_only_owned_stale_projection(self):
        raw = body(id='opaque', timestamp=1795593600, **{'from': GROUP, 'fromMe': False})
        self.deliver(raw)
        rebuild(self.tmp.name)
        views = list(Path(self.tmp.name).glob('*/чат-*/сообщение-*/сообщение.md'))
        self.assertEqual(len(views), 1)
        unowned = views[0].with_name('notes.txt'); unowned.write_text('keep')
        meta = json.loads(self.events()[0].read_text())
        (self.events()[0].parent / meta['raw_file']).write_bytes(b'broken')
        self.assertEqual(rebuild(self.tmp.name)['issues'], 1)
        self.assertFalse(views[0].exists())
        self.assertEqual(unowned.read_text(), 'keep')
        self.assertEqual(json.loads((Path(self.tmp.name)/'_представления'/'проекции.json').read_bytes())['state'], 'current')

    def test_rebuild_recovers_interruption_and_refuses_modified_file(self):
        raw = body(id='opaque', timestamp=1795593600, **{'from': GROUP, 'fromMe': False})
        self.deliver(raw)
        original_link = waha_projection.os.link
        def interrupted(source, target):
            original_link(source, target)
            raise SystemExit()
        with patch('waha_projection.os.link', side_effect=interrupted):
            with self.assertRaises(SystemExit): rebuild(self.tmp.name)
        control = Path(self.tmp.name)/'_представления'/'проекции.json'
        self.assertEqual(json.loads(control.read_bytes())['state'], 'building')
        with patch('waha_projection.os.link', side_effect=interrupted):
            with self.assertRaises(SystemExit): rebuild(self.tmp.name)
        self.assertEqual(rebuild(self.tmp.name)['messages'], 1)
        self.assertEqual(json.loads(control.read_bytes())['state'], 'current')
        view = next(Path(self.tmp.name).glob('*/чат-*/сообщение-*/сообщение.md'))
        view.write_text('manual changes')
        with self.assertRaises(ValueError): rebuild(self.tmp.name)
        self.assertEqual(view.read_text(), 'manual changes')

    def test_restart_after_failed_marker_creation(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch('waha_webhook._publish', side_effect=OSError('simulated failure')):
                with self.assertRaises(OSError):
                    Intake(tmp, 'test', [GROUP], SECRET)
            self.assertTrue((Path(tmp) / '.writer.lock').exists())
            # A process may also have died while writing a bootstrap temporary.
            orphan = Path(tmp) / '.binding-crash'
            orphan.write_bytes(b'partial')
            resumed = Intake(tmp, 'test', [GROUP], SECRET)
            resumed.close()
            self.assertTrue((Path(tmp) / '_waha_archive.json').is_file())
            self.assertEqual(orphan.read_bytes(), b'partial')

    def test_malformed_types_and_durable_filter_count(self):
        for event in ([], {}):
            raw = json.dumps({'event': event, 'session': 'test', 'payload': {}}).encode()
            self.assertEqual(self.deliver(raw), 204)
        raw = json.dumps({'event':'session.status','session':'test','payload':{'status':[]}}).encode()
        self.assertEqual(self.deliver(raw), 204)
        rejected = body(id='1', **{'from':GROUP, 'to':'private@c.us', 'fromMe':False})
        self.assertEqual(self.deliver(rejected), 204)
        count_path = Path(self.tmp.name) / '_состояние' / 'приём.json'
        self.assertEqual(json.loads(count_path.read_bytes())['counts']['filtered'], 1)
        self.intake.close()
        self.intake = Intake(self.tmp.name, 'test', [GROUP], SECRET)
        self.assertEqual(self.intake.counters['filtered'], 1)
        self.assertEqual(self.events(), [])

    def test_archive_binding_and_no_overwrite_of_foreign_archive(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'telegram'; root.mkdir()
            (root / '.collector-managed.json').write_text('{}')
            views = root / '_представления'; views.mkdir()
            sentinel = views / 'проблемы.json'; sentinel.write_text('original')
            with self.assertRaises(ValueError): Intake(root, 'test', [GROUP], SECRET)
            with self.assertRaises(ValueError): Intake(root / 'subdir', 'test', [GROUP], SECRET)
            with self.assertRaises(ValueError): rebuild(root)
            self.assertEqual(sentinel.read_text(), 'original')
            link = Path(tmp) / 'alias'; link.symlink_to(root, target_is_directory=True)
            with self.assertRaises(ValueError): Intake(link, 'test', [GROUP], SECRET)
        self.intake.close()
        with self.assertRaises(ValueError): Intake(self.tmp.name, 'another', [GROUP], SECRET)
        self.intake = Intake(self.tmp.name, 'test', [GROUP], SECRET)

    def test_canonical_vectors_and_rejection(self):
        self.assertEqual(hashlib.sha256(canonical(b'{ }')).hexdigest(), '44136fa355b3678a1146ad16f7e8649e94fb4fc21fe77e8310c060f61caaff8a')
        self.assertEqual(canonical(b'{"n":-0e9}'), b'{"n":0}')
        for raw in (b'{"a":1,"a":2}', b'{"n":1e999999999}', b'{"s":"\\ud800"}'):
            with self.assertRaises(Rejected): canonical(raw)


if __name__ == '__main__': unittest.main()
