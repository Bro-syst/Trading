"""Start the actual collector against loopback fake Bot API and a temporary archive."""
import base64
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch
from uuid import uuid4

import platform_pg_telegram_archive as archive


class CollectorRuntime(unittest.TestCase):
    def test_fake_operator_collector_restart_and_diagnostics(self):
        calls = []
        class FakeAPI(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass
            def do_POST(self):
                self.rfile.read(int(self.headers['Content-Length']))
                name = self.path.rsplit('/', 1)[-1]
                calls.append(name)
                result = {'id': 42, 'is_bot': True} if name == 'getMe' else True
                data = json.dumps({'ok': True, 'result': result}).encode()
                self.send_response(200)
                self.send_header('Content-Length', str(len(data)))
                self.end_headers()
                self.wfile.write(data)
        fake = ThreadingHTTPServer(('127.0.0.1', 0), FakeAPI)
        thread = threading.Thread(target=fake.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(fake.server_close)
        self.addCleanup(thread.join, 2)
        self.addCleanup(fake.shutdown)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            store = root / 'archive'
            store.mkdir()
            def private(name, data):
                path = root / name
                path.write_bytes(data)
                path.chmod(0o600)
                return str(path)
            token = '42:fake-runtime'
            secret = base64.urlsafe_b64encode(b'z' * 32).decode().rstrip('=')
            registry = private('webhook-registry', b'{"version":1,"bots":{}}')
            namespace = str(uuid4())
            config = {'bot_id': '42', 'endpoint': 'https://example.invalid/telegram', 'allowed_updates': ['message'],
                      'token_file': private('token', token.encode()), 'secret_file': private('secret', secret.encode()),
                      'registry': registry, 'lock': registry + '.lock',
                      'restore_guard': private('guard', b'{"version":1,"restore_review":false}'),
                      'archive_namespace': namespace, 'archive_root': str(store)}
            config_file = private('config', json.dumps(config).encode())
            archives_file = private('archives', json.dumps({'version': 1, 'archives': [{'archive_namespace': namespace,
                                    'root': str(store), 'label': 'Fake', 'role': 'active'}]}).encode())
            env = {**os.environ, 'COLLECTOR_CLOSED_TEST': '1', 'COLLECTOR_FAKE_API_BASE': f'http://127.0.0.1:{fake.server_port}',
                   'COLLECTOR_MANAGED_CONFIG': config_file, 'COLLECTOR_DATA_DIR': str(store)}
            collector_dir = Path(__file__).resolve().parents[1] / 'telegram-collector'
            applied = subprocess.run([sys.executable, str(collector_dir / 'telegram-webhook'), 'apply', '--config', config_file],
                                     env=env, text=True, capture_output=True, check=False)
            self.assertEqual(applied.returncode, 0, applied.stderr)
            self.assertEqual(json.loads(applied.stdout)['state'], 'confirmed')
            with socket.socket() as reservation:
                reservation.bind(('127.0.0.1', 0))
                port = reservation.getsockname()[1]
            endpoint = f'http://127.0.0.1:{port}/telegram'
            body = json.dumps({'update_id': 15, 'message': {'message_id': 7, 'date': 1790000000,
                              'chat': {'id': -9007199254740993, 'title': 'Fake chat', 'type': 'group'}, 'text': 'fake'}}).encode()
            def post():
                req = urllib.request.Request(endpoint, data=body, headers={'X-Telegram-Bot-Api-Secret-Token': secret})
                with urllib.request.urlopen(req, timeout=1) as response:
                    return response.status
            def start():
                process = subprocess.Popen([sys.executable, str(collector_dir / 'collector.py'), 'serve', '--port', str(port)],
                                           env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                for _ in range(100):
                    if process.poll() is not None:
                        self.fail('collector stopped before becoming ready: ' + process.communicate()[1])
                    try:
                        if post() == 200:
                            return process
                    except (OSError, urllib.error.URLError):
                        time.sleep(0.05)
                process.terminate()
                process.communicate(timeout=10)
                self.fail('collector did not become ready')
            def stop(process):
                process.terminate()
                out, err = process.communicate(timeout=10)
                self.assertNotIn(token, out + err)
                self.assertNotIn(secret, out + err)
            with patch.dict(os.environ, {'TRADING_TELEGRAM_ARCHIVE_REGISTRY': archives_file, 'TRADING_TELEGRAM_COLLECTOR_CONFIG': config_file}):
                first = start()
                try:
                    event_path = store / '_события' / '15.json'
                    original = event_path.read_bytes()
                    event = json.loads(original)
                    items = archive.registry()
                    self.assertEqual(archive.collector_status(items, '42')['receiving'], 'observed')
                    self.assertEqual(archive.receiving_guard(items, '42')[1]['state'], 'clear')
                finally:
                    stop(first)
                self.assertEqual(archive.receiving_guard(items, '42')[1]['state'], 'unknown')
                second = start()
                try:
                    self.assertEqual(event_path.read_bytes(), original)
                    self.assertEqual(json.loads(event_path.read_bytes())['collector_identity'], event['collector_identity'])
                    self.assertEqual(archive.receiving_guard(items, '42')[1]['state'], 'clear')
                finally:
                    stop(second)
            self.assertEqual(calls.count('setWebhook'), 1)
            self.assertGreaterEqual(calls.count('getMe'), 3)
