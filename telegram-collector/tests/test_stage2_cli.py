"""Collector CLI regression without any real network or credentials."""
from contextlib import redirect_stdout
from io import StringIO
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import collector
import managed_webhook


class CollectorCLI(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.calls = []
        calls = self.calls
        class FakeTelegram:
            def __init__(self, token):
                self.token = token
            def api(self, method, payload):
                calls.append(method)
                if method == 'getMe':
                    return {'id': 42, 'is_bot': True}
                return True
        self.telegram = patch.object(collector, 'Telegram', FakeTelegram)
        self.telegram.start()
        self.addCleanup(self.telegram.stop)
        self.environment = {'COLLECTOR_DATA_DIR': str(self.root / 'archive'),
                            'TELEGRAM_BOT_TOKEN': '42:fake', 'TELEGRAM_WEBHOOK_SECRET': 'fake_secret'}

    def call(self, *args, env=None):
        output = StringIO()
        with patch.dict(os.environ, {**self.environment, **(env or {})}, clear=True), \
             patch.object(sys, 'argv', ['collector.py', *args]), redirect_stdout(output):
            result = collector.main()
        return result, output.getvalue()

    def test_old_network_mutations_require_registry_and_shared_lock(self):
        for command in ('set-webhook', 'delete-webhook'):
            args = (command, '--url', 'https://example.invalid/telegram') if command == 'set-webhook' else (command,)
            with self.subTest(command=command), self.assertRaises(managed_webhook.GuardError):
                self.call(*args)
        self.assertEqual(self.calls, [])
        registry = self.root / 'registry'
        guard = self.root / 'guard'
        registry.write_text('{"version":1,"bots":{}}')
        guard.write_text('{"version":1,"restore_review":false}')
        registry.chmod(0o600)
        guard.chmod(0o600)
        env = {'COLLECTOR_WEBHOOK_REGISTRY': str(registry), 'COLLECTOR_WEBHOOK_RESTORE_GUARD': str(guard),
               'COLLECTOR_WEBHOOK_LOCK': str(registry) + '.lock'}
        self.assertEqual(self.call('set-webhook', '--url', 'https://example.invalid/telegram', env=env)[0], 0)
        self.assertEqual(self.call('delete-webhook', env=env)[0], 0)
        self.assertEqual(self.calls, ['getMe', 'setWebhook', 'getMe', 'deleteWebhook'])

    def test_rebuild_retry_status_and_clean_shutdown(self):
        class FakeServer:
            def __init__(self, address, handler):
                pass
            def serve_forever(self):
                raise KeyboardInterrupt()
            def server_close(self):
                pass
        with patch.object(collector, 'ThreadingHTTPServer', FakeServer):
            self.assertEqual(self.call('serve')[0], 0)
        result, output = self.call('status')
        self.assertEqual(result, 0)
        self.assertIn('Полнота архива', output)
        self.assertEqual(self.call('retry')[0], 0)
        self.assertEqual(self.call('rebuild')[0], 0)
        self.assertEqual(self.calls, [])

    def test_managed_marker_prevents_legacy_serve(self):
        archive = Path(self.environment['COLLECTOR_DATA_DIR'])
        archive.mkdir()
        marker = archive / '.collector-managed.json'
        marker.write_text('{}')
        marker.chmod(0o600)
        with self.assertRaises(ValueError):
            self.call('serve')
        self.assertEqual(self.calls, [])

    def test_failed_server_start_stops_worker_before_releasing_archive(self):
        import managed_archive
        stopped = collector.Collector.stop_worker
        with patch.object(collector, 'ThreadingHTTPServer', side_effect=OSError('bind failed')), \
             patch.object(collector.Collector, 'stop_worker', autospec=True, side_effect=stopped) as stop:
            with self.assertRaises(OSError):
                self.call('serve')
            stop.assert_called_once()
        with managed_archive.writer_lock(Path(self.environment['COLLECTOR_DATA_DIR'])):
            pass

    def test_corrupt_archive_is_reported_and_not_called_complete(self):
        archive = Path(self.environment['COLLECTOR_DATA_DIR'])
        event = archive / '_события' / '1.json'
        event.parent.mkdir(parents=True)
        event.write_text('{broken')
        sessions = archive / '_состояние' / 'запуски'
        sessions.mkdir(parents=True)
        (sessions / 'last.json').write_text('{broken')
        code, output = self.call('status')
        self.assertEqual(code, 0)
        self.assertIn('недоступна для чтения', output)
        self.assertIn('не подтверждаются', output)
        self.assertEqual(self.call('retry')[0], 1)
        self.assertEqual(self.call('rebuild')[0], 1)
        self.assertEqual(self.calls, [])

    def test_invalid_url_does_not_call_network(self):
        with self.assertRaises(SystemExit):
            self.call('set-webhook', '--url', 'http://example.invalid/telegram')
        self.assertEqual(self.calls, [])
