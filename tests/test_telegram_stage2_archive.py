"""Read-only diagnostics use temporary archives, fake events and no Telegram."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from uuid import UUID, uuid4, uuid5
from zoneinfo import ZoneInfo

from starlette.datastructures import QueryParams

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'telegram-collector'))
import collector
import platform_pg_telegram_archive as archive


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.store = self.root / 'archive'
        self.store.mkdir()
        self.namespace = str(uuid4())
        self.registry_path = self.root / 'registry.json'
        self.entry = {'archive_namespace': self.namespace, 'root': str(self.store), 'label': 'Fake archive', 'role': 'active'}
        self.configure([self.entry])
        self.env = patch.dict(os.environ, {'TRADING_TELEGRAM_ARCHIVE_REGISTRY': str(self.registry_path)})
        self.env.start()
        self.addCleanup(self.env.stop)

    def configure(self, entries):
        self.registry_path.write_text(json.dumps({'version': 1, 'archives': entries}))
        self.registry_path.chmod(0o600)

    def event(self, uid, chat_id, title):
        return {'update_id': uid, 'message': {'message_id': uid, 'chat': {'id': chat_id, 'title': title, 'type': 'group'}, 'date': 1790000000}}

    def run_identity(self):
        identity = {'archive_namespace': self.namespace, 'bot_id': '42', 'run_id': str(uuid4())}
        state = self.store / '_состояние'
        collector.save_json(state / 'collector-identity.json', {'archive_namespace': self.namespace, 'bot_id': '42'})
        collector.save_json(state / 'подтверждённые-запуски' / (identity['run_id'] + '.json'),
                            {**identity, 'confirmed_at': '2026-11-23T12:00:00+00:00', 'evidence': 'collector_get_me'})
        return identity

    def test_old_and_confirmed_provenance_big_ids_and_status(self):
        writer = collector.Collector(self.store, ZoneInfo('UTC'), object())
        writer.accept(self.event(1, -9007199254740993, 'Old'))
        writer.identity = self.run_identity()
        writer.accept(self.event(2, -9007199254740993, 'New'))
        writer.accept(self.event(3, -2, 'Other'))
        items = archive.registry()
        page = archive.candidates(items, '42', QueryParams('limit=1'))
        self.assertEqual(len(page['items']), 1)
        self.assertIsNotNone(page['next_cursor'])
        first = page['items'][0]
        self.assertEqual(first['telegram_chat_id'], '-9007199254740993')
        self.assertEqual(first['binding_id'], str(uuid5(UUID(self.namespace), 'chat:-9007199254740993')))
        self.assertEqual(first['provenance']['identity'], 'confirmed')
        self.assertEqual(first['bot_id'], '42')
        self.assertEqual(first['state'], 'unbound')
        self.assertFalse(first['source'])
        second = archive.candidates(items, '42', QueryParams({'limit': '1', 'cursor': page['next_cursor']}))
        self.assertEqual(second['items'][0]['telegram_chat_id'], '-2')
        writer.accept(self.event(4, -3, 'Later'))
        with self.assertRaisesRegex(ValueError, 'invalid_cursor'):
            archive.candidates(items, '42', QueryParams({'limit': '1', 'cursor': page['next_cursor']}))
        mismatch = archive.candidates(items, '43', QueryParams())['items'][0]
        self.assertEqual(mismatch['provenance']['identity'], 'mismatch')
        self.assertIsNone(mismatch['bot_id'])
        status = archive.collector_status(items, '42')
        self.assertEqual(status['identity'], 'confirmed')
        self.assertEqual(status['webhook'], 'unknown')
        self.assertEqual(status['receiving'], 'observed')
        self.assertFalse(status['history_complete'])
        self.assertEqual(archive.archives(items, '42')['items'][0]['bot_id'], '42')

    def test_later_unknown_event_does_not_erase_confirmed_observation(self):
        identity = self.run_identity()
        confirmed = self.event(1, -1, 'confirmed')
        unknown = self.event(2, -1, 'new-title')
        events = self.store / '_события'
        collector.save_json(events / '1.json', {'received_at': '2026-11-23T10:00:00+00:00',
                                                'collector_identity': identity, 'update': confirmed})
        collector.save_json(events / '2.json', {'received_at': '2026-11-23T11:00:00+00:00', 'update': unknown})
        item = archive.candidates(archive.registry(), '42', QueryParams())['items'][0]
        self.assertEqual(item['telegram_title'], 'new-title')
        self.assertEqual(item['provenance']['observation_id'], str(uuid5(UUID(self.namespace), 'version:1')))
        status = archive.collector_status(archive.registry(), '42')
        self.assertEqual(status['last_observed_at'], '2026-11-23T10:00:00+00:00')

    def test_unknown_history_and_conflict_are_not_bound(self):
        writer = collector.Collector(self.store, ZoneInfo('UTC'), object())
        writer.accept(self.event(5, -11, 'Old'))
        writer.accept(self.event(5, -12, 'Alternative'))
        rows = archive.candidates(archive.registry(), '42', QueryParams())['items']
        self.assertEqual({row['telegram_chat_id'] for row in rows}, {'-11', '-12'})
        for row in rows:
            self.assertEqual(row['state'], 'conflict')
            self.assertEqual(row['provenance']['identity'], 'unknown')
            self.assertIsNone(row['bot_id'])
            self.assertIsNone(row['internal_chat_id'])
            self.assertEqual(row['send_capability'], 'unknown')

    def test_separate_archive_copy_preserves_namespace_and_does_not_invent_later_history(self):
        import shutil
        writer = collector.Collector(self.store, ZoneInfo('UTC'), object())
        writer.accept(self.event(1, -11, 'old'))
        writer.identity = self.run_identity()
        writer.accept(self.event(2, -12, 'confirmed'))
        copied = self.root / 'restored-archive'
        shutil.copytree(self.store, copied)
        writer.accept(self.event(3, -13, 'after-copy'))
        self.configure([{**self.entry, 'root': str(copied)}])
        rows = archive.candidates(archive.registry(), '42', QueryParams())['items']
        by_id = {row['telegram_chat_id']: row for row in rows}
        self.assertEqual(set(by_id), {'-11', '-12'})
        self.assertEqual(by_id['-11']['provenance']['identity'], 'unknown')
        self.assertEqual(by_id['-12']['provenance']['identity'], 'confirmed')
        self.assertEqual(by_id['-12']['binding_id'], str(uuid5(UUID(self.namespace), 'chat:-12')))
        self.assertFalse(archive.collector_status(archive.registry(), '42')['history_complete'])

    def test_latest_title_uses_observation_time_not_update_number(self):
        events = self.store / '_события'
        collector.save_json(events / '100.json', {'received_at': '2026-11-23T11:00:00+00:00',
                                                  'update': self.event(100, -1, 'Earlier')})
        collector.save_json(events / '1.json', {'received_at': '2026-11-23T12:00:00+00:00',
                                                'update': self.event(1, -1, 'Later')})
        row = archive.candidates(archive.registry(), None, QueryParams())['items'][0]
        self.assertEqual(row['telegram_title'], 'Later')
        self.assertEqual(row['last_seen_at'], '2026-11-23T12:00:00+00:00')

    def test_missing_corrupt_unsafe_and_duplicate_roots_fail_closed(self):
        missing = {**self.entry, 'root': str(self.root / 'missing')}
        self.configure([missing])
        items = archive.registry()
        self.assertEqual(archive.archives(items, None)['items'][0]['access'], 'unavailable')
        with self.assertRaises(archive.ArchiveError):
            archive.candidates(items, None, QueryParams())
        self.configure([self.entry, {**self.entry, 'archive_namespace': str(uuid4()), 'role': 'historical'}])
        with self.assertRaises(archive.ArchiveError):
            archive.registry()
        self.configure([self.entry])
        events = self.store / '_события'
        events.mkdir()
        (events / '1.json').write_text('{bad')
        with self.assertRaises(archive.ArchiveError):
            archive.candidates(archive.registry(), None, QueryParams())

    def test_registry_rejects_ambiguous_identity_and_unsafe_files(self):
        other_root = self.root / 'other'
        other_root.mkdir()
        for entries in ([self.entry, {**self.entry, 'archive_namespace': str(uuid4()), 'root': str(other_root)}],
                        [{**self.entry, 'archive_namespace': 'bad'}],
                        [{**self.entry, 'root': 'relative'}],
                        [{**self.entry, 'role': 'bogus'}],
                        [{**self.entry, 'label': ''}],
                        [{**self.entry, 'extra': 'bad'}]):
            with self.subTest(entries=entries):
                self.configure(entries)
                with self.assertRaises(archive.ArchiveError):
                    archive.registry()
        self.configure([self.entry])
        self.registry_path.chmod(0o644)
        with self.assertRaises(archive.ArchiveError):
            archive.registry()
        self.registry_path.chmod(0o600)
        self.registry_path.write_text('{"version":1,"version":1,"archives":[]}')
        with self.assertRaises(archive.ArchiveError):
            archive.registry()

    def test_corrupt_observations_never_become_empty_or_confirmed(self):
        events = self.store / '_события'
        events.mkdir()
        path = events / '1.json'
        bad_events = [
            {'update': []}, {'update': {'update_id': True}},
            {'update': {'update_id': 2}},
            {'update': {'update_id': 1, 'message': {'chat': {'id': 0}, 'message_id': 1}}},
            {'update': {'update_id': 1, 'message': {'chat': {'id': -1}, 'message_id': True}}},
        ]
        for event in bad_events:
            with self.subTest(event=event):
                path.write_text(json.dumps(event))
                with self.assertRaises(archive.ArchiveError):
                    archive.candidates(archive.registry(), None, QueryParams())
        identity = self.run_identity()
        event = {'received_at': 'not-an-instant', 'collector_identity': identity, 'update': self.event(1, -1, 'valid')}
        path.write_text(json.dumps(event))
        row = archive.candidates(archive.registry(), '42', QueryParams())['items'][0]
        self.assertEqual(row['provenance']['identity'], 'confirmed')
        self.assertIsNone(row['last_seen_at'])
        self.assertEqual(archive.collector_status(archive.registry(), '42')['receiving'], 'unknown')
        run = self.store / '_состояние' / 'подтверждённые-запуски' / (identity['run_id'] + '.json')
        run.write_text('{broken')
        row = archive.candidates(archive.registry(), '42', QueryParams())['items'][0]
        self.assertEqual(row['provenance']['identity'], 'unknown')
        self.assertIsNone(row['bot_id'])
        (events / '1.json').unlink()
        (events / '1.json').symlink_to(self.registry_path)
        with self.assertRaises(archive.ArchiveError):
            archive.candidates(archive.registry(), None, QueryParams())

    def test_oversized_event_and_corrupt_conflict_fail_closed(self):
        writer = collector.Collector(self.store, ZoneInfo('UTC'), object())
        first = self.event(1, -1, 'first')
        writer.accept(first)
        writer.accept(self.event(1, -1, 'changed'))
        proof = next((self.store / '_состояние' / 'конфликты').glob('*.json'))
        value = json.loads(proof.read_bytes())
        value['incoming_sha256'] = '0' * 64
        proof.write_text(json.dumps(value))
        with self.assertRaises(archive.ArchiveError):
            archive.candidates(archive.registry(), None, QueryParams())
        proof.unlink()
        (self.store / '_события' / '1.json').write_bytes(b' ' * (archive.MAX_EVENT + 1))
        with self.assertRaises(archive.ArchiveError):
            archive.candidates(archive.registry(), None, QueryParams())

    def test_strict_query_and_filter(self):
        writer = collector.Collector(self.store, ZoneInfo('UTC'), object())
        writer.accept(self.event(1, -1, 'one'))
        self.assertEqual(len(archive.candidates(archive.registry(), None, QueryParams('q=one'))['items']), 1)
        self.assertEqual(archive.candidates(archive.registry(), None, QueryParams('internal_chat_id=1'))['items'], [])
        for query in ('unexpected=1', 'limit=101', 'limit=1&limit=2', 'state=bad', 'cursor=bad'):
            with self.subTest(query=query), self.assertRaises(ValueError):
                archive.candidates(archive.registry(), None, QueryParams(query))

    def test_local_guard_reports_confirmed_pending_restore_and_unknown(self):
        import base64
        import managed_webhook as managed
        def private(name, value):
            path = self.root / name
            path.write_bytes(value)
            path.chmod(0o600)
            return str(path)
        secret = base64.urlsafe_b64encode(b'a' * 32).rstrip(b'=')
        registry = private('webhook-registry', b'{"version":1,"bots":{}}')
        guard = private('restore-guard', b'{"version":1,"restore_review":false}')
        config = {'bot_id': '42', 'endpoint': 'https://example.invalid/telegram', 'allowed_updates': ['message'],
                  'token_file': private('bot-token', b'fake:token'), 'secret_file': private('secret', secret),
                  'registry': registry, 'lock': registry + '.lock', 'restore_guard': guard,
                  'archive_namespace': self.namespace, 'archive_root': str(self.store)}
        config_path = private('config', json.dumps(config).encode())
        with patch.dict(os.environ, {'TRADING_TELEGRAM_COLLECTOR_CONFIG': config_path}):
            items = archive.registry()
            unknown = ('unknown', {'state': 'unknown', 'restrictions': [], 'checked_at': None})
            self.assertEqual(archive.receiving_guard(items, '42'), unknown)
            def fake(_, method, __):
                return {'id': 42, 'is_bot': True} if method == 'getMe' else True
            managed.apply(config, fake)
            self.assertEqual(archive.receiving_guard(items, '42'), ('configured', unknown[1]))
            with patch.object(archive, '_owner_active', return_value=True):
                _, current = archive.receiving_guard(items, '42')
                self.assertEqual(current['state'], 'clear')
                self.assertTrue(current['checked_at'])
            marker = self.store / '.collector-managed.json'
            marker_data = marker.read_bytes()
            marker.write_text('{bad')
            self.assertEqual(archive.receiving_guard(items, '42'), unknown)
            marker.write_bytes(marker_data)
            before = Path(registry).read_bytes()
            self.assertEqual(archive.receiving_guard(items, None)[0], 'configured')
            self.assertEqual(Path(registry).read_bytes(), before)
            Path(guard).write_text('{"version":1,"restore_review":true}')
            webhook, result = archive.receiving_guard(items, None)
            self.assertEqual(webhook, 'unknown')
            self.assertEqual(result['restrictions'], [{'reason': 'restore_review', 'scope': 'instance'}])
            with patch.object(archive, '_owner_active', return_value=True):
                _, checked = archive.receiving_guard(items, None)
                self.assertEqual(checked['state'], 'restricted')
                self.assertTrue(checked['checked_at'])
            _, result = archive.receiving_guard([], None)
            self.assertEqual(result, {'state': 'unknown', 'restrictions': [{'reason': 'restore_review', 'scope': 'instance'}], 'checked_at': None})
            Path(guard).write_text('{"version":1,"restore_review":false}')
            changed = base64.urlsafe_b64encode(b'b' * 32).rstrip(b'=')
            Path(config['secret_file']).write_bytes(changed)
            _, result = archive.receiving_guard(items, '42')
            self.assertEqual(result['restrictions'], [{'reason': 'webhook_unconfirmed', 'scope': 'instance'}])
            Path(config['secret_file']).write_bytes(secret)
            def fail(_, method, __):
                if method == 'getMe':
                    return {'id': 42, 'is_bot': True}
                raise OSError('unknown response')
            with self.assertRaises(OSError):
                managed.apply(config, fail)
            _, result = archive.receiving_guard(items, '42')
            self.assertEqual(result['restrictions'], [{'reason': 'webhook_unconfirmed', 'scope': 'instance'}])
            self.assertEqual(result['state'], 'unknown')
            Path(guard).write_text('{"version":1,"restore_review":true}')
            _, result = archive.receiving_guard(items, '42')
            self.assertEqual(result['restrictions'], [{'reason': 'restore_review', 'scope': 'instance'},
                                                      {'reason': 'webhook_unconfirmed', 'scope': 'instance'}])
            Path(guard).write_text('{bad')
            _, result = archive.receiving_guard(items, '42')
            self.assertEqual(result, {'state': 'unknown', 'restrictions': [{'reason': 'webhook_unconfirmed', 'scope': 'instance'}], 'checked_at': None})
            Path(guard).write_text('{"version":1,"restore_review":true}')
            Path(registry).write_text('{invalid')
            _, result = archive.receiving_guard(items, '42')
            self.assertEqual(result, {'state': 'unknown', 'restrictions': [{'reason': 'restore_review', 'scope': 'instance'}], 'checked_at': None})
            Path(config_path).unlink()
            self.assertEqual(archive.receiving_guard(items, '42'), unknown)
