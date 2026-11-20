import importlib.util
import json
from pathlib import Path
import tempfile
import sys
import threading
import unittest
import urllib.error
import urllib.request
from zoneinfo import ZoneInfo
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
spec = importlib.util.spec_from_file_location('collector', Path(__file__).resolve().parents[1] / 'collector.py')
c = importlib.util.module_from_spec(spec)
spec.loader.exec_module(c)


class FakeTelegram:
    def __init__(self):
        self.fail = False
        self.calls = 0

    def download(self, file_id, target):
        self.calls += 1
        if self.fail:
            raise RuntimeError('offline')
        c.atomic_bytes(target, b'original bytes')


def event(uid=1, kind='message', text='условия'):
    return {'update_id': uid, kind: {'message_id': 42, 'date': 1795095000,
            'chat': {'id': -123, 'title': 'Источник'}, 'from': {'id': 9, 'first_name': 'Иван'},
            'caption': text, 'document': {'file_id': 'one', 'file_name': '../счёт.pdf', 'file_size': 14}}}


class Tests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.tg = FakeTelegram()
        self.collector = c.Collector(self.temp.name, ZoneInfo('Europe/Podgorica'), self.tg)
        self.collector.start_worker()

    def folder(self):
        return next(Path(self.temp.name).glob('20*/чат-*/сообщение-*'))

    def test_original_repeat_and_edit(self):
        self.collector.accept(event())
        self.collector.queue.join()
        folder = self.folder()
        original = (folder / 'сообщение.md').read_text()
        self.assertIn('условия', original)
        self.assertIn('Источник', original)
        self.assertIn('../счёт.pdf', original)
        files = list((folder / 'вложения').iterdir())
        self.assertEqual(len(files), 1)
        self.assertEqual(files[0].read_bytes(), b'original bytes')
        self.collector.accept(event())
        self.collector.queue.join()
        self.assertEqual(self.tg.calls, 1)
        edited = event(2, 'edited_message', 'новые условия')
        edited['edited_message']['edit_date'] = 1795095100
        self.collector.accept(edited)
        self.collector.queue.join()
        self.assertEqual((folder / 'сообщение.md').read_text(), original)
        self.assertIn('новые условия', (folder / 'изменение-2.md').read_text())
        self.assertEqual(json.loads((folder / 'сообщение.json').read_text()), event())

    def test_failed_download_and_retry(self):
        self.tg.fail = True
        self.collector.accept(event())
        self.collector.queue.join()
        folder = self.folder()
        self.assertIn('не сохранено', (folder / 'сообщение.md').read_text())
        self.tg.fail = False
        self.assertEqual(self.collector.retry(), 0)
        self.assertIn('сохранено', (folder / 'сообщение.md').read_text())
        self.assertTrue(list((folder / 'вложения').iterdir()))

    def test_http_auth_and_recovery(self):
        server = ThreadingHTTPServer(('127.0.0.1', 0), c.make_handler(self.collector, 'secret'))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        url = f'http://127.0.0.1:{server.server_port}/telegram'
        body = json.dumps(event()).encode()
        with self.assertRaises(urllib.error.HTTPError) as err:
            urllib.request.urlopen(urllib.request.Request(url, data=body))
        self.assertEqual(err.exception.code, 403)
        err.exception.close()
        self.assertFalse(list(Path(self.temp.name).glob('_события/*')))
        req = urllib.request.Request(url, data=body, headers={'X-Telegram-Bot-Api-Secret-Token': 'secret'})
        with urllib.request.urlopen(req) as resp:
            self.assertEqual(resp.status, 200)
        self.collector.queue.join()
        self.assertTrue((self.folder() / 'сообщение.md').exists())
        (self.folder() / 'сообщение.md').unlink()
        self.collector.retry()
        self.assertTrue((self.folder() / 'сообщение.md').exists())

    def test_slow_download_does_not_block_accept(self):
        started = threading.Event()
        release = threading.Event()
        def slow(file_id, target):
            started.set()
            if not release.wait(3):
                raise RuntimeError('test timed out')
            c.atomic_bytes(target, b'file')
        self.tg.download = slow
        self.addCleanup(release.set)
        self.collector.accept(event())
        self.assertTrue(started.wait(1))
        second = event(2)
        second['message']['message_id'] = 43
        self.collector.accept(second)
        self.assertTrue((Path(self.temp.name) / '_события' / '2.json').exists())
        release.set()
        self.collector.queue.join()

    def test_file_state_corruption_and_retry_reporting(self):
        self.tg.fail = True
        self.collector.accept(event())
        self.collector.queue.join()
        self.assertEqual(c.file_problems(self.temp.name)[0]['state'], 'error')
        self.tg.fail = False
        self.collector.retry()
        self.assertEqual(c.file_problems(self.temp.name), [])
        path = next((self.folder() / 'вложения').iterdir())
        path.write_bytes(b'corrupted data')
        self.collector.retry()
        problem = c.file_problems(self.temp.name)[0]
        self.assertEqual(problem['state'], 'corrupt')
        self.assertEqual(path.read_bytes(), b'corrupted data')
        self.collector.retry()
        self.assertEqual(c.file_problems(self.temp.name)[0]['state'], 'corrupt')

    def test_malformed_file_state_is_reported(self):
        state = Path(self.temp.name) / '_состояние' / 'файлы' / '21.json'
        c.save_json(state, {})
        problem = c.file_problems(self.temp.name)[0]
        self.assertEqual(problem['update_id'], '21')
        self.assertEqual(problem['state'], 'error')

    def test_unprocessed_event_is_pending(self):
        root = Path(self.temp.name)
        c.save_json(root / '_события' / '99.json', {'update': event(99), 'received_at': '2026-11-20T00:00:00+00:00'})
        self.assertEqual(c.file_problems(root)[0]['state'], 'pending')

    def test_saved_file_deletion_detected_without_retry(self):
        self.collector.accept(event())
        self.collector.queue.join()
        path = next((self.folder() / 'вложения').iterdir())
        path.unlink()
        self.assertEqual(c.file_problems(self.temp.name)[0]['state'], 'missing')

    def test_unknown_media_and_hidden_link(self):
        e = event()
        del e['message']['document']
        e['message']['paid_media'] = {'star_count': 1}
        e['message']['caption_entities'] = [{'type': 'text_link', 'url': 'https://example.com'}]
        self.collector.accept(e)
        self.collector.queue.join()
        text = (self.folder() / 'сообщение.md').read_text()
        self.assertIn('неподдерживаемый тип', text)
        self.assertIn('https://example.com', text)
        self.assertEqual(c.file_problems(self.temp.name)[0]['state'], 'unsupported')

    def test_long_filename(self):
        e = event()
        e['message']['document']['file_name'] = 'я' * 200 + '.pdf'
        self.collector.accept(e)
        self.collector.queue.join()
        files = list((self.folder() / 'вложения').iterdir())
        self.assertEqual(len(files), 1)
        self.assertTrue(files[0].name.endswith('.pdf'))
        self.assertLessEqual(len(files[0].name.encode()), 200)

    def test_plain_text_and_unsupported_update(self):
        e = event()
        del e['message']['document']
        e['message']['text'] = 'только текст'
        self.collector.accept(e)
        self.collector.queue.join()
        self.assertIn('только текст', (self.folder() / 'сообщение.md').read_text())
        self.collector.accept({'update_id': 3, 'other': {}})
        self.collector.queue.join()
        self.assertTrue((Path(self.temp.name) / '_события' / '3.json').exists())

if __name__ == '__main__':
    unittest.main()
