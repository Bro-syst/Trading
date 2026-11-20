import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path
from zoneinfo import ZoneInfo

HOME = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HOME))
import collector
import relations
import analysis


class FakeTelegram:
    def download(self, file_id, target):
        collector.atomic_bytes(target, b'fake pdf')


class Flow(unittest.TestCase):
    def test_message_reply_file_edit_and_analysis(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'archive'
            worker = collector.Collector(root, ZoneInfo('Europe/Podgorica'), FakeTelegram())
            worker.start_worker()
            def event(uid, msg, kind='message'):
                return {'update_id': uid, kind: dict({'date': 1795095000, 'chat': {'id': -123, 'title': 'Тест'}}, **msg)}
            parent = event(1, {'message_id': 10, 'text': 'Исходное предложение'})
            answer = event(2, {'message_id': 11, 'text': 'Комментарий', 'reply_to_message': {'message_id': 10}})
            attachment = event(3, {'message_id': 12, 'caption': 'Файл', 'reply_to_message': {'message_id': 10}, 'document': {'file_id': 'f1', 'file_name': 'счёт.pdf', 'file_size': 8}})
            for e in (answer, parent, attachment):
                worker.accept(e)
            worker.queue.join()
            relations.rebuild(root)
            self.assertEqual(collector.file_problems(root), [])
            parent_view = (root / '_представления' / 'чат--123' / 'сообщение-10.md').read_text()
            self.assertIn('Ответы:', parent_view)
            self.assertIn('сообщение 12', parent_view)
            archive, warnings = analysis.snapshot(root, ZoneInfo('Europe/Podgorica'))
            self.assertFalse(warnings)
            record = archive[(-123, 10)]
            self.assertEqual(len(record['context_members']), 3)
            db = analysis.Ledger(Path(tmp) / 'analysis.sqlite')
            try:
                token = db.claim((-123, 10), record['fingerprint'], 'test', members=record['context_members'])
                db.finish((-123, 10), token, record['fingerprint'], 'analyzed', 'Тестовый результат')
                edit = event(4, {'message_id': 10, 'text': 'Исправленное предложение', 'edit_date': 1795095300}, 'edited_message')
                worker.accept(edit)
                worker.queue.join()
                archive, _ = analysis.snapshot(root, ZoneInfo('Europe/Podgorica'))
                self.assertEqual(db.status((-123, 10), archive[(-123, 10)]['fingerprint'])['status'], 'changed')
                self.assertEqual(len(db.history((-123, 10))), 2)
            finally:
                db.close()

if __name__ == '__main__':
    unittest.main()
