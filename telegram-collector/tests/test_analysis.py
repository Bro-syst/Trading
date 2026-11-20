import contextlib
import datetime as dt
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest
from zoneinfo import ZoneInfo

spec = importlib.util.spec_from_file_location('analysis', Path(__file__).resolve().parents[1] / 'analysis.py')
a = importlib.util.module_from_spec(spec)
spec.loader.exec_module(a)


class AnalysisTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / 'archive'
        self.db = Path(self.tmp.name) / 'ledger' / 'analysis.sqlite'
        self.zone = ZoneInfo('Europe/Podgorica')
        self.ledger = a.Ledger(self.db)
        self.addCleanup(self.ledger.close)

    def event(self, uid, mid, *, chat=-10, date=1795095000, received='2026-11-19T13:30:00+00:00', kind='message', **extra):
        folder = self.root / '_события'
        folder.mkdir(parents=True, exist_ok=True)
        message = {'message_id': mid, 'date': date, 'chat': {'id': chat, 'title': 'Источник'}, 'text': 'исходный текст', **extra}
        update = {'update_id': uid, kind: message}
        (folder / f'{uid}.json').write_text(json.dumps({'received_at': received, 'update': update}, ensure_ascii=False), encoding='utf-8')

    def view(self, key=(-10, 1)):
        records, warnings = a.snapshot(self.root, self.zone)
        self.assertEqual(warnings, [])
        return records[key]

    def call_cli(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = a.main(['--data', str(self.root), '--db', str(self.db), *args])
        self.assertEqual(code, 0)
        return json.loads(out.getvalue())

    def test_state_and_claim_conflict_with_history(self):
        self.event(1, 1)
        before = self.view()
        self.assertEqual(self.ledger.status((-10, 1), before['fingerprint'])['status'], 'new')
        token = self.ledger.claim((-10, 1), before['fingerprint'], 'agent-a')
        second = a.Ledger(self.db)
        self.addCleanup(second.close)
        with self.assertRaisesRegex(ValueError, 'уже в работе'):
            second.claim((-10, 1), before['fingerprint'], 'agent-b')
        with self.assertRaisesRegex(ValueError, 'принадлежит'):
            second.finish((-10, 1), 'bad', before['fingerprint'], 'analyzed', 'result')
        self.ledger.finish((-10, 1), token, before['fingerprint'], 'analyzed', 'Готово')
        self.assertEqual(self.ledger.status((-10, 1), before['fingerprint'])['status'], 'analyzed')
        self.assertEqual([h['action'] for h in self.ledger.history((-10, 1))], ['claim', 'analyzed'])

    def test_late_reply_and_edit_reopen_without_erasing_decision(self):
        self.event(1, 1)
        before = self.view()
        token = self.ledger.claim((-10, 1), before['fingerprint'], 'agent')
        self.ledger.finish((-10, 1), token, before['fingerprint'], 'analyzed', 'старый результат')
        self.event(2, 2, date=1795181400, received='2026-11-20T13:30:00+00:00', reply_to_message={'message_id': 1})
        after = self.view()
        self.assertIn((-10, 2), after['context_members'])
        status = self.ledger.status((-10, 1), after['fingerprint'])
        self.assertEqual(status['status'], 'changed')
        self.assertEqual(status['last_decision']['note'], 'старый результат')
        token = self.ledger.claim((-10, 1), after['fingerprint'], 'agent')
        self.event(3, 1, kind='edited_message', received='2026-11-20T13:32:00+00:00', text='изменено')
        updated = self.view()
        with self.assertRaisesRegex(ValueError, 'Контекст изменился'):
            self.ledger.finish((-10, 1), token, updated['fingerprint'], 'analyzed', 'проверено')
        self.ledger.release((-10, 1), token)
        self.assertEqual(self.ledger.status((-10, 1), updated['fingerprint'])['status'], 'changed')

    def test_file_status_and_bytes_change_fingerprint(self):
        self.event(1, 1, document={'file_id': 'abc'})
        missing = self.view()
        status_dir = self.root / '_состояние' / 'файлы'
        status_dir.mkdir(parents=True)
        (status_dir / '1.json').write_text(json.dumps({'state': 'error'}))
        failed = self.view()
        self.assertNotEqual(missing['fingerprint'], failed['fingerprint'])
        path = Path(failed['folder']) / 'вложения'
        path.mkdir(parents=True)
        (path / 'счёт.pdf').write_bytes(b'abc')
        (status_dir / '1.json').write_text(json.dumps({'state': 'saved', 'path': 'счёт.pdf', 'sha256': 'x', 'expected_size': 3}))
        saved = self.view()
        self.assertNotEqual(failed['fingerprint'], saved['fingerprint'])
        (path / 'счёт.pdf').write_bytes(b'xyz')
        self.assertNotEqual(saved['fingerprint'], self.view()['fingerprint'])

    def test_album_reply_and_missing_reference(self):
        self.event(1, 1, media_group_id='abc')
        self.event(2, 2, media_group_id='abc')
        self.event(3, 3, external_reply={'chat': {'id': -20}, 'message_id': 17})
        self.assertEqual(self.view()['context_members'], [(-10, 1), (-10, 2)])
        self.assertEqual(self.view((-10, 3))['unavailable_references'], [(-20, 17)])
        self.event(4, 17, chat=-20)
        self.assertIn((-20, 17), self.view((-10, 3))['context_members'])

    def test_arbitrary_day_and_received_date_filters(self):
        self.event(1, 1)
        self.event(2, 2, date=1795181400, received='2026-11-20T13:30:00+00:00', reply_to_message={'message_id': 1})
        self.event(3, 3, date=1795267800, received='2026-11-21T13:30:00+00:00')
        first = self.call_cli('list', '--from-date', '2026-11-19', '--to-date', '2026-11-19')
        self.assertEqual([x['message_id'] for x in first['items']], [1])
        late = self.call_cli('list', '--received-from', '2026-11-20', '--received-to', '2026-11-20')
        self.assertEqual([x['message_id'] for x in late['items']], [1, 2])
        third = self.call_cli('list', '--from-date', '2026-11-21', '--to-date', '2026-11-21')
        self.assertEqual([x['message_id'] for x in third['items']], [3])
        self.assertIn('Неизвестна', first['coverage'])

    def test_late_original_does_not_override_edited_message(self):
        self.event(1, 1, kind='edited_message', received='2026-11-20T13:30:00+00:00', edit_date=1795181400, text='edited')
        self.event(2, 1, received='2026-11-20T13:31:00+00:00', text='original')
        self.assertEqual(self.view()['text'], 'edited')
        self.assertEqual(self.view()['latest_update_id'], 1)

    def test_reply_chat_id_is_respected(self):
        self.event(1, 1, chat=-10, reply_to_message={'message_id': 2, 'chat': {'id': -20}})
        self.event(2, 2, chat=-10)
        self.event(3, 2, chat=-20)
        context = self.view()['context_members']
        self.assertIn((-20, 2), context)
        self.assertNotIn((-10, 2), context)

    def test_claim_locks_and_finishes_entire_explicit_context(self):
        self.event(1, 1)
        self.event(2, 2, reply_to_message={'message_id': 1})
        listed = self.call_cli('show', '--chat=-10', '--message=1')['item']
        token = self.call_cli('claim', '--chat=-10', '--message=1', '--owner=agent', '--fingerprint=' + listed['fingerprint'])['token']
        reply = self.call_cli('show', '--chat=-10', '--message=2')['item']
        self.assertEqual(reply['status'], 'in_progress')
        with self.assertRaisesRegex(ValueError, 'уже в работе'):
            self.call_cli('claim', '--chat=-10', '--message=2', '--owner=other', '--fingerprint=' + reply['fingerprint'])
        self.call_cli('finish', '--chat=-10', '--message=1', '--token=' + token, '--status=analyzed', '--note=готово')
        self.assertEqual(self.call_cli('show', '--chat=-10', '--message=2')['item']['status'], 'analyzed')

    def test_pending_media_blocks_completed_and_allows_review(self):
        self.event(1, 1, document={'file_id': 'abc'})
        before = self.call_cli('show', '--chat=-10', '--message=1')['item']
        self.assertEqual(before['file_status']['state'], 'pending')
        self.assertEqual(before['problems'][0]['state'], 'pending')
        token = self.call_cli('claim', '--chat=-10', '--message=1', '--owner=agent', '--fingerprint=' + before['fingerprint'])['token']
        with self.assertRaisesRegex(ValueError, 'Контекст неполон'):
            self.call_cli('finish', '--chat=-10', '--message=1', '--token=' + token, '--status=analyzed', '--note=готово')
        self.call_cli('finish', '--chat=-10', '--message=1', '--token=' + token, '--status=needs_review', '--note=файл ещё не загружен')
        self.assertEqual(self.call_cli('show', '--chat=-10', '--message=1')['item']['status'], 'needs_review')

    def test_saved_status_with_missing_or_changed_file_blocks_context(self):
        import hashlib
        self.event(1, 1, document={'file_id': 'abc'})
        self.event(2, 2, reply_to_message={'message_id': 1})
        item = self.view()
        file_path = Path(item['folder']) / 'вложения' / 'счёт.pdf'
        file_path.parent.mkdir(parents=True)
        file_path.write_bytes(b'good')
        status_dir = self.root / '_состояние' / 'файлы'
        status_dir.mkdir(parents=True)
        (status_dir / '1.json').write_text(json.dumps({'state': 'saved', 'path': str(file_path.relative_to(self.root.resolve())), 'sha256': hashlib.sha256(b'good').hexdigest(), 'expected_size': 4}))
        clean = self.call_cli('show', '--chat=-10', '--message=2')['item']
        self.assertEqual(clean['problems'], [])
        token = self.call_cli('claim', '--chat=-10', '--message=2', '--owner=agent', '--fingerprint=' + clean['fingerprint'])['token']
        self.call_cli('finish', '--chat=-10', '--message=2', '--token=' + token, '--status=analyzed', '--note=сверено')
        file_path.write_bytes(b'evil')
        broken = self.call_cli('show', '--chat=-10', '--message=2')['item']
        self.assertEqual(broken['status'], 'changed')
        self.assertEqual(broken['problems'][0]['state'], 'corrupt')
        token = self.call_cli('claim', '--chat=-10', '--message=2', '--owner=agent', '--fingerprint=' + broken['fingerprint'])['token']
        with self.assertRaisesRegex(ValueError, 'Контекст неполон'):
            self.call_cli('finish', '--chat=-10', '--message=2', '--token=' + token, '--status=analyzed', '--note=готово')
        file_path.unlink()
        gone = self.view()
        self.assertEqual(gone['file_status']['state'], 'corrupt')
        self.assertIn('отсутствует', gone['file_status']['reason'])

    def test_missing_original_blocks_analyzed(self):
        self.event(1, 1, reply_to_message={'message_id': 999})
        item = self.call_cli('show', '--chat=-10', '--message=1')['item']
        self.assertEqual(item['problems'][0]['type'], 'missing_parent')
        token = self.call_cli('claim', '--chat=-10', '--message=1', '--owner=agent', '--fingerprint=' + item['fingerprint'])['token']
        with self.assertRaisesRegex(ValueError, 'Контекст неполон'):
            self.call_cli('finish', '--chat=-10', '--message=1', '--token=' + token, '--status=analyzed', '--note=готово')
        self.call_cli('finish', '--chat=-10', '--message=1', '--token=' + token, '--status=skipped', '--note=оригинал недоступен')

    def test_claim_cli_rejects_changed_context(self):
        self.event(1, 1)
        listed = self.call_cli('list')['items'][0]
        token = self.call_cli('claim', '--chat=-10', '--message=1', '--owner=agent', '--fingerprint=' + listed['fingerprint'])['token']
        self.event(2, 1, kind='edited_message', text='new')
        with self.assertRaisesRegex(ValueError, 'Контекст изменился'):
            self.call_cli('finish', '--chat=-10', '--message=1', '--token=' + token, '--status=analyzed', '--note=готово')

    def test_corrupt_event_fails_closed_for_claim(self):
        self.event(1, 1)
        listed = self.call_cli('list')['items'][0]
        (self.root / '_события' / '2.json').write_text('{bad')
        with self.assertRaisesRegex(ValueError, 'нечитаемые'):
            self.call_cli('claim', '--chat=-10', '--message=1', '--owner=agent', '--fingerprint=' + listed['fingerprint'])

if __name__ == '__main__':
    unittest.main()
