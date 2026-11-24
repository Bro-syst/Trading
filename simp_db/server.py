#!/usr/bin/env python3
"""«База рынка»: локальный HTTP-сервер и JSON API. Только стандартная библиотека Python 3.9+.

Запуск:  python server.py            (откроет http://127.0.0.1:8765)
Проверка: python server.py --check   (создаёт временную базу, выполняет миграции, завершает работу)
"""
import argparse
import csv
import io
import json
import os
import re
import sqlite3
import sys
import tempfile
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlsplit

import attachments
import store

ROOT = Path(__file__).resolve().parent
WEB = ROOT / 'web'
STATIC = {'/': ('index.html', 'text/html; charset=utf-8'), '/app.js': ('app.js', 'text/javascript; charset=utf-8'),
          '/style.css': ('style.css', 'text/css; charset=utf-8'), '/guide': ('guide.html', 'text/html; charset=utf-8'),
          '/guide.css': ('guide.css', 'text/css; charset=utf-8'), '/guide.js': ('guide.js', 'text/javascript; charset=utf-8')}
MAX_BODY = 1_000_000
MAX_IMPORT = 20_000_000
CSP = "default-src 'self'; style-src 'self'; script-src 'self'; img-src 'self' data:; connect-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
CLIENT_HEADER = ('x-requested-with', 'market-base')


class Api:
    """Маршруты API. Каждый запрос работает со своим соединением SQLite."""

    def __init__(self, db_path, files_root):
        self.db_path = db_path
        self.files_root = files_root

    def conn(self):
        return store.connect(self.db_path, self.files_root)

    def file_path(self, file_id):
        """Файл для выдачи: (путь, имя, mime). Путь берётся только из записи в базе и проверяется."""
        conn = self.conn()
        try:
            row = store.get_file(conn, file_id)
            path = attachments.resolve(self.files_root, row['rel_path'])
            if not path.is_file():
                raise store.NotFound('Файл не найден в папке; возможно, его переместили')
            return path, row['name'], row['mime']
        except attachments.FileError as error:
            raise store.NotFound(str(error))
        finally:
            conn.close()

    def upload(self, conn, offer_id, body):
        offer = store.offer_detail(conn, offer_id)
        try:
            rel, name, mime, size, digest = attachments.save_upload(self.files_root, offer['company']['name'], offer['date'], body['name'], body['data'])
        except attachments.FileError as error:
            raise store.ValidationError(str(error))
        return store.add_file(conn, offer_id, name, rel, mime, size, digest)

    def file_action(self, conn, file_id, action):
        row = store.get_file(conn, file_id)
        if action == 'remove':
            return store.remove_file(conn, file_id)
        try:
            path = attachments.resolve(self.files_root, row['rel_path'])
        except attachments.FileError as error:
            raise store.ValidationError(str(error))
        if not path.is_file():
            raise store.NotFound('Файл не найден в папке; возможно, его переместили')
        return {'copy': attachments.copy_to_clipboard, 'reveal': attachments.reveal, 'open': attachments.open_file}[action](path)

    def dispatch(self, method, path, query, body):
        """Возвращает (код, объект | (тип, байты, имя файла))."""
        q = {k: v[-1] for k, v in query.items()}
        conn = self.conn()
        try:
            if path == '/api/health':
                return 200, {'ok': True}
            if path == '/api/meta':
                return 200, {**store.stats(conn), 'files_dir': str(self.files_root), 'project_dir': str(ROOT), 'max_file_mb': attachments.MAX_FILE // (1024 * 1024), 'vat_values': list(store.VAT_VALUES), 'colors': list(store.COLORS), 'statuses': list(store.STATUSES), 'request_types': store.REQUEST_TYPE_LABEL, 'platforms': list(store.PLATFORMS),
                             'export_format': store.EXPORT_FORMAT, 'export_version': store.EXPORT_VERSION}
            if path == '/api/agent-prompt' and method == 'GET':
                if q.get('kind') == 'launch':  # готовый текст для вставки агенту: изучить, запустить, стать оператором
                    return 200, {'text': (ROOT / 'docs' / 'LAUNCH-PROMPT.md').read_text(encoding='utf-8').replace('{PROJECT_DIR}', str(ROOT))}
                text = (ROOT / 'docs' / 'AGENT-FILL-PROMPT.md').read_text(encoding='utf-8')
                return 200, {'text': text + f'\n\n---\nПапка проекта: {ROOT}\nТочка входа: AGENTS.md. Первая команда: cd "{ROOT}" && python3 market.py up\n'}
            if path == '/api/chats':
                if method == 'GET':
                    return 200, {'items': store.list_chats(conn)}
                if method == 'POST':
                    return 201, store.save_chat(conn, body)
            match = re.fullmatch(r'/api/chats/(\d+)', path)
            if match and method == 'PATCH':
                return 200, store.save_chat(conn, body, int(match.group(1)))
            if path == '/api/companies' and method == 'GET':
                return 200, {'items': store.list_companies(conn, q.get('q', ''))}
            match = re.fullmatch(r'/api/companies/(\d+)', path)
            if match and method == 'GET':
                return 200, store.company_detail(conn, int(match.group(1)))
            if match and method == 'PATCH':
                return 200, store.save_company(conn, body, int(match.group(1)))
            if path == '/api/groups':
                if method == 'GET':
                    return 200, {'items': store.list_groups(conn)}
                if method == 'POST':
                    return 201, store.save_group(conn, body)
            match = re.fullmatch(r'/api/groups/(\d+)', path)
            if match and method == 'PATCH':
                return 200, store.save_group(conn, body, int(match.group(1)))
            match = re.fullmatch(r'/api/groups/(\d+)/merge', path)
            if match and method == 'POST':
                if not isinstance(body, dict) or not isinstance(body.get('into_id'), int):
                    raise store.ValidationError('Нужен into_id')
                return 200, store.merge_groups(conn, int(match.group(1)), body['into_id'])
            if path == '/api/offers':
                if method == 'GET':
                    return 200, store.list_offers(conn, q)
                if method == 'POST':
                    body = dict(body) if isinstance(body, dict) else body
                    supersedes = body.pop('supersedes_id', None) if isinstance(body, dict) else None
                    dry = q.get('dry_run') in ('1', 'true')
                    return (200 if dry else 201), store.save_offer(conn, body, supersedes_id=supersedes, dry_run=dry)
            match = re.fullmatch(r'/api/offers/(\d+)', path)
            if match and method == 'GET':
                return 200, store.offer_detail(conn, int(match.group(1)))
            if match and method == 'PATCH':
                return 200, store.save_offer(conn, body, offer_id=int(match.group(1)))
            match = re.fullmatch(r'/api/offers/(\d+)/days', path)
            if match and method == 'POST':
                if not isinstance(body, dict) or not isinstance(body.get('active', True), bool):
                    raise store.ValidationError('Нужны day и active (true или false)')
                return 200, store.set_offer_day(conn, int(match.group(1)), body.get('day'), body.get('active', True))
            if path == '/api/days' and method == 'GET':
                return 200, {'items': store.list_days(conn)}
            if path == '/api/days/mark' and method == 'POST':
                if not isinstance(body, dict) or not isinstance(body.get('active', True), bool):
                    raise store.ValidationError('Нужны offer_ids, day и active')
                return 200, store.mark_days(conn, body.get('offer_ids'), body.get('day'), body.get('active', True))
            if path == '/api/days/carry' and method == 'POST':
                if not isinstance(body, dict):
                    raise store.ValidationError('Нужны from и to')
                return 200, store.carry_day(conn, body.get('from'), body.get('to'), body.get('dry_run', True) is not False)
            match = re.fullmatch(r'/api/offers/(\d+)/files', path)
            if match and method == 'POST':
                return 201, self.upload(conn, int(match.group(1)), body)
            match = re.fullmatch(r'/api/files/(\d+)/(copy|reveal|open|remove)', path)
            if match and method == 'POST':
                return 200, self.file_action(conn, int(match.group(1)), match.group(2))
            if path == '/api/export.json' and method == 'GET':
                data = json.dumps(store.export_all(conn), ensure_ascii=False, indent=1).encode('utf-8')
                return 200, ('application/json; charset=utf-8', data, 'market-base-export.json')
            if path == '/api/export.csv' and method == 'GET':
                return 200, ('text/csv; charset=utf-8', offers_csv(conn, q), 'offers.csv')
            if path == '/api/import' and method == 'POST':
                return 200, store.import_all(conn, body, dry_run=q.get('dry_run', '1') not in ('0', 'false'))
            if path == '/api/backup' and method == 'GET':
                with tempfile.TemporaryDirectory() as folder:
                    target = Path(folder) / 'market.db'
                    store.backup_to(conn, target)
                    return 200, ('application/octet-stream', target.read_bytes(), 'market-backup.db')
            if re.match(r'/api/', path):
                return 404, {'error': 'Маршрут не найден'}
            return 404, {'error': 'Не найдено'}
        except store.ValidationError as error:
            return 400, {'error': str(error)}
        except store.NotFound as error:
            return 404, {'error': str(error)}
        except store.Conflict as error:
            return 409, {'error': str(error)}
        except (TypeError, ValueError, OverflowError, KeyError, AttributeError) as error:
            # Неверная форма данных, которую не поймала проверка: клиент получает ответ, а не оборванное соединение.
            print(f'Неверные данные в запросе {method} {path}: {type(error).__name__}: {error}', file=sys.stderr)
            return 400, {'error': 'Неверные данные в запросе'}
        except Exception as error:  # noqa: BLE001
            print(f'Внутренняя ошибка {method} {path}: {type(error).__name__}: {error}', file=sys.stderr)
            return 500, {'error': 'Внутренняя ошибка; подробности в журнале сервера (market.log)'}
        finally:
            conn.close()


def iter_offers(conn, filters):
    """Все предложения отбора страницами по MAX_LIMIT: выгрузка не обрезается."""
    offset = 0
    while True:
        page = store.list_offers(conn, {**filters, 'limit': store.MAX_LIMIT, 'offset': offset})
        yield from page['items']
        offset += len(page['items'])
        if not page['items'] or offset >= page['total']:
            return


def offers_csv(conn, filters):
    """Плоская таблица отбора для Excel: разделитель «;», UTF-8 с BOM."""
    out = io.StringIO()
    writer = csv.writer(out, delimiter=';', lineterminator='\r\n')
    writer.writerow(['id', 'дата', 'тип запроса', 'чат', 'платформа', 'компания', 'ИНН', 'группы', 'ставки', 'НДС', 'минимальная сумма',
                     'условия приёма оплат', 'светофор', 'статус', 'источник', 'исходный текст', 'примечание', 'текст карточки', 'файлы', 'дни актуальности'])
    for o in iter_offers(conn, filters):
        rates = '; '.join(' | '.join(str(x) for x in (r['percent'] if r['percent'] is not None else '', r['delivery'])) for r in o['rates'])
        writer.writerow([_safe_cell(v) for v in [o['id'], o['date'], store.REQUEST_TYPE_LABEL[o['request_type']], o['chat']['name'], o['chat']['platform'], o['company']['name'], o['company']['inn'],
                         '; '.join(g['name'] for g in o['groups']), rates, o['vat'], o['min_amount'], o['payment_terms'], o['color'], o['status'],
                         o['source_ref'], o['raw_text'], o['note'], o['client_text'], '; '.join(f['name'] for f in o['files']), '; '.join(reversed(o['days']))]])
    return ('﻿' + out.getvalue()).encode('utf-8')


def _safe_cell(value):
    """Защита от формул: текст, начинающийся с = + - @, не должен исполняться в Excel."""
    text = str(value)
    return "'" + text if text[:1] in ('=', '+', '-', '@') and not re.fullmatch(r'-?\d+([.,]\d+)?', text) else text


def make_handler(api, allowed_hosts):
    class Handler(BaseHTTPRequestHandler):
        server_version = 'MarketBase'
        sys_version = ''

        def log_message(self, *args):
            pass

        def reply(self, status, payload, extra=None):
            if isinstance(payload, tuple):
                content_type, data, filename = payload
                headers = {'Content-Disposition': f"attachment; filename*=UTF-8''{filename}"}
            else:
                content_type, data, headers = 'application/json; charset=utf-8', json.dumps(payload, ensure_ascii=False).encode('utf-8'), {}
            self.send_response(status)
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(len(data)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Content-Security-Policy', CSP)
            self.send_header('Referrer-Policy', 'no-referrer')
            for key, value in {**headers, **(extra or {})}.items():
                self.send_header(key, value)
            self.end_headers()
            if self.command != 'HEAD':
                self.wfile.write(data)

        def guard(self):
            host = self.headers.get('Host', '')
            if allowed_hosts is not None and host not in allowed_hosts:
                self.reply(403, {'error': 'Недопустимый заголовок Host'})
                return False
            return True

        def do_GET(self):
            if not self.guard():
                return
            url = urlsplit(self.path)
            if url.path in STATIC:
                name, content_type = STATIC[url.path]
                try:
                    self.send_static(name, content_type)
                except OSError:
                    self.reply(404, {'error': 'Не найдено'})
                return
            match = re.fullmatch(r'/api/files/(\d+)/download', url.path)
            if match:
                self.send_file(int(match.group(1)), 'inline' in parse_qs(url.query))
                return
            self.api('GET', url, None)

        def send_file(self, file_id, inline):
            try:
                path, name, mime = api.file_path(file_id)
            except store.NotFound as error:
                self.reply(404, {'error': str(error)})
                return
            safe = inline and mime in attachments.INLINE_TYPES
            self.send_response(200)
            self.send_header('Content-Type', mime if safe else 'application/octet-stream')
            self.send_header('Content-Length', str(path.stat().st_size))
            self.send_header('Content-Disposition', f"{'inline' if safe else 'attachment'}; filename*=UTF-8''{quote(name)}")
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Content-Security-Policy', 'sandbox')
            self.end_headers()
            with open(path, 'rb') as handle:
                while True:
                    chunk = handle.read(1 << 20)
                    if not chunk:
                        break
                    self.wfile.write(chunk)

        def send_static(self, name, content_type):
            data = (WEB / name).read_bytes()
            self.send_response(200)
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(len(data)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Content-Security-Policy', CSP)
            self.send_header('Referrer-Policy', 'no-referrer')
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self):
            self.mutate('POST')

        def do_PATCH(self):
            self.mutate('PATCH')

        def mutate(self, method):
            if not self.guard():
                return
            url = urlsplit(self.path)
            # Чужой сайт не может отправить такой запрос: нужен собственный заголовок и тот же Origin.
            origin = self.headers.get('Origin')
            if self.headers.get(CLIENT_HEADER[0]) != CLIENT_HEADER[1] or (origin and urlsplit(origin).netloc != self.headers.get('Host')):
                self.reply(403, {'error': 'Запрос отклонён'})
                return
            upload = re.fullmatch(r'/api/offers/\d+/files', url.path) is not None
            if not upload and 'application/json' not in (self.headers.get('Content-Type') or ''):
                self.reply(415, {'error': 'Нужен Content-Type: application/json'})
                return
            try:
                length = int(self.headers.get('Content-Length') or 0)
            except ValueError:
                length = -1
            limit = attachments.MAX_FILE if upload else MAX_IMPORT if url.path == '/api/import' else MAX_BODY
            if not 0 < length <= limit:
                self.reply(413 if length > limit else 400, {'error': 'Пустое или слишком большое тело запроса'})
                return
            if upload:
                # Файл целиком в теле запроса; имя — в заголовке X-File-Name (в кодировке URL).
                body = {'name': unquote(self.headers.get('X-File-Name') or ''), 'data': self.rfile.read(length)}
            else:
                try:
                    body = json.loads(self.rfile.read(length).decode('utf-8'))
                except (ValueError, UnicodeDecodeError):
                    self.reply(400, {'error': 'Некорректный JSON'})
                    return
            self.api(method, url, body)

        def api(self, method, url, body):
            status, payload = api.dispatch(method, url.path, parse_qs(url.query), body)
            self.reply(status, payload)

    Handler.files_root = api.files_root
    return Handler


def make_server(db_path, host='127.0.0.1', port=8765, files_root=None):
    """Создаёт сервер (не запуская). port=0 выбирает свободный порт — так работают тесты."""
    api = Api(db_path, Path(files_root) if files_root else Path(db_path).resolve().parent / 'files')
    server = ThreadingHTTPServer((host, port), lambda *a, **k: None)
    bound = server.server_address[1]
    allowed = {f'127.0.0.1:{bound}', f'localhost:{bound}'} if host in ('127.0.0.1', 'localhost') else None
    server.RequestHandlerClass = make_handler(api, allowed)
    return server


def _env_port():
    try:
        return int(os.environ.get('MARKET_PORT') or 8765)
    except ValueError:
        print('MARKET_PORT должен быть числом; используется 8765', file=sys.stderr)
        return 8765


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description='База рынка: локальная база предложений, чатов и компаний')
    parser.add_argument('--host', default=os.environ.get('MARKET_HOST', '127.0.0.1'), help='адрес прослушивания (по умолчанию только этот компьютер)')
    parser.add_argument('--port', type=int, default=_env_port())
    parser.add_argument('--db', default=os.environ.get('MARKET_DB', str(ROOT / 'market.db')), help='файл базы SQLite')
    parser.add_argument('--files', default=os.environ.get('MARKET_FILES'), help='папка для вложений-файлов (по умолчанию files/ рядом с базой)')
    parser.add_argument('--no-browser', action='store_true', help='не открывать браузер')
    parser.add_argument('--no-seed', action='store_true', help='не загружать seed.json в пустую базу')
    parser.add_argument('--allow-network', action='store_true', help='разрешить не-локальный адрес; у приложения нет входа и ролей, не используйте в сети')
    parser.add_argument('--check', action='store_true', help='самопроверка: временная база, миграции, статистика')
    return parser.parse_args(argv)


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding='utf-8')
        except Exception:
            pass
    args = parse_args(argv)
    if args.check:
        with tempfile.TemporaryDirectory() as folder:
            report = store.init_db(Path(folder) / 'check.db', ROOT / 'catalog.json', ROOT / 'seed.json')
            conn = store.connect(Path(folder) / 'check.db')
            stats = store.stats(conn)
            conn.close()
        print('OK', json.dumps({'seeded': report['seeded'], **stats}, ensure_ascii=False))
        return 0
    if args.host not in ('127.0.0.1', 'localhost') and not args.allow_network:
        print('Отказ: адрес не локальный. В приложении нет входа и прав доступа; добавьте --allow-network, только если понимаете риск.', file=sys.stderr)
        return 2
    try:
        report = store.init_db(args.db, ROOT / 'catalog.json', None if args.no_seed else ROOT / 'seed.json')
    except (RuntimeError, sqlite3.DatabaseError) as error:
        print(f'Не удалось открыть базу {args.db}: {error}', file=sys.stderr)
        return 1
    if report['migrated_legacy']:
        print(f"Перенесено записей из первой версии: {report['migrated_legacy']}. Копия прежней базы: {report['backup']}")
    if report['seeded']:
        print(f"База пуста: загружено начальных записей: {report['seeded']}")
    if report['unmapped_groups']:
        print('Группы без соответствия справочнику (проверьте на вкладке «Группы»): ' + '; '.join(report['unmapped_groups']))
    server = make_server(args.db, args.host, args.port, args.files)
    url = f'http://127.0.0.1:{server.server_address[1]}'
    print(f'База рынка: {url}  (файл базы: {args.db}; папка файлов: {server.RequestHandlerClass.files_root})\nОстановка: Ctrl+C')
    if not args.no_browser:
        threading.Timer(1, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print('\nОстановлено.')
    finally:
        server.server_close()
    return 0


if __name__ == '__main__':
    sys.exit(main())
