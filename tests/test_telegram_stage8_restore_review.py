"""Offline receiving restore evidence, with fake webhook only."""
import base64
import datetime as dt
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

import managed_webhook as managed


class ReceivingRestoreReview(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        archive = self.root / 'archive'; archive.mkdir()
        def private(name, value):
            path = self.root / name
            path.write_bytes(value)
            path.chmod(0o600)
            return str(path)
        self.private = private
        registry = private('registry', b'{"version":1,"bots":{}}')
        guard = private('guard', b'{"version":1,"restore_review":false}')
        self.config = {'bot_id': '42', 'endpoint': 'https://example.invalid/webhook', 'allowed_updates': ['message'],
                       'token_file': private('token', b'42:fake'),
                       'secret_file': private('secret', base64.urlsafe_b64encode(b'a' * 32).rstrip(b'=')),
                       'registry': registry, 'lock': registry + '.lock', 'restore_guard': guard,
                       'archive_namespace': str(uuid4()), 'archive_root': str(archive)}
        self.calls = []
        def fake(token, method, params):
            self.calls.append(method)
            return {'id': 42, 'is_bot': True} if method == 'getMe' else True
        self.fake = fake
        managed.apply(self.config, fake)
        self.snapshot = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=1)).isoformat()
        self.digest = 'a' * 64
        managed._write(guard, {'version': 2, 'restore_review': True, 'snapshot_at': self.snapshot, 'manifest_sha256': self.digest})

    def evidence(self, *, journal_changes=None):
        now = dt.datetime.now(dt.timezone.utc).isoformat()
        journal = {'version': 1, 'manifest_sha256': self.digest, 'source': 'independent synthetic journal',
                   'covers_since': self.snapshot, 'covers_through': now, 'attempts': []}
        journal.update(journal_changes or {})
        data = json.dumps(journal).encode()
        journal_path = self.private('journal', data)
        evidence = {'version': 1, 'actor': 'synthetic operator', 'reason': 'verified fake history',
                    'scope': 'all fake bots through current instant', 'stopped_evidence': 'synthetic process stopped',
                    'absence_evidence': 'independent synthetic record confirms no later attempts',
                    'journal_path': journal_path, 'journal_sha256': hashlib.sha256(data).hexdigest()}
        return self.private('evidence', json.dumps(evidence).encode())

    def test_review_still_requires_new_confirmed_application(self):
        with self.assertRaises(managed.GuardError): managed.apply(self.config, self.fake)
        with self.assertRaises(managed.GuardError): managed.review_restore(self.config, self.evidence(journal_changes={'manifest_sha256': 'b' * 64}))
        reviewed = managed.review_restore(self.config, self.evidence())
        self.assertEqual(reviewed['state'], 'awaiting_apply')
        self.assertTrue(Path(self.config['restore_guard'] + '.reviews').is_file())
        with self.assertRaises(managed.GuardError):
            with managed.receive_guard(self.config): pass
        before = len(self.calls)
        def fail(token, method, params):
            self.calls.append(method)
            if method == 'getMe': return {'id': 42, 'is_bot': True}
            raise OSError('fake response lost')
        with self.assertRaises(OSError): managed.apply(self.config, fail)
        self.assertEqual(self.calls[before:], ['getMe', 'setWebhook'])
        with self.assertRaises(managed.GuardError):
            with managed.receive_guard(self.config): pass
        with self.assertRaises(managed.GuardError): managed.apply(self.config, self.fake)
        result = managed.apply(self.config, self.fake, owner_stopped=True)
        self.assertTrue(result['late_risk'])
        self.assertFalse(json.loads(Path(self.config['restore_guard']).read_text())['restore_review'])
        with managed.receive_guard(self.config): pass
        changed = {**self.config, 'endpoint': 'https://different.invalid/webhook'}
        with self.assertRaises(managed.GuardError): managed.apply(changed, self.fake)

    def test_review_rejects_uncovered_stale_or_unreconciled_history(self):
        stale = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=1)).isoformat()
        with self.assertRaises(managed.GuardError): managed.review_restore(self.config, self.evidence(journal_changes={'covers_through': stale}))
        now = dt.datetime.now(dt.timezone.utc).isoformat()
        unknown = {'bot_id': '42', 'attempt_id': str(uuid4()), 'parameter_hash': 'b' * 64,
                   'result': 'confirmed', 'late_risk': False, 'at': now}
        with self.assertRaises(managed.GuardError): managed.review_restore(self.config, self.evidence(journal_changes={'attempts': [unknown]}))
        with self.assertRaises(managed.GuardError):
            managed.review_restore(self.config, self.evidence(journal_changes={'attempts': [{**unknown, 'result': 'pending'}]}))
        with self.assertRaises(managed.GuardError):
            managed.review_restore(self.config, self.evidence(journal_changes={'attempts': [{**unknown, 'late_risk': True}]}))
        self.assertEqual(json.loads(Path(self.config['restore_guard']).read_text())['version'], 2)

    def test_awaiting_apply_requires_bound_review_configuration_and_registry(self):
        managed.review_restore(self.config, self.evidence())
        audit_path = Path(self.config['restore_guard'] + '.reviews')
        original = audit_path.read_bytes()
        before = len(self.calls)
        changed = {**self.config, 'endpoint': 'https://different.invalid/webhook'}
        with self.assertRaises(managed.GuardError): managed.apply(changed, self.fake)
        self.assertEqual(len(self.calls), before)
        audit = json.loads(original)
        audit['reviews'][0]['journal']['source'] = 'tampered source'
        managed._write(audit_path, audit)
        with self.assertRaises(managed.GuardError): managed.apply(self.config, self.fake)
        self.assertEqual(len(self.calls), before)
        audit_path.write_bytes(original)
        registry_path = Path(self.config['registry'])
        registry = json.loads(registry_path.read_bytes())
        registry['bots']['42']['attempt_id'] = str(uuid4())
        managed._write(registry_path, registry)
        with self.assertRaises(managed.GuardError): managed.apply(self.config, self.fake)
        self.assertEqual(len(self.calls), before)
        with self.assertRaises(managed.GuardError):
            with managed.receive_guard(self.config): pass

    def test_operator_cli_review_does_not_call_network(self):
        import contextlib
        import io
        import runpy
        from unittest.mock import patch
        script = Path(__file__).resolve().parents[1] / 'telegram-collector' / 'telegram-webhook'
        namespace = runpy.run_path(str(script), run_name='synthetic_cli')
        config_path = self.private('config', json.dumps(self.config).encode())
        evidence = self.evidence()
        output = io.StringIO()
        args = ['telegram-webhook', 'review-restore', '--config', config_path, '--evidence-file', evidence]
        with patch('sys.argv', args), patch.object(namespace['main'].__globals__['managed_webhook'], 'review_restore',
                                                  return_value={'state': 'awaiting_apply', 'review_id': str(uuid4())}) as review, \
                patch.object(namespace['main'].__globals__['collector'].Telegram, 'api', side_effect=AssertionError('no network')), \
                contextlib.redirect_stdout(output):
            self.assertEqual(namespace['main'](), 0)
            review.assert_called_once()
            self.assertIn('awaiting_apply', output.getvalue())
        with patch('sys.argv', ['telegram-webhook', 'review-restore', '--config', config_path]), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(namespace['main'](), 1)
        with patch('sys.argv', ['telegram-webhook', 'status', '--config', config_path]), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(namespace['main'](), 0)
        with patch('sys.argv', ['telegram-webhook', 'status', '--config', config_path, '--owner-stopped']), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(namespace['main'](), 1)
        with patch('sys.argv', ['telegram-webhook', 'apply', '--config', config_path]), \
                patch.object(namespace['main'].__globals__['managed_webhook'], 'apply', return_value={'state': 'confirmed'}), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(namespace['main'](), 0)

    def test_evidence_and_journal_corruption_fail_closed(self):
        evidence_path = self.evidence()
        evidence = json.loads(Path(evidence_path).read_text())
        for field, value in [('reason', ''), ('scope', ''), ('journal_path', 'relative'), ('journal_sha256', 'bad')]:
            data = {**evidence, field: value}
            managed._write(evidence_path, data)
            with self.subTest(field=field), self.assertRaises(managed.GuardError): managed.review_restore(self.config, evidence_path)
        managed._write(evidence_path, evidence)
        Path(evidence['journal_path']).write_bytes(b'tampered')
        with self.assertRaises(managed.GuardError): managed.review_restore(self.config, evidence_path)
        for raw in (b'{bad', b'{"version":1,"version":1}'):
            Path(evidence['journal_path']).write_bytes(raw)
            evidence['journal_sha256'] = hashlib.sha256(raw).hexdigest()
            managed._write(evidence_path, evidence)
            with self.assertRaises(managed.GuardError): managed.review_restore(self.config, evidence_path)
        self.assertEqual(json.loads(Path(self.config['restore_guard']).read_text())['version'], 2)

    def test_review_refuses_pending_registry_and_old_v1_guard(self):
        registry_path = Path(self.config['registry'])
        registry = json.loads(registry_path.read_text())
        registry['bots']['42']['result'] = 'pending'
        registry['bots']['42']['applied_at'] = None
        managed._write(registry_path, registry)
        with self.assertRaises(managed.GuardError): managed.review_restore(self.config, self.evidence())
        managed._write(self.config['restore_guard'], {'version': 1, 'restore_review': True})
        with self.assertRaises(managed.GuardError): managed.review_restore(self.config, self.evidence())
        self.assertTrue(json.loads(Path(self.config['restore_guard']).read_text())['restore_review'])

    def test_apply_fences_changed_review_id_registry_and_guard(self):
        from unittest.mock import patch
        managed.review_restore(self.config, self.evidence())
        guard_path = Path(self.config['restore_guard'])
        guard = json.loads(guard_path.read_text())
        managed._write(guard_path, {**guard, 'review_id': str(uuid4())})
        with self.assertRaises(managed.GuardError): managed.apply(self.config, self.fake)
        managed._write(guard_path, guard)
        before = len(self.calls)
        def change_guard(token, method, params):
            self.calls.append(method)
            if method == 'getMe': return {'id': 42, 'is_bot': True}
            managed._write(guard_path, {'version': 1, 'restore_review': True})
            return True
        with self.assertRaises(managed.GuardError): managed.apply(self.config, change_guard)
        self.assertEqual(self.calls[before:], ['getMe', 'setWebhook'])
        self.assertTrue(json.loads(guard_path.read_text())['restore_review'])

    def test_cli_api_normalizes_webhook_parameters(self):
        import runpy
        from unittest.mock import patch
        script = Path(__file__).resolve().parents[1] / 'telegram-collector' / 'telegram-webhook'
        namespace = runpy.run_path(str(script), run_name='synthetic_cli_api')
        class FakeTelegram:
            def __init__(self, token): self.token = token
            def api(self, method, payload): return self.token, method, payload
        with patch.object(namespace['api'].__globals__['collector'], 'Telegram', FakeTelegram):
            token, method, payload = namespace['api']('fake', 'setWebhook', {'allowed_updates': ['message'], 'drop_pending_updates': False})
            self.assertEqual((token, method), ('fake', 'setWebhook'))
            self.assertEqual(payload, {'allowed_updates': '["message"]', 'drop_pending_updates': 'false'})

    def test_crash_after_confirmed_before_guard_update_stays_blocked(self):
        from unittest.mock import patch
        managed.review_restore(self.config, self.evidence())
        real_write = managed._write
        def fail_guard(path, value):
            if str(path) == self.config['restore_guard'] and value.get('restore_review') is False:
                raise OSError('synthetic failed guard sync')
            return real_write(path, value)
        with patch.object(managed, '_write', side_effect=fail_guard):
            with self.assertRaises(OSError): managed.apply(self.config, self.fake)
        self.assertEqual(json.loads(Path(self.config['restore_guard']).read_text())['version'], 3)
        self.assertEqual(json.loads(Path(self.config['registry']).read_text())['bots']['42']['result'], 'confirmed')
        with self.assertRaises(managed.GuardError):
            with managed.receive_guard(self.config): pass
        self.assertEqual(managed.apply(self.config, self.fake)['state'], 'confirmed')
        with managed.receive_guard(self.config): pass

    def test_corrupt_existing_review_audit_blocks_reconciliation(self):
        audit = Path(self.config['restore_guard'] + '.reviews')
        managed._write(audit, {'version': 1, 'reviews': 'not-a-list'})
        with self.assertRaises(managed.GuardError): managed.review_restore(self.config, self.evidence())
        self.assertEqual(json.loads(Path(self.config['restore_guard']).read_text())['version'], 2)
