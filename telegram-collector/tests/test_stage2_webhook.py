"""Exercise durable webhook state with fake network calls only."""
import base64
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from uuid import uuid4
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import managed_webhook as m


class ManagedWebhook(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        (self.root / 'archive').mkdir()
        def private(name, data):
            path = self.root / name
            path.write_bytes(data)
            path.chmod(0o600)
            return str(path)
        secret = base64.urlsafe_b64encode(b'a' * 32).decode().rstrip('=')
        self.config = {'bot_id': '42', 'endpoint': 'https://example.invalid/telegram',
                       'allowed_updates': ['message', 'edited_message'],
                       'token_file': private('token', b'42:fake'), 'secret_file': private('secret', secret.encode()),
                       'registry': private('registry', b'{"version":1,"bots":{}}'),
                       'restore_guard': private('guard', b'{"version":1,"restore_review":false}'),
                       'archive_namespace': str(uuid4()), 'archive_root': str(self.root / 'archive'),
                       'lock': str(self.root / 'registry.lock')}
        self.calls = []
        def fake(token, method, payload):
            self.calls.append((method, payload))
            if method == 'getMe':
                return {'id': 42, 'is_bot': True}
            state = json.loads(Path(self.config['registry']).read_text())['bots']['42']
            self.assertEqual(state['result'], 'pending')
            self.assertIsNone(state['applied_at'])
            self.assertFalse(payload['drop_pending_updates'])
            return True
        self.fake = fake

    def test_success_status_and_private_registry(self):
        self.assertEqual(m.status(self.config), {'state': 'unconfigured', 'late_risk': False})
        self.assertEqual(m.apply(self.config, self.fake), {'state': 'confirmed', 'late_risk': False})
        self.assertEqual(m.status(self.config), {'state': 'confirmed', 'late_risk': False})
        self.assertEqual([method for method, _ in self.calls], ['getMe', 'setWebhook'])
        state = Path(self.config['registry']).read_text()
        self.assertNotIn('42:fake', state)
        self.assertNotIn(Path(self.config['secret_file']).read_text(), state)

    def test_uncertain_then_explicit_identical_retry_preserves_late_risk(self):
        def fails(token, method, payload):
            if method == 'getMe':
                return {'id': 42, 'is_bot': True}
            raise OSError('no response')
        with self.assertRaises(OSError):
            m.apply(self.config, fails)
        self.assertEqual(m.status(self.config)['state'], 'pending')
        self.assertTrue(m.status(self.config)['late_risk'])
        with self.assertRaises(m.GuardError):
            m.apply(self.config, self.fake)
        changed = {**self.config, 'endpoint': 'https://example.invalid/new'}
        with self.assertRaises(m.GuardError):
            m.apply(changed, self.fake, owner_stopped=True)
        self.assertEqual(self.calls, [])
        self.assertEqual(m.apply(self.config, self.fake, owner_stopped=True), {'state': 'confirmed', 'late_risk': True})
        with self.assertRaises(m.GuardError):
            m.apply(changed, self.fake)
        self.assertTrue(m.status(self.config)['late_risk'])

    def test_restore_guard_and_other_secret_fail_before_network(self):
        Path(self.config['restore_guard']).write_text('{"version":1,"restore_review":true}')
        self.assertEqual(m.status(self.config)['state'], 'unknown')
        with self.assertRaises(m.GuardError):
            m.apply(self.config, self.fake)
        self.assertEqual(self.calls, [])
        Path(self.config['restore_guard']).write_text('{"version":1,"restore_review":false}')
        Path(self.config['registry']).write_text('{"version":1,"bots":{"1":{}}}')
        with self.assertRaises(m.GuardError):
            m.apply(self.config, self.fake)
        self.assertEqual(self.calls, [])

    def test_sync_failure_and_exclusive_owner_fail_before_setwebhook(self):
        with patch.object(m, '_sync_directory', side_effect=OSError('sync failed')):
            with self.assertRaises(OSError):
                m.apply(self.config, self.fake)
        self.assertEqual(self.calls, [])
        write = m._write
        def fail_registry(path, data):
            if str(path) == self.config['registry']:
                raise OSError('registry write failed')
            return write(path, data)
        with patch.object(m, '_write', side_effect=fail_registry):
            with self.assertRaises(OSError):
                m.apply(self.config, self.fake)
        self.assertEqual([method for method, _ in self.calls], ['getMe'])
        self.calls.clear()
        with m._lock(self.config['lock']):
            with self.assertRaises(m.GuardError):
                m.apply(self.config, self.fake, owner_stopped=True)
        self.assertEqual(self.calls, [])

    def test_config_secret_and_identity_validation(self):
        config_file = self.root / 'config.json'
        config_file.write_text(json.dumps(self.config))
        config_file.chmod(0o600)
        self.assertEqual(m.load_config(config_file), self.config)
        config_file.chmod(0o644)
        with self.assertRaises(m.GuardError):
            m.load_config(config_file)
        Path(self.config['secret_file']).write_text('short')
        with self.assertRaises(m.GuardError):
            m.apply(self.config, self.fake)
        self.assertEqual(self.calls, [])

    def test_bad_secret_and_guard_do_not_reach_fake_bot(self):
        secret = Path(self.config['secret_file'])
        secret.write_bytes(b'\xff')
        with self.assertRaises(m.GuardError):
            m.apply(self.config, self.fake)
        secret.write_bytes(base64.urlsafe_b64encode(b'a' * 32).rstrip(b'='))
        token = Path(self.config['token_file'])
        token.write_bytes(b'bad token')
        with self.assertRaises(m.GuardError):
            m.apply(self.config, self.fake)
        token.write_bytes(b'42:fake')
        guard = Path(self.config['restore_guard'])
        guard.write_text('{"version":true,"restore_review":false}')
        with self.assertRaises(m.GuardError):
            m.apply(self.config, self.fake)
        self.assertEqual(self.calls, [])

    def test_invalid_or_ambiguous_protected_configuration_blocks_network(self):
        config_file = self.root / 'config.json'
        for changes in ({'endpoint': 'http://example.invalid/telegram'},
                        {'endpoint': 'https://user@example.invalid/telegram'},
                        {'bot_id': '9223372036854775808'}, {'bot_id': '0'},
                        {'allowed_updates': []}, {'allowed_updates': ['message', 'message']},
                        {'allowed_updates': ['invented']}, {'archive_namespace': 'invalid'},
                        {'lock': str(self.root / 'different-lock')}, {'registry': 'relative'},
                        {'secret_file': str(Path(self.config['archive_root']) / 'secret')}):
            with self.subTest(changes=changes):
                config_file.write_text(json.dumps({**self.config, **changes}))
                config_file.chmod(0o600)
                with self.assertRaises(m.GuardError):
                    m.load_config(config_file)
        config_file.write_text('{"version":1,"version":2}')
        with self.assertRaises(m.GuardError):
            m.load_config(config_file)
        self.assertEqual(self.calls, [])

    def test_bad_getme_and_network_outcome_do_not_confirm(self):
        for result in ({'id': 43, 'is_bot': True}, {'id': 42, 'is_bot': False}, {'id': '42', 'is_bot': True}):
            with self.subTest(result=result):
                def wrong(_, method, __):
                    self.assertEqual(method, 'getMe')
                    return result
                with self.assertRaises(m.GuardError):
                    m.apply(self.config, wrong)
                self.assertEqual(m.status(self.config)['state'], 'unconfigured')
        def invalid_response(_, method, __):
            return {'id': 42, 'is_bot': True} if method == 'getMe' else False
        with self.assertRaises(m.GuardError):
            m.apply(self.config, invalid_response)
        self.assertEqual(m.status(self.config)['state'], 'pending')

    def test_old_or_untrusted_protected_files_block_before_network(self):
        registry = Path(self.config['registry'])
        for bad in ('{"version":1,"bots":{"42":{}}}', '{"version":2,"bots":{}}',
                    '{"version":1,"bots":{},"extra":0}', '{broken'):
            with self.subTest(bad=bad):
                registry.write_text(bad)
                with self.assertRaises(m.GuardError):
                    m.apply(self.config, self.fake)
                self.assertEqual(m.status(self.config)['state'], 'unknown')
        registry.write_text('{"version":1,"bots":{}}')
        registry.chmod(0o644)
        with self.assertRaises(m.GuardError):
            m.apply(self.config, self.fake)
        self.assertEqual(self.calls, [])

    def test_different_bots_cannot_share_secret(self):
        m.apply(self.config, self.fake)
        other = {**self.config, 'bot_id': '43'}
        self.calls.clear()
        with self.assertRaises(m.GuardError):
            m.apply(other, self.fake)
        self.assertEqual(self.calls, [])

    def test_late_attempt_or_changed_guard_cannot_confirm_or_receive(self):
        def supersede(_, method, __):
            if method == 'getMe':
                return {'id': 42, 'is_bot': True}
            state = json.loads(Path(self.config['registry']).read_bytes())
            state['bots']['42']['attempt_id'] = str(uuid4())
            m._write(self.config['registry'], state)
            return True
        with self.assertRaises(m.GuardError):
            m.apply(self.config, supersede)
        self.assertEqual(m.status(self.config)['state'], 'pending')
        with self.assertRaises(m.GuardError):
            with m.receive_guard(self.config):
                self.fail('pending cannot receive')
        m.apply(self.config, self.fake, owner_stopped=True)
        state = json.loads(Path(self.config['registry']).read_bytes())
        state['bots']['42']['secret_sha256'] = '0' * 64
        m._write(self.config['registry'], state)
        with self.assertRaises(m.GuardError):
            with m.receive_guard(self.config):
                self.fail('mismatched fingerprint cannot receive')

    def test_legacy_guard_requires_readable_registry_and_blocks_managed_bot(self):
        class LegacyAPI:
            def __init__(self, bot_id):
                self.bot_id, self.calls = bot_id, []
            def api(self, method, payload):
                self.calls.append(method)
                return {'id': self.bot_id, 'is_bot': True}
        bot = LegacyAPI(42)
        with self.assertRaises(m.GuardError):
            with m.legacy_guard(None, self.config['restore_guard'], self.config['lock'], bot):
                self.fail('must not allow mutation')
        self.assertEqual(bot.calls, [])
        m.apply(self.config, self.fake)
        with self.assertRaises(m.GuardError):
            with m.legacy_guard(self.config['registry'], self.config['restore_guard'], self.config['lock'], bot):
                self.fail('must not allow mutation')
        self.assertEqual(bot.calls, ['getMe'])
        other = LegacyAPI(43)
        with m.legacy_guard(self.config['registry'], self.config['restore_guard'], self.config['lock'], other):
            self.assertEqual(other.calls, ['getMe'])
        self.assertEqual(other.calls, ['getMe'])

    def test_operator_cli_against_loopback_fake_bot_api(self):
        import os
        import subprocess
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from urllib.parse import parse_qs
        seen = []
        class FakeAPI(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass
            def do_POST(self):
                payload = parse_qs(self.rfile.read(int(self.headers['Content-Length'])).decode())
                seen.append((self.path, payload))
                result = {'id': 42, 'is_bot': True} if self.path.endswith('/getMe') else True
                body = json.dumps({'ok': True, 'result': result}).encode()
                self.send_response(200)
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)
        server = ThreadingHTTPServer(('127.0.0.1', 0), FakeAPI)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.shutdown)
        config_file = self.root / 'config.json'
        config_file.write_text(json.dumps(self.config))
        config_file.chmod(0o600)
        script = Path(__file__).resolve().parents[1] / 'telegram-webhook'
        env = {**os.environ, 'COLLECTOR_CLOSED_TEST': '1', 'COLLECTOR_FAKE_API_BASE': f'http://127.0.0.1:{server.server_port}'}
        process = subprocess.run([sys.executable, str(script), 'apply', '--config', str(config_file)],
                                 env=env, text=True, capture_output=True, check=False)
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertEqual(json.loads(process.stdout)['state'], 'confirmed')
        self.assertEqual([path.rsplit('/', 1)[-1] for path, _ in seen], ['getMe', 'setWebhook'])
        self.assertEqual(seen[1][1]['drop_pending_updates'], ['false'])
        self.assertEqual(json.loads(seen[1][1]['allowed_updates'][0]), self.config['allowed_updates'])
        self.assertNotIn('42:fake', process.stdout + process.stderr)
        self.assertNotIn(Path(self.config['secret_file']).read_text(), process.stdout + process.stderr)
        check = subprocess.run([sys.executable, str(script), 'status', '--config', str(config_file)],
                               env=env, text=True, capture_output=True, check=False)
        self.assertEqual(json.loads(check.stdout), {'state': 'confirmed', 'late_risk': False})
        self.assertEqual(len(seen), 2)
        invalid = subprocess.run([sys.executable, str(script), 'status', '--config', str(config_file), '--owner-stopped'],
                                 env=env, text=True, capture_output=True, check=False)
        self.assertEqual(invalid.returncode, 1)
        self.assertNotIn('42:fake', invalid.stdout + invalid.stderr)
        self.assertEqual(len(seen), 2)

class ManagedArchive(ManagedWebhook):
    def test_second_bot_with_shared_registry_waits_for_first_receiver(self):
        import managed_archive as archive
        from types import SimpleNamespace

        other_root = self.root / 'other-archive'
        other_root.mkdir()
        other_token = self.root / 'other-token'
        other_token.write_text('43:fake')
        other_token.chmod(0o600)
        other_secret = self.root / 'other-secret'
        other_secret.write_bytes(base64.urlsafe_b64encode(b'b' * 32).rstrip(b'='))
        other_secret.chmod(0o600)
        other = {**self.config, 'bot_id': '43', 'archive_root': str(other_root),
                 'archive_namespace': str(uuid4()), 'token_file': str(other_token),
                 'secret_file': str(other_secret)}

        def fake_other(token, method, payload):
            return {'id': 43, 'is_bot': True} if method == 'getMe' else True

        m.apply(self.config, self.fake)
        m.apply(other, fake_other)
        first = SimpleNamespace(api=lambda *args: {'id': 42, 'is_bot': True})
        second = SimpleNamespace(api=lambda *args: fake_other(None, *args))
        with archive.confirmed_run(self.config, first):
            with self.assertRaisesRegex(m.GuardError, 'owner already active'):
                with archive.confirmed_run(other, second):
                    self.fail('second managed receiver started')
        with archive.confirmed_run(other, second) as identity:
            self.assertEqual(identity['bot_id'], '43')

    def test_wrong_collector_identity_and_conflicting_metadata_fail_before_receive(self):
        import managed_archive as a
        import collector as c
        m.apply(self.config, self.fake)
        class WrongTelegram:
            def api(self, method, payload):
                return {'id': 43, 'is_bot': True}
        with self.assertRaises(m.GuardError):
            with a.confirmed_run(self.config, WrongTelegram()):
                self.fail('wrong bot must not start')
        class FakeTelegram:
            def api(self, method, payload):
                return {'id': 42, 'is_bot': True}
        with a.confirmed_run(self.config, FakeTelegram()):
            pass
        metadata = Path(self.config['archive_root']) / '_состояние' / 'collector-identity.json'
        metadata.write_text(json.dumps({'archive_namespace': self.config['archive_namespace'], 'bot_id': '43'}))
        with self.assertRaises(m.GuardError):
            with a.confirmed_run(self.config, FakeTelegram()):
                self.fail('different bot archive must stay closed')
        metadata.write_text(json.dumps({'archive_namespace': self.config['archive_namespace'], 'bot_id': '42'}))
        with patch.object(c, 'durable_create', return_value=False):
            with self.assertRaises(m.GuardError):
                with a.confirmed_run(self.config, FakeTelegram()):
                    self.fail('run collision must stay closed')
    def test_confirmed_run_evidence_and_fail_closed_receiving(self):
        from http.server import ThreadingHTTPServer
        import urllib.request
        import urllib.error
        import managed_archive as a
        import collector as c
        from zoneinfo import ZoneInfo
        m.apply(self.config, self.fake)
        class FakeTelegram:
            def api(self, method, payload):
                if method != 'getMe':
                    raise AssertionError('only fake getMe is allowed')
                return {'id': 42, 'is_bot': True}
        root = Path(self.config['archive_root'])
        with a.confirmed_run(self.config, FakeTelegram()) as identity:
            self.assertEqual(identity['archive_namespace'], self.config['archive_namespace'])
            with self.assertRaises(m.GuardError):
                with a.writer_lock(root):
                    self.fail('second writer must not start')
            run = json.loads((root / '_состояние' / 'подтверждённые-запуски' / (identity['run_id'] + '.json')).read_text())
            self.assertEqual(run['bot_id'], '42')
            self.assertEqual(run['evidence'], 'collector_get_me')
            collector = c.Collector(root, ZoneInfo('UTC'), FakeTelegram(), identity=identity)
            secret = Path(self.config['secret_file']).read_text()
            server = ThreadingHTTPServer(('127.0.0.1', 0), c.make_handler(collector, secret, receive_guard=lambda: m.receive_guard(self.config)))
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                url = f'http://127.0.0.1:{server.server_port}/telegram'
                def request(body, supplied):
                    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={'X-Telegram-Bot-Api-Secret-Token': supplied})
                    try:
                        with urllib.request.urlopen(req) as resp:
                            return resp.status
                    except urllib.error.HTTPError as error:
                        error.close()
                        return error.code
                self.assertEqual(request({'update_id': 1}, 'wrong'), 403)
                self.assertEqual(request({'update_id': 1}, secret), 200)
                self.assertEqual(json.loads((root / '_события' / '1.json').read_bytes())['collector_identity'], identity)
                Path(self.config['restore_guard']).write_text('{"version":1,"restore_review":true}')
                self.assertEqual(request({'update_id': 2}, secret), 503)
                self.assertFalse((root / '_события' / '2.json').exists())
            finally:
                server.shutdown()
                server.server_close()
                thread.join()
        with a.writer_lock(root):
            pass

    def test_existing_history_needs_review_and_is_not_attributed(self):
        import managed_archive as a
        import collector as c
        root = Path(self.config['archive_root'])
        m.apply(self.config, self.fake)
        c.save_json(root / '_события' / '7.json', {'received_at': '2026-11-23T00:00:00+00:00', 'update': {'update_id': 7}})
        class FakeTelegram:
            def api(self, method, payload):
                return {'id': 42, 'is_bot': True}
        with self.assertRaises(m.GuardError):
            with a.confirmed_run(self.config, FakeTelegram()):
                pass
        with a.confirmed_run(self.config, FakeTelegram(), attach_existing_unknown=True) as identity:
            self.assertNotIn('collector_identity', json.loads((root / '_события' / '7.json').read_text()))
        with a.confirmed_run(self.config, FakeTelegram()) as restarted:
            self.assertNotEqual(restarted['run_id'], identity['run_id'])
        with self.assertRaises(m.GuardError):
            with a.confirmed_run({**self.config, 'archive_namespace': '00000000-0000-0000-0000-000000000001'}, FakeTelegram()):
                pass

    def test_status_reflects_live_guard_not_stale_run(self):
        import os
        import managed_archive as a
        import platform_pg_telegram_archive as archive
        m.apply(self.config, self.fake)
        config_path = self.root / 'collector-config.json'
        config_path.write_text(json.dumps(self.config))
        config_path.chmod(0o600)
        archives_path = self.root / 'archive-registry.json'
        archives_path.write_text(json.dumps({'version': 1, 'archives': [{
            'archive_namespace': self.config['archive_namespace'], 'root': self.config['archive_root'],
            'label': 'Fake', 'role': 'active'}]}))
        archives_path.chmod(0o600)
        env = {'TRADING_TELEGRAM_ARCHIVE_REGISTRY': str(archives_path), 'TRADING_TELEGRAM_COLLECTOR_CONFIG': str(config_path)}
        class FakeTelegram:
            def api(self, method, payload):
                return {'id': 42, 'is_bot': True}
        with patch.dict(os.environ, env):
            items = archive.registry()
            self.assertEqual(archive.receiving_guard(items, '42')[1]['state'], 'unknown')
            with a.confirmed_run(self.config, FakeTelegram()):
                webhook, guard = archive.receiving_guard(items, '42')
                self.assertEqual(webhook, 'configured')
                self.assertEqual(guard['state'], 'clear')
                self.assertIsNotNone(guard['checked_at'])
                Path(self.config['restore_guard']).write_text('{"version":1,"restore_review":true}')
                _, guard = archive.receiving_guard(items, '42')
                self.assertEqual(guard['state'], 'restricted')
                self.assertEqual(guard['restrictions'], [{'reason': 'restore_review', 'scope': 'instance'}])
                Path(self.config['restore_guard']).write_text('{"version":1,"restore_review":false}')
            self.assertEqual(archive.receiving_guard(items, '42')[1]['state'], 'unknown')
