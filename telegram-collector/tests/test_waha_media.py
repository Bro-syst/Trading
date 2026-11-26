"""Synthetic in-memory transport: no WAHA server and no real messages."""
import hashlib
import fcntl
import hmac
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import waha_media

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from waha_webhook import Intake
from waha_media import Downloader, LIMIT
from waha_worker import run_once


class Transport:
    def __init__(self, info, content): self.info, self.content, self.calls = info, content, []
    def open(self, request, timeout):
        self.calls.append(request.full_url)
        return io.BytesIO(json.dumps(self.info).encode() if len(self.calls) == 1 else self.content)


class MediaTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.intake = Intake(self.tmp.name, 'test', ['123@g.us'], b'secret')
        self.message = {'id':'id1', 'from':'123@g.us', 'fromMe':False, 'hasMedia':True}
        raw = json.dumps({'event':'message.any','session':'test','payload':self.message}).encode()
        mac = hmac.new(b'secret', raw, hashlib.sha512).hexdigest()
        self.assertEqual(self.intake.receive(raw, mac, 'sha512'), 204)
        self.event = next((Path(self.tmp.name) / '_события').glob('*.json'))
    def tearDown(self): self.intake.close(); self.tmp.cleanup()
    def client(self, url, content=b'pdf'):
        info = dict(self.message, media={'url':url,'filename':'../../unsafe.pdf','mimetype':'application/pdf'})
        transport = Transport(info, content)
        return Downloader(self.tmp.name, 'http://127.0.0.1:3000', 'synthetic-key', opener=transport), transport

    def test_save_and_check_corruption(self):
        client, transport = self.client('http://127.0.0.1:3000/api/files/a.pdf')
        state = client.fetch(self.event)
        self.assertEqual(state['state'], 'saved')
        self.assertEqual(state['sha256'], hashlib.sha256(b'pdf').hexdigest())
        self.assertIn('downloadMedia=true', transport.calls[0])
        self.assertEqual(client.fetch(self.event), state)
        content = next(Path(self.tmp.name).glob('_состояние/файлы/*/content'))
        content.write_bytes(b'changed')
        self.assertEqual(client.fetch(self.event)['state'], 'corrupt')
        self.assertEqual(content.read_bytes(), b'changed')

    def test_repeated_crash_after_pending_becomes_error(self):
        client, _ = self.client('http://127.0.0.1:3000/api/files/a')
        for _ in range(3):
            with patch.object(client, '_open', side_effect=SystemExit):
                with self.assertRaises(SystemExit): client.fetch(self.event)
        state = client.fetch(self.event)
        self.assertEqual(state['state'], 'error')
        self.assertEqual(state['reason'], 'retry_limit_after_interruption')
        self.assertEqual(state['attempts'], 3)

    def test_crash_after_publication_recovers_verified_content(self):
        client, _ = self.client('http://127.0.0.1:3000/api/files/a', b'verified')
        original_status = waha_media._status
        def crash_on_saved(directory, state):
            if state['state'] == 'saved': raise SystemExit()
            return original_status(directory, state)
        with patch('waha_media._status', side_effect=crash_on_saved):
            with self.assertRaises(SystemExit): client.fetch(self.event)
        state = client.fetch(self.event)
        self.assertEqual(state['state'], 'saved')
        self.assertEqual(state['size'], len(b'verified'))
        self.assertEqual(state['sha256'], hashlib.sha256(b'verified').hexdigest())
        self.assertNotIn('publication_pending', state)

    def test_publication_recovery_does_not_accept_modified_content(self):
        client, _ = self.client('http://127.0.0.1:3000/api/files/a', b'verified')
        original_status = waha_media._status
        def crash_on_saved(directory, state):
            if state['state'] == 'saved': raise SystemExit()
            return original_status(directory, state)
        with patch('waha_media._status', side_effect=crash_on_saved):
            with self.assertRaises(SystemExit): client.fetch(self.event)
        content = next(Path(self.tmp.name).glob('_состояние/файлы/*/content'))
        content.write_bytes(b'changed')
        self.assertEqual(client.fetch(self.event)['state'], 'corrupt')
        self.assertEqual(content.read_bytes(), b'changed')

    def test_manual_retry_and_concurrent_lock(self):
        for _ in range(3):
            client, _ = self.client(None)
            self.assertEqual(client.fetch(self.event)['reason'], 'missing_media_url')
        good, transport = self.client('http://127.0.0.1:3000/api/files/a', b'new')
        self.assertEqual(good.fetch(self.event)['reason'], 'missing_media_url')
        self.assertEqual(transport.calls, [])
        lock = next(Path(self.tmp.name).glob('_состояние/файлы/*/.download.lock'))
        with lock.open('r+b') as handle:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaises(RuntimeError): good.fetch(self.event, retry=True)
        state = good.fetch(self.event, retry=True)
        self.assertEqual(state['state'], 'saved')
        self.assertEqual(state['attempts'], 1)
        self.assertEqual(state['sha256'], hashlib.sha256(b'new').hexdigest())

    def test_projection_error_does_not_prevent_media_recovery(self):
        client, transport = self.client('http://127.0.0.1:3000/api/files/a')
        with patch('waha_worker.rebuild', side_effect=ValueError('synthetic')):
            result = run_once(self.tmp.name, 'Europe/Podgorica', client)
        self.assertTrue(result['projection_error'])
        self.assertEqual(result['media_checked'], 1)
        self.assertEqual(result['media_not_saved'], 0)
        self.assertEqual(len(transport.calls), 2)

    def test_edit_is_reported_without_guessing_version(self):
        edit = {'event':'message.edited','session':'test','payload':{'from':'123@g.us','id':'action','editedMessageId':'id1','body':'text','hasMedia':True}}
        raw = json.dumps(edit).encode()
        mac = hmac.new(b'secret', raw, hashlib.sha512).hexdigest()
        self.assertEqual(self.intake.receive(raw, mac, 'sha512'), 204)
        client, transport = self.client('http://127.0.0.1:3000/api/files/a')
        result = run_once(self.tmp.name, 'Europe/Podgorica', client)
        self.assertEqual(result['media_not_saved'], 1)
        states = [json.loads(p.read_bytes()) for p in Path(self.tmp.name).glob('_состояние/файлы/*/status.json')]
        self.assertIn('edit_version_unverified', [s.get('reason') for s in states])
        self.assertEqual(len(transport.calls), 2)

    def test_exact_limit_saved(self):
        client, _ = self.client('http://127.0.0.1:3000/api/files/a', b'x' * LIMIT)
        state = client.fetch(self.event)
        self.assertEqual(state['state'], 'saved')
        self.assertEqual(state['size'], LIMIT)

    def test_disallowed_origins_and_paths(self):
        for url in ('http://127.0.0.2:3000/api/files/a', 'http://127.0.0.1:3000/api/files/%2e%2e/a', 'http://127.0.0.1:3000/api/files/a?key=secret'):
            with self.subTest(url=url):
                # A distinct event for each attempt is unnecessary: unsupported is retriable.
                client, transport = self.client(url)
                self.assertEqual(client.fetch(self.event)['state'], 'unsupported')
                self.assertEqual(len(transport.calls), 1)

    def test_missing_empty_oversize_and_wrong_identity(self):
        client, transport = self.client(None)
        self.assertEqual(client.fetch(self.event)['state'], 'unavailable')
        client, transport = self.client('http://127.0.0.1:3000/api/files/x', b'')
        self.assertEqual(client.fetch(self.event)['reason'], 'empty_file')
        client, transport = self.client('http://127.0.0.1:3000/api/files/x', b'x'*(LIMIT+1))
        state = client.fetch(self.event)
        self.assertEqual(state['reason'], 'too_large')
        self.assertEqual(client.fetch(self.event), state)
        self.assertFalse(list(Path(self.tmp.name).glob('_состояние/файлы/*/content')))

if __name__ == '__main__': unittest.main()
