"""Консольная точка входа market.py: запуск, справочники, пробное и настоящее добавление, вложения, остановка."""
import json
import os
import socket
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PDF = b'%PDF-1.4\n% synthetic\n'


def free_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


class CliTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        cls.home = Path(cls.folder.name)
        cls.port = free_port()
        cls.env = {**os.environ, 'MARKET_RUNTIME_DIR': str(cls.home), 'PYTHONIOENCODING': 'utf-8'}
        cls.env.pop('MARKET_URL', None)

    @classmethod
    def tearDownClass(cls):
        cls.run_cli('down', check=False)
        cls.folder.cleanup()

    @classmethod
    def run_cli(cls, *args, stdin=None, check=True):
        result = subprocess.run([sys.executable, str(ROOT / 'market.py'), *args], input=stdin, capture_output=True, text=True, encoding='utf-8',
                                env=cls.env, cwd=str(ROOT), timeout=60)
        if check and result.returncode:
            raise AssertionError(f'{args}: {result.stderr}')
        return result

    def json(self, *args, **kwargs):
        return json.loads(self.run_cli(*args, **kwargs).stdout)

    def test_agent_flow(self):
        up = self.json('up', '--port', str(self.port), '--db', str(self.home / 'm.db'), '--files', str(self.home / 'files'))
        self.assertEqual((up['running'], up['started'], up['offers']), (True, True, 26))
        self.assertFalse(self.json('up')['started'])  # повторный запуск идемпотентен
        status = self.json('status')
        self.assertEqual((status['running'], status['offers']), (True, 26))

        context = self.json('context')
        self.assertIn('НДС 22%', context['vat_values'])
        self.assertIn('Работы и прочие услуги', [g['name'] for g in context['groups']])
        self.assertIn('rates', context['offer_json'])
        chats_before = len(context['chats'])

        card = {'date': '2026-11-23', 'chat_name': 'Чат агента', 'chat_platform': 'whatsapp', 'company_name': 'ООО Агентская', 'inn': '7705926523',
                'groups': ['строительные работы'], 'rates': [{'percent': 12, 'delivery': 'день в день'}], 'vat': 'с НДС 22',
                'raw_text': 'ООО Агентская 12% день в день'}
        preview = self.json('add', '--dry-run', stdin=json.dumps(card))
        self.assertIsNone(preview['id'])
        self.assertEqual(preview['client_text'].splitlines()[:3], ['ООО Агентская — ИНН 7705926523', 'НДС: 22%', 'Цена: 12%'])
        self.assertEqual(preview['groups'], ['Работы и прочие услуги'])
        self.assertEqual(len(self.json('context')['chats']), chats_before)  # пробный режим не создал чат

        created = self.json('add', stdin=json.dumps(card))
        self.assertIsNotNone(created['id'])
        found = self.json('search', '-q', 'строительные работы')
        self.assertIn(created['id'], [o['id'] for o in found['items']])

        document = self.home / 'счёт.pdf'
        document.write_bytes(PDF)
        attached = self.json('attach', str(created['id']), str(document))
        self.assertEqual(attached['attached'][0]['name'], 'счёт.pdf')
        self.assertTrue((self.home / 'files' / 'ООО Агентская' / '2026-11-23_счёт.pdf').exists())
        self.assertEqual(self.json('search', '-q', 'агентская')['items'][0]['files'], ['счёт.pdf'])
        self.assertIn('2026-11-24', self.json('day', str(created['id']), '2026-11-24')['days'])
        exported = self.json('export', str(self.home / 'export.json'))
        self.assertEqual(exported['offers'], 27)

        bad = self.run_cli('add', stdin=json.dumps({**card, 'vat': '4,5% НДС'}), check=False)
        self.assertEqual(bad.returncode, 1)
        self.assertIn('НДС', json.loads(bad.stderr)['error'])
        broken = self.run_cli('add', stdin='{oops', check=False)
        self.assertEqual(broken.returncode, 1)

        stopped = self.json('down')
        self.assertFalse(stopped['running'])
        # После остановки запись об адресе удалена, поэтому проверяем тестовый порт явно (по умолчанию команда смотрит на 8765).
        self.assertFalse(self.json('--url', f'http://127.0.0.1:{self.port}', 'status')['running'])

    def test_about_and_prompt_work_without_a_server(self):
        env = {**self.env, 'MARKET_URL': f'http://127.0.0.1:{free_port()}'}
        about = json.loads(subprocess.run([sys.executable, str(ROOT / 'market.py'), 'about'], capture_output=True, text=True, encoding='utf-8', env=env).stdout)
        self.assertEqual((about['running'], about['entry']), (False, 'AGENTS.md'))
        self.assertIn('python3 market.py up', about['text'])
        prompt = subprocess.run([sys.executable, str(ROOT / 'market.py'), 'prompt'], capture_output=True, text=True, encoding='utf-8', env=env).stdout
        self.assertIn('Промпт агента', prompt)
        for command in ('market.py up', 'add --dry-run', 'attach', 'supersedes_id'):
            self.assertIn(command, prompt)
        launch = subprocess.run([sys.executable, str(ROOT / 'market.py'), 'prompt', '--launch'], capture_output=True, text=True, encoding='utf-8', env=env).stdout
        self.assertNotIn('{PROJECT_DIR}', launch)
        self.assertIn(str(ROOT), launch)
        for part in ('AGENTS.md', 'market.py up', 'market.py context', 'add --dry-run', 'attach', 'supersedes_id', 'Готов, присылайте'):
            self.assertIn(part, launch)


class ImportTest(unittest.TestCase):
    """Перенос данных на другой компьютер: чистая база без начальных записей и загрузка файла экспорта агентом."""

    def test_empty_base_is_filled_from_an_export_file(self):
        sys.path.insert(0, str(ROOT))
        import store
        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder)
            source = home / 'source.db'
            store.init_db(source, ROOT / 'catalog.json', ROOT / 'seed.json')
            export = home / 'export.json'
            export.write_text(json.dumps(store.export_all(store.connect(source)), ensure_ascii=False), encoding='utf-8')
            port = free_port()
            env = {**os.environ, 'MARKET_RUNTIME_DIR': str(home), 'PYTHONIOENCODING': 'utf-8'}
            env.pop('MARKET_URL', None)

            def cli(*args, check=True):
                result = subprocess.run([sys.executable, str(ROOT / 'market.py'), *args], capture_output=True, text=True, encoding='utf-8',
                                        env=env, cwd=str(ROOT), timeout=120)
                if check and result.returncode:
                    raise AssertionError(f'{args}: {result.stderr}')
                return result

            try:
                up = json.loads(cli('up', '--port', str(port), '--db', str(home / 'target.db'), '--files', str(home / 'files'), '--no-seed').stdout)
                self.assertEqual(up['offers'], 0)  # база пустая: начальные записи не загружены
                preview = json.loads(cli('import', str(export)).stdout)
                self.assertEqual((preview['applied'], preview['created']['offers'], preview['in_database_now']['offers']), (False, 26, 0))
                self.assertIn('--apply', preview['hint'])
                done = json.loads(cli('import', str(export), '--apply').stdout)
                self.assertEqual((done['applied'], done['created']['offers'], done['in_database_now']['offers']), (True, 26, 26))
                again = json.loads(cli('import', str(export), '--apply').stdout)  # повторная загрузка ничего не дублирует
                self.assertEqual((again['created']['offers'], again['existing']['offers'], again['in_database_now']['offers']), (0, 26, 26))
                found = json.loads(cli('search', '-q', 'строй-потенциал').stdout)
                self.assertTrue(found['total'] >= 1)
                missing = cli('import', str(home / 'нет-такого.json'), check=False)
                self.assertEqual(missing.returncode, 1)
                self.assertIn('Не удалось прочитать файл экспорта', missing.stderr)
            finally:
                cli('down', check=False)


if __name__ == '__main__':
    unittest.main()
