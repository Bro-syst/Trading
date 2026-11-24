"""Tests use only temporary archives and fake/local request handling."""
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import collector as c


class DurableEvents(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.collector = c.Collector(self.root, ZoneInfo('UTC'), object())

    def test_equal_repeat_and_conflicting_payload_are_durable_and_deduplicated(self):
        a = {'update_id': 42, 'message': {'text': 'first', 'value': 1}}
        b = {'message': {'value': 1, 'text': 'other'}, 'update_id': 42}
        self.collector.accept(a)
        path = self.root / '_события' / '42.json'
        first = path.read_bytes()
        self.collector.accept({'message': {'value': 1, 'text': 'first'}, 'update_id': 42})
        self.assertEqual(path.read_bytes(), first)
        self.collector.accept(b)
        self.collector.accept(b)
        self.assertEqual(path.read_bytes(), first)
        files = list((self.root / '_состояние' / 'конфликты').glob('*.json'))
        self.assertEqual(len(files), 1)
        proof = json.loads(files[0].read_text())
        self.assertEqual(proof['original_sha256'], hashlib.sha256(c.canonical_json(a)).hexdigest())
        self.assertEqual(proof['incoming_sha256'], hashlib.sha256(c.canonical_json(b)).hexdigest())
        self.assertEqual(proof['update'], b)
        self.assertEqual(self.collector.queue.qsize(), 2)

    def test_colliding_writers_do_not_replace_original(self):
        first = {'update_id': 3, 'data': 'one'}
        second = {'update_id': 3, 'data': 'two'}
        other = c.Collector(self.root, ZoneInfo('UTC'), object())
        barrier = threading.Barrier(2)
        errors = []
        def write(collector, payload):
            try:
                barrier.wait()
                collector.accept(payload)
            except Exception as exc:
                errors.append(exc)
        threads = [threading.Thread(target=write, args=(self.collector, first)),
                   threading.Thread(target=write, args=(other, second))]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(errors, [])
        original = json.loads((self.root / '_события' / '3.json').read_bytes())['update']
        proof = json.loads(next((self.root / '_состояние' / 'конфликты').glob('*.json')).read_bytes())
        self.assertEqual({original['data'], proof['update']['data']}, {'one', 'two'})

    def test_failure_is_not_acknowledged_and_retry_preserves_original(self):
        server = ThreadingHTTPServer(('127.0.0.1', 0), c.make_handler(self.collector, 'secret'))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.shutdown)
        url = f'http://127.0.0.1:{server.server_port}/telegram'
        def request(body, secret='secret'):
            req = urllib.request.Request(url, data=body, headers={'X-Telegram-Bot-Api-Secret-Token': secret})
            try:
                with urllib.request.urlopen(req) as response:
                    return response.status
            except urllib.error.HTTPError as error:
                error.close()
                return error.code
        payload = b'{"update_id":9,"value":1}'
        self.assertEqual(request(payload, 'wrong'), 403)
        self.assertEqual(request(b'{"update_id":9,"value":1,"value":2}'), 400)
        self.assertEqual(request(b'{"update_id":9,"value":NaN}'), 400)
        self.assertEqual(list(self.root.iterdir()), [])
        with patch.object(c, 'fsync_directory', side_effect=OSError('disk failure')):
            self.assertEqual(request(payload), 500)
        self.assertEqual(request(payload), 200)
        original = (self.root / '_события' / '9.json').read_bytes()
        with patch.object(c, 'durable_create', side_effect=OSError('disk failure')):
            self.assertEqual(request(b'{"update_id":9,"value":2}'), 500)
        self.assertEqual((self.root / '_события' / '9.json').read_bytes(), original)
        self.assertEqual(request(b'{"update_id":9,"value":2}'), 200)
        proofs = list((self.root / '_состояние' / 'конфликты').glob('*.json'))
        self.assertEqual(len(proofs), 1)
        proofs[0].write_text('{broken')
        self.assertEqual(request(b'{"update_id":9,"value":2}'), 500)
        self.assertEqual((self.root / '_события' / '9.json').read_bytes(), original)

    def test_old_envelope_stays_unknown_and_new_identity_is_preserved(self):
        old = {'received_at': '2026-11-23T00:00:00+00:00', 'update': {'update_id': 7}}
        c.save_json(self.root / '_события' / '7.json', old)
        identity = {'archive_namespace': '123', 'bot_id': '42', 'run_id': '456'}
        collector = c.Collector(self.root, ZoneInfo('UTC'), object(), identity=identity)
        collector.accept({'update_id': 7})
        collector.accept({'update_id': 8})
        self.assertEqual(json.loads((self.root / '_события' / '7.json').read_bytes()), old)
        self.assertEqual(json.loads((self.root / '_события' / '8.json').read_bytes())['collector_identity'], identity)

    def test_corrupt_conflict_evidence_is_not_acknowledged(self):
        first, second = {'update_id': 5, 'value': 1}, {'update_id': 5, 'value': 2}
        self.collector.accept(first)
        self.collector.accept(second)
        proof = next((self.root / '_состояние' / 'конфликты').glob('*.json'))
        payload = json.loads(proof.read_bytes())
        payload['original_sha256'] = 'f' * 64
        proof.write_text(json.dumps(payload))
        with self.assertRaises(c.ArchivePersistenceError):
            self.collector.accept(second)
        self.assertEqual(json.loads((self.root / '_события' / '5.json').read_bytes())['update'], first)

    def test_file_processing_remains_unavailable_when_file_cannot_be_downloaded(self):
        def update(uid, file):
            return {'update_id': uid, 'message': {'message_id': uid, 'date': 1790000000,
                    'chat': {'id': -1}, 'document': file}}
        self.collector.render({'update': update(1, {'file_name': 'no-id.pdf'})})
        self.collector.render({'update': update(2, {'file_id': 'fake', 'file_size': c.MAX_FILE + 1})})
        self.assertEqual([problem['state'] for problem in c.file_problems(self.root)], ['unavailable', 'unavailable'])
        with self.assertRaises(ValueError):
            self.collector.render({'update': {'update_id': 3, 'message': {'chat': {'id': -1}, 'date': 1}}})

    def test_fake_bot_download_errors_do_not_create_files(self):
        import io
        with patch.dict('os.environ', {'COLLECTOR_CLOSED_TEST': '0', 'COLLECTOR_FAKE_API_BASE': 'http://127.0.0.1:9'}):
            with self.assertRaises(ValueError):
                c.Telegram('fake:token')
        with patch.dict('os.environ', {}, clear=True):
            telegram = c.Telegram('fake:token')
        target = self.root / 'file.bin'
        with patch.object(telegram, 'api', return_value={}):
            with self.assertRaises(RuntimeError):
                telegram.download('id', target)
        with patch.object(telegram, 'api', return_value={'file_path': 'fake/file', 'file_size': 5}), \
             patch('urllib.request.urlopen', return_value=io.BytesIO(b'abcd')):
            with self.assertRaises(RuntimeError):
                telegram.download('id', target)
            self.assertFalse(target.exists())
        with patch.object(telegram, 'api', return_value={'file_path': 'fake/file', 'file_size': 4}), \
             patch('urllib.request.urlopen', return_value=io.BytesIO(b'abcd')):
            telegram.download('id', target)
        self.assertEqual(target.read_bytes(), b'abcd')
        with patch('urllib.request.urlopen', side_effect=OSError('fake token must not be logged')):
            with self.assertRaisesRegex(RuntimeError, 'недоступен'):
                telegram.api('getMe', {})
        with patch('urllib.request.urlopen', return_value=io.BytesIO(b'{"ok":false}')):
            with self.assertRaisesRegex(RuntimeError, 'отклонил'):
                telegram.api('getMe', {})
