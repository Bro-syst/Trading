"""Вложения: сохранение в папку, выдача, безопасность путей, действия ОС, экспорт."""
import hashlib
import http.client
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import quote

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import attachments  # noqa: E402
import server  # noqa: E402
import store  # noqa: E402

JSON_HEADERS = {'Content-Type': 'application/json', 'X-Requested-With': 'market-base'}
PDF = b'%PDF-1.4\n% synthetic\n'


class NamesAndPaths(unittest.TestCase):
    def test_names_are_flat_and_safe_for_windows_and_macos(self):
        self.assertEqual(attachments.clean_name('../../etc/passwd'), 'passwd')
        self.assertEqual(attachments.clean_name('C:\\Users\\x\\счёт: №1?.pdf'), 'счёт_ №1_.pdf')
        self.assertEqual(attachments.clean_name('con.txt'), '_con.txt')
        self.assertEqual(attachments.clean_name('   '), 'файл')
        self.assertEqual(attachments.folder_name('ООО «Ромашка» / филиал'), 'ООО «Ромашка» _ филиал')
        self.assertTrue(attachments.clean_name('a' * 300 + '.pdf').endswith('.pdf'))
        self.assertLessEqual(len(attachments.clean_name('a' * 300 + '.pdf')), 120)

    def test_resolve_refuses_paths_outside_the_files_folder(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(attachments.resolve(folder, 'a/b.pdf'), (Path(folder).resolve() / 'a' / 'b.pdf'))
            for bad in ('../x', 'a/../../x', '/etc/passwd'):
                with self.assertRaises(attachments.FileError):
                    attachments.resolve(folder, bad)

    def test_save_upload_never_overwrites(self):
        with tempfile.TemporaryDirectory() as folder:
            first = attachments.save_upload(folder, 'ООО А', '2026-11-23', 'счёт.pdf', PDF)
            second = attachments.save_upload(folder, 'ООО А', '2026-11-23', 'счёт.pdf', PDF + b'x')
            self.assertEqual(first[0], 'ООО А/2026-11-23_счёт.pdf')
            self.assertEqual(second[0], 'ООО А/2026-11-23_счёт (2).pdf')
            self.assertEqual((Path(folder) / first[0]).read_bytes(), PDF)
            self.assertEqual(first[4], hashlib.sha256(PDF).hexdigest())
            with self.assertRaises(attachments.FileError):
                attachments.save_upload(folder, 'А', '2026-11-23', 'x.pdf', b'')

    def test_only_documents_and_images_are_opened_by_the_program(self):
        with mock.patch.object(attachments.subprocess, 'run') as run:
            for name in ('evil.exe', 'run.bat', 'x.js', 'link.lnk', 'app.command', 'script.sh', 'noext', 'x.pdf.exe'):
                result = attachments.open_file('/tmp/' + name)
                self.assertFalse(result['ok'], name)
            self.assertFalse(run.called)  # опасные типы вообще не доходят до системной команды
            run.return_value = mock.Mock(returncode=0, stderr=b'')
            with mock.patch.object(attachments.sys, 'platform', 'darwin'):
                self.assertTrue(attachments.open_file('/tmp/Счёт.PDF')['ok'])
            self.assertTrue(run.called)

    def test_direction_marks_and_reserved_folder_names_are_neutralised(self):
        self.assertEqual(attachments.clean_name('счёт\u202efdp.exe'), 'счётfdp.exe')
        self.assertNotIn('\u202e', attachments.folder_name('ООО\u202e Х'))
        self.assertEqual(attachments.folder_name('CON'), '_CON')
        self.assertEqual(attachments.folder_name('nul'), '_nul')

    def test_clipboard_and_folder_commands_get_only_the_file_path(self):
        calls = []
        with mock.patch.object(attachments.subprocess, 'run', side_effect=lambda cmd, **kw: calls.append((cmd, kw)) or mock.Mock(returncode=0, stderr=b'')):
            with mock.patch.object(attachments.sys, 'platform', 'darwin'):
                result = attachments.copy_to_clipboard('/tmp/a b/файл "x".pdf')
                attachments.reveal('/tmp/a.pdf')
        self.assertTrue(result['ok'])
        command = calls[0][0]
        self.assertEqual(command[0], 'osascript')
        self.assertEqual(command[-1], '/tmp/a b/файл "x".pdf')  # путь передаётся аргументом, а не вставляется в скрипт
        self.assertNotIn('файл', ' '.join(command[:-1]))
        self.assertEqual(calls[1][0], ['open', '-R', '/tmp/a.pdf'])


class FilesApi(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        cls.db = Path(cls.folder.name) / 'market.db'
        cls.files = Path(cls.folder.name) / 'files'
        store.init_db(cls.db, ROOT / 'catalog.json', None)
        cls.server = server.make_server(cls.db, '127.0.0.1', 0, cls.files)
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.folder.cleanup()

    def call(self, method, path, body=None, headers=None, raw=None):
        connection = http.client.HTTPConnection('127.0.0.1', self.port, timeout=10)
        base = dict(JSON_HEADERS) if method != 'GET' else {}
        base.update(headers or {})
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        connection.request(method, path, body=data, headers=base)
        response = connection.getresponse()
        payload = response.read()
        result = (response.status, dict(response.getheaders()), payload)
        connection.close()
        return result

    def json(self, *args, **kwargs):
        status, _, payload = self.call(*args, **kwargs)
        return status, json.loads(payload) if payload else None

    def test_upload_download_actions_and_export(self):
        status, offer = self.json('POST', '/api/offers', {'date': '2026-11-23', 'chat_name': 'Чат', 'company_name': 'ООО Файлы', 'vat': 'Без НДС'})
        self.assertEqual(status, 201)
        upload = lambda name, data, **kw: self.call('POST', f"/api/offers/{offer['id']}/files", raw=data,
                                                      headers={'Content-Type': 'application/octet-stream', 'X-File-Name': quote(name), **kw})
        status, _, payload = upload('Счёт №5.pdf', PDF)
        stored = json.loads(payload)
        self.assertEqual((status, stored['name'], stored['mime'], stored['size'], stored['present']), (201, 'Счёт №5.pdf', 'application/pdf', len(PDF), True))
        self.assertEqual((self.files / 'ООО Файлы' / '2026-11-23_Счёт №5.pdf').read_bytes(), PDF)
        # Имя с попыткой выйти из папки сохраняется как простое имя.
        status, _, payload = upload('../../escape.pdf', PDF)
        self.assertEqual((status, json.loads(payload)['name']), (201, 'escape.pdf'))
        self.assertFalse((Path(self.folder.name) / 'escape.pdf').exists())
        # Без защитного заголовка, пустой файл и слишком большой файл отклоняются.
        self.assertEqual(upload('a.pdf', PDF, **{'X-Requested-With': ''})[0], 403)
        self.assertEqual(upload('a.pdf', b'')[0], 400)
        self.assertEqual(self.call('POST', f"/api/offers/{offer['id']}/files", raw=b'0', headers={'Content-Type': 'application/octet-stream', 'X-File-Name': 'a', 'Content-Length': str(attachments.MAX_FILE + 1)})[0], 413)
        # Карточка показывает файлы, выдача — вложением (PDF можно смотреть в браузере, остальное только скачать).
        status, card = self.json('GET', f"/api/offers/{offer['id']}")
        self.assertEqual([f['name'] for f in card['files']], ['Счёт №5.pdf', 'escape.pdf'])
        file_id = stored['id']
        status, headers, body = self.call('GET', f'/api/files/{file_id}/download')
        self.assertEqual((status, body, headers['Content-Type']), (200, PDF, 'application/octet-stream'))
        self.assertIn('attachment', headers['Content-Disposition'])
        status, headers, _ = self.call('GET', f'/api/files/{file_id}/download?inline=1')
        self.assertEqual((headers['Content-Type'], headers['Content-Security-Policy'].startswith('sandbox')), ('application/pdf', True))
        self.assertEqual(self.call('GET', '/api/files/9999/download')[0], 404)
        # Действия операционной системы вызываются только по номеру файла из базы.
        with mock.patch.object(attachments, 'copy_to_clipboard', return_value={'ok': True, 'message': 'готово'}) as copy:
            self.assertEqual(self.json('POST', f'/api/files/{file_id}/copy', {})[1]['ok'], True)
            self.assertEqual(Path(copy.call_args[0][0]).name, '2026-11-23_Счёт №5.pdf')
        with mock.patch.object(attachments, 'reveal', return_value={'ok': True, 'message': ''}) as reveal:
            self.json('POST', f'/api/files/{file_id}/reveal', {})
            self.assertTrue(reveal.called)
        # Экспорт содержит сведения о файлах, но не сами файлы; отвязанный файл остаётся на диске.
        exported = self.json('GET', '/api/export.json')[1]
        item = next(o for o in exported['offers'] if o['uid'] == card['uid'])
        self.assertEqual(sorted(f['path'] for f in item['files']), ['ООО Файлы/2026-11-23_escape.pdf', 'ООО Файлы/2026-11-23_Счёт №5.pdf'])
        self.assertEqual(self.json('POST', f'/api/files/{file_id}/remove', {})[0], 200)
        self.assertEqual([f['name'] for f in self.json('GET', f"/api/offers/{offer['id']}")[1]['files']], ['escape.pdf'])
        self.assertTrue((self.files / 'ООО Файлы' / '2026-11-23_Счёт №5.pdf').exists())
        self.assertEqual(self.json('POST', f'/api/files/{file_id}/copy', {})[0], 404)
        status, headers, csv_bytes = self.call('GET', '/api/export.csv')
        self.assertIn('escape.pdf', csv_bytes.decode('utf-8-sig'))

    def test_missing_file_on_disk_is_reported_not_crashing(self):
        status, offer = self.json('POST', '/api/offers', {'date': '2026-11-23', 'chat_name': 'Чат', 'company_name': 'ООО Потерянный'})
        status, _, payload = self.call('POST', f"/api/offers/{offer['id']}/files", raw=PDF, headers={'Content-Type': 'application/octet-stream', 'X-File-Name': 'a.pdf'})
        stored = json.loads(payload)
        (self.files / 'ООО Потерянный' / '2026-11-23_a.pdf').unlink()
        self.assertFalse(self.json('GET', f"/api/offers/{offer['id']}")[1]['files'][0]['present'])
        self.assertEqual(self.call('GET', f"/api/files/{stored['id']}/download")[0], 404)
        self.assertEqual(self.json('POST', f"/api/files/{stored['id']}/reveal", {})[0], 404)


if __name__ == '__main__':
    unittest.main()
