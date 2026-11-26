"""Protected collector backup failures never unblock receive or contact Telegram."""
import base64
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4
import json

import platform_pg_telegram_backup as backup


class CollectorBackup(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.archive = self.root / 'archive'
        self.archive.mkdir()
        def private(name, value):
            path = self.root / name
            path.write_bytes(value)
            path.chmod(0o600)
            return str(path)
        namespace = str(uuid4())
        registry = private('webhook-registry', b'{"version":1,"bots":{}}')
        self.config = {'bot_id': '42', 'endpoint': 'https://example.invalid/telegram', 'allowed_updates': ['message'],
                       'token_file': private('token', b'fake:42'),
                       'secret_file': private('secret', base64.urlsafe_b64encode(b'a' * 32).rstrip(b'=')),
                       'registry': registry, 'lock': registry + '.lock',
                       'restore_guard': private('guard', b'{"version":1,"restore_review":false}'),
                       'archive_namespace': namespace, 'archive_root': str(self.archive)}
        self.config_file = private('config', json.dumps(self.config).encode())
        self.archives_file = private('archives', json.dumps({'version': 1, 'archives': [{
            'archive_namespace': namespace, 'root': str(self.archive), 'label': 'Fake', 'role': 'active'}]}).encode())
        self.env = {'TRADING_TELEGRAM_COLLECTOR_CONFIG': self.config_file, 'TRADING_TELEGRAM_ARCHIVE_REGISTRY': self.archives_file}
        self.key = b'k' * 32
        self.stage = self.root / 'staged'
        self.stage.mkdir(mode=0o700)

    def test_incomplete_configuration_never_creates_false_safe_state(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(backup.collect(None))
            backup.prepare_restore(self.stage, None, None)
        with patch.dict(os.environ, {'TRADING_TELEGRAM_ARCHIVE_REGISTRY': self.archives_file}, clear=True):
            with self.assertRaises(backup.CollectorBackupError):
                backup.collect(None)
            with self.assertRaises(backup.CollectorBackupError):
                backup.prepare_restore(self.stage, None, None)
        with patch.dict(os.environ, self.env, clear=True):
            with self.assertRaises(backup.CollectorBackupError):
                backup.collect(None)
            Path(self.config['restore_guard']).write_text('{broken')
            with self.assertRaises(backup.CollectorBackupError):
                backup.collect(self.key)
        self.assertFalse(any(self.stage.iterdir()))

    def test_restore_detects_tamper_missing_key_and_wrong_credentials(self):
        with patch.dict(os.environ, self.env, clear=True):
            files, digest = backup.collect(self.key)
            backup.write_backup(self.stage, files)
            with self.assertRaises(backup.CollectorBackupError):
                backup.prepare_restore(self.stage, digest, None)
            with self.assertRaises(backup.CollectorBackupError):
                backup.prepare_restore(self.stage, '0' * 64, self.key)
            token = Path(self.config['token_file'])
            original = token.read_bytes()
            token.write_bytes(b'fake:different')
            with self.assertRaises(backup.CollectorBackupError):
                backup.prepare_restore(self.stage, digest, self.key)
            token.write_bytes(original)
            backup.prepare_restore(self.stage, digest, self.key)
            self.assertTrue(json.loads(Path(self.config['restore_guard']).read_text())['restore_review'])
            self.assertEqual((self.stage / 'collector-registry').read_bytes(), files['collector-registry'])

    def test_restore_of_old_snapshot_still_sets_current_guard(self):
        with patch.dict(os.environ, self.env, clear=True):
            backup.prepare_restore(self.stage, None, None)
            self.assertTrue(json.loads(Path(self.config['restore_guard']).read_text())['restore_review'])

    def test_awaiting_review_audit_is_protected_in_backup(self):
        with patch.dict(os.environ, self.env, clear=True):
            module = backup._module()
            guard = {'version': 3, 'restore_review': True, 'snapshot_at': '2026-11-24T00:00:00+00:00',
                     'manifest_sha256': 'a' * 64, 'review_id': str(uuid4())}
            module._write(self.config['restore_guard'], guard)
            with self.assertRaises(backup.CollectorBackupError):
                backup.collect(self.key)
            review_path = self.config['restore_guard'] + '.reviews'
            module._write(review_path, {'version': 1, 'reviews': []})
            files, digest = backup.collect(self.key)
            self.assertIn('collector-reviews', files)
            backup.write_backup(self.stage, files)
            Path(review_path).unlink()
            backup.prepare_restore(self.stage, digest, self.key)
            self.assertEqual(json.loads(Path(review_path).read_text()), {'version': 1, 'reviews': []})
            self.assertTrue(json.loads(Path(self.config['restore_guard']).read_text())['restore_review'])
