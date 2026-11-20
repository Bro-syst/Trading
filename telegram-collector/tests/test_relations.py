import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

spec = importlib.util.spec_from_file_location('relations', Path(__file__).resolve().parents[1] / 'relations.py')
r = importlib.util.module_from_spec(spec)
spec.loader.exec_module(r)


class RelationsTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / '_события').mkdir()

    def event(self, uid, msg, kind='message'):
        raw = {'received_at': '2026-11-20T12:00:00+00:00', 'update': {'update_id': uid, kind: msg}}
        (self.root / '_события' / f'{uid}.json').write_text(json.dumps(raw), encoding='utf-8')

    def message(self, number, text='', chat=-123, **extra):
        return {'message_id': number, 'date': 1795095000, 'chat': {'id': chat, 'title': 'Проверка'},
                'text': text, **extra}

    def view(self, chat, number):
        return (self.root / '_представления' / f'чат-{chat}' / f'сообщение-{number}.md').read_text()

    def test_reply_arrives_before_parent(self):
        self.event(1, self.message(3, 'ответ', reply_to_message={'message_id': 2}))
        r.rebuild(self.root)
        self.assertIn('сообщение 2 — не найдено в архиве', self.view(-123, 3))
        self.event(2, self.message(2, 'основание'))
        r.rebuild(self.root)
        self.assertIn('чат -123, сообщение 2', self.view(-123, 3))
        self.assertIn('Ответы:', self.view(-123, 2))
        self.assertIn('чат -123, сообщение 3', self.view(-123, 2))
        self.assertEqual(len(list((self.root / '_события').glob('*.json'))), 2)

    def test_external_reply_and_channel_origin(self):
        self.event(1, self.message(10, 'пост', chat=-100))
        self.event(2, self.message(20, 'автопересылка', chat=-200, is_automatic_forward=True,
                                   forward_origin={'type': 'channel', 'chat': {'id': -100}, 'message_id': 10}))
        self.event(3, self.message(21, 'внешний ответ', chat=-200,
                                   external_reply={'chat': {'id': -100}, 'message_id': 10}))
        self.event(4, self.message(22, 'нет чата', chat=-200, external_reply={'message_id': 10}))
        r.rebuild(self.root)
        self.assertIn('автоматическая пересылка из канала', self.view(-200, 20))
        self.assertIn('Полученные пересылки:', self.view(-100, 10))
        self.assertIn('внешний ответ:', self.view(-200, 21))
        self.assertIn('чат или идентификатор сообщения недоступен', self.view(-200, 22))
        self.assertNotIn('чат -200, сообщение 10', self.view(-200, 22))

    def test_album_scope_no_inferred_links(self):
        self.event(1, self.message(1, 'подпись', media_group_id='abc'))
        self.event(2, self.message(2, '', media_group_id='abc'))
        self.event(3, self.message(3, 'просто рядом'))
        self.event(4, self.message(4, 'другой чат', chat=-999, media_group_id='abc'))
        r.rebuild(self.root)
        self.assertIn('чат -123, сообщение 2', self.view(-123, 1))
        self.assertNotIn('чат -999, сообщение 4', self.view(-123, 1))
        self.assertIn('полнота альбома не подтверждена', self.view(-123, 1))
        self.assertIn('Явных связей в полученных данных нет', self.view(-123, 3))

    def test_only_edit_then_original_and_versions(self):
        self.event(20, self.message(1, 'правка', edit_date=1795095100), 'edited_message')
        r.rebuild(self.root)
        self.assertIn('Первоначальная версия не получена', self.view(-123, 1))
        self.event(19, self.message(1, 'старый текст'))
        r.rebuild(self.root)
        text = self.view(-123, 1)
        self.assertNotIn('Первоначальная версия не получена', text)
        self.assertIn('> правка', text)
        self.assertIn('первоначальное сообщение, событие 19', text)
        self.assertIn('изменение, событие 20', text)

    def test_links_point_to_existing_files_with_unicode(self):
        self.event(1, self.message(1, 'текст'))
        md = self.root / '2026-11-19' / 'чат--123' / 'сообщение-1' / 'сообщение.md'
        md.parent.mkdir(parents=True)
        md.write_text('оригинал', encoding='utf-8')
        md.with_suffix('.json').write_text(json.dumps({'update_id': 1}), encoding='utf-8')
        result = r.rebuild(self.root)
        self.assertEqual(result['messages'], 1)
        view = self.view(-123, 1)
        self.assertIn('%D1%81', view)
        self.assertIn('запись и вложения', view)
        self.assertTrue((self.root / '_представления' / 'README.md').exists())

    def test_malformed_event_does_not_destroy_other_views(self):
        self.event(1, self.message(1, 'хорошее сообщение'))
        (self.root / '_события' / '2.json').write_text('{', encoding='utf-8')
        result = r.rebuild(self.root)
        self.assertEqual(result['malformed'], ['2.json'])
        self.assertIn('хорошее сообщение', self.view(-123, 1))
        self.assertIn('2.json', (self.root / '_представления' / 'README.md').read_text())


if __name__ == '__main__':
    unittest.main()
