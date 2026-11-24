#!/usr/bin/env python3
"""«База рынка»: единая точка входа для людей и AI-агентов. Только стандартная библиотека Python 3.9+.

Все команды печатают JSON (UTF-8) в stdout; ошибка — JSON {"error": ...} в stderr и код возврата 1.

  python3 market.py about                    что это за проект и как с ним работать (начните с этой команды)
  python3 market.py up [--port N] [--db F]   запустить сервер в фоне, если он ещё не запущен (идемпотентно)
  python3 market.py status | down            состояние / остановка сервера
  python3 market.py context                  справочники и последние данные для заполнения: чаты, группы, список НДС, компании
  python3 market.py search -q "слова"        поиск предложений (компания, ИНН, группа, «строительные работы»…)
  python3 market.py add [--file F] [--dry-run]   создать предложение из JSON (stdin или файл); --dry-run только проверяет
  python3 market.py attach ID ПУТЬ...        прикрепить файлы к предложению
  python3 market.py day ID ДАТА [--off]      отметить предложение актуальным в день
  python3 market.py export ПУТЬ              полный экспорт JSON
  python3 market.py import ПУТЬ [--apply]    загрузить файл экспорта (без --apply — только предпросмотр)
  python3 market.py prompt [--launch]        правила заполнения таблиц агентом; --launch — готовый промпт запуска

Адрес сервера: --url, переменная MARKET_URL или файл .market.json (его создаёт команда up). По умолчанию http://127.0.0.1:8765.
"""
import argparse
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
# Файл состояния и журнал по умолчанию лежат в папке проекта; MARKET_RUNTIME_DIR переносит их (так работают тесты).
RUNTIME = Path(os.environ.get('MARKET_RUNTIME_DIR') or ROOT)
STATE_FILE = RUNTIME / '.market.json'
DEFAULT_URL = 'http://127.0.0.1:8765'
HEADERS = {'X-Requested-With': 'market-base'}


class CliError(Exception):
    pass


def out(value):
    print(json.dumps(value, ensure_ascii=False, indent=2))


def state():
    try:
        return json.loads(STATE_FILE.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}


def base_url(args):
    return (args.url or os.environ.get('MARKET_URL') or state().get('url') or DEFAULT_URL).rstrip('/')


def call(args, method, path, body=None, raw=None, headers=None, timeout=30):
    """Запрос к API сервера; возвращает разобранный JSON или текст."""
    data, request_headers = None, dict(HEADERS)
    if raw is not None:
        data, request_headers['Content-Type'] = raw, 'application/octet-stream'
    elif body is not None:
        data, request_headers['Content-Type'] = json.dumps(body, ensure_ascii=False).encode('utf-8'), 'application/json'
    request_headers.update(headers or {})
    request = urllib.request.Request(base_url(args) + path, data=data, method=method, headers=request_headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as reply:
            payload = reply.read()
            kind = reply.headers.get('Content-Type', '')
    except urllib.error.HTTPError as error:
        try:
            message = json.loads(error.read().decode('utf-8')).get('error')
        except Exception:
            message = None
        raise CliError(message or f'Сервер ответил кодом {error.code}')
    except (urllib.error.URLError, OSError):
        raise CliError(f'Сервер не отвечает по адресу {base_url(args)}. Запустите: python3 market.py up')
    return json.loads(payload.decode('utf-8')) if 'json' in kind else payload.decode('utf-8')


def healthy(args):
    try:
        return call(args, 'GET', '/api/health', timeout=2).get('ok') is True
    except CliError:
        return False


# ---------------------------------------------------------------- команды

def cmd_about(args):
    about = (ROOT / 'AGENTS.md').read_text(encoding='utf-8')
    out({'project': 'База рынка', 'folder': str(ROOT), 'running': healthy(args), 'url': base_url(args),
         'entry': 'AGENTS.md', 'how_to_fill': 'python3 market.py prompt', 'text': about})


def cmd_up(args):
    if args.port:  # явный порт важнее сохранённого адреса
        args.url = f'http://127.0.0.1:{args.port}'
    if healthy(args):
        return out({'running': True, 'started': False, 'url': base_url(args), **state()})
    port = args.port or int(urllib.parse.urlsplit(base_url(args)).port or 8765)
    command = [sys.executable, str(ROOT / 'server.py'), '--no-browser', '--port', str(port)]
    for flag, value in (('--db', args.db), ('--files', args.files)):
        if value:
            command += [flag, value]
    if args.no_seed:
        command.append('--no-seed')
    log = open(RUNTIME / 'market.log', 'ab')
    kwargs = {'stdout': log, 'stderr': log, 'stdin': subprocess.DEVNULL, 'cwd': str(ROOT)}
    if os.name == 'nt':
        kwargs['creationflags'] = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    else:
        kwargs['start_new_session'] = True
    process = subprocess.Popen(command, **kwargs)
    args.url = f'http://127.0.0.1:{port}'
    for _ in range(50):
        if healthy(args):
            break
        if process.poll() is not None:
            raise CliError('Сервер завершился при запуске; причина в market.log')
        time.sleep(0.2)
    else:
        raise CliError('Сервер не ответил за 10 секунд; см. market.log')
    meta = call(args, 'GET', '/api/meta')
    info = {'pid': process.pid, 'url': args.url, 'files_dir': meta.get('files_dir')}
    STATE_FILE.write_text(json.dumps(info), encoding='utf-8')
    out({'running': True, 'started': True, **info, 'offers': meta['offers']})


def cmd_status(args):
    if not healthy(args):
        return out({'running': False, 'url': base_url(args), 'hint': 'python3 market.py up'})
    meta = call(args, 'GET', '/api/meta')
    out({'running': True, 'url': base_url(args), **state(), **{k: meta[k] for k in ('schema_version', 'chats', 'companies', 'groups', 'offers', 'files_dir')}})


def cmd_down(args):
    info = state()
    pid = info.get('pid')
    if not pid:
        raise CliError('Нет записи о запущенном сервере (.market.json). Остановите процесс вручную.')
    # Файл состояния мог устареть, а номер процесса достаться другой программе: останавливаем только работающий наш сервер.
    if not healthy(args):
        STATE_FILE.unlink(missing_ok=True)
        return out({'running': False, 'stopped_pid': None, 'note': 'Сервер уже остановлен; запись о нём удалена'})
    try:
        if os.name == 'nt':
            subprocess.run(['taskkill', '/PID', str(pid), '/F'], capture_output=True)
        else:
            os.kill(int(pid), 15)
    except (OSError, ProcessLookupError):
        pass
    STATE_FILE.unlink(missing_ok=True)
    out({'running': False, 'stopped_pid': pid})


def cmd_context(args):
    meta = call(args, 'GET', '/api/meta')
    chats = call(args, 'GET', '/api/chats')['items']
    groups = call(args, 'GET', '/api/groups')['items']
    companies = sorted(call(args, 'GET', '/api/companies')['items'], key=lambda c: c['last_date'] or '', reverse=True)[:args.companies]
    out({
        'today': time.strftime('%Y-%m-%d'),
        'stats': {k: meta[k] for k in ('chats', 'companies', 'groups', 'offers')},
        'chats': [{'id': c['id'], 'name': c['name'], 'platform': c['platform'], 'offers': c['offers'], 'last_date': c['last_date'], 'archived': c['archived']} for c in chats],
        'groups': [{'name': g['name'], 'aliases': g['aliases']} for g in groups],
        'vat_values': meta['vat_values'], 'colors': meta['colors'], 'statuses': meta['statuses'], 'platforms': meta['platforms'], 'request_types': meta['request_types'],
        'recent_companies': [{'id': c['id'], 'name': c['name'], 'inn': c['inn'], 'offers': c['offers'], 'last_date': c['last_date']} for c in companies],
        'files_dir': meta.get('files_dir'),
        'offer_json': {
            'date': 'ГГГГ-ММ-ДД, обязательно', 'chat_id': 'число существующего чата', 'chat_name': 'название нового чата (если chat_id не указан)', 'chat_platform': 'telegram|whatsapp|other',
            'company_name': 'обязательно', 'inn': '10 или 12 цифр либо пусто', 'groups': ['названия или синонимы групп'],
            'rates': [{'percent': 'число или пусто', 'delivery': 'срок/условие дословно'}], 'vat': 'одно из vat_values или пусто', 'min_amount': 'текст',
            'request_type': 'receive_payment (по умолчанию, можно не указывать) или send_payment; ставьте send_payment только если источник прямо говорит, что оплату нужно отправить', 'payment_terms': 'текст', 'color': 'green|yellow|red|unknown', 'status': 'check|actual|archive', 'source_ref': 'откуда взято', 'raw_text': 'исходный текст дословно', 'note': 'текст',
            'supersedes_id': 'id прежнего предложения этой компании, если это новая версия'},
    })


def slim(offer):
    keys = ('id', 'uid', 'date', 'request_type', 'vat', 'min_amount', 'payment_terms', 'color', 'status', 'source_ref', 'note', 'supersedes_id', 'client_text', 'dry_run')
    item = {k: offer[k] for k in keys if k in offer}
    item.update(chat=offer['chat']['name'], company=offer['company']['name'], inn=offer['company']['inn'], groups=[g['name'] for g in offer['groups']],
                rates=offer['rates'], files=[f['name'] for f in offer.get('files', [])], days=offer.get('days', []))
    if 'match' in offer:
        item['match'] = offer['match']
    return item


def cmd_search(args):
    params = {k: v for k, v in (('q', args.q), ('chat_id', args.chat_id), ('company_id', args.company_id), ('limit', args.limit),
                                ('include_archived', '1' if args.archived else None), ('date_from', args.date_from), ('date_to', args.date_to)) if v}
    result = call(args, 'GET', '/api/offers?' + urllib.parse.urlencode(params))
    out({'total': result['total'], 'items': [slim(o) for o in result['items']]})


def read_json(path):
    text = sys.stdin.read() if path in (None, '-') else Path(path).read_text(encoding='utf-8')
    try:
        data = json.loads(text)
    except ValueError as error:
        raise CliError(f'Некорректный JSON: {error}')
    if not isinstance(data, dict):
        raise CliError('Ожидается один JSON-объект предложения')
    return data


def cmd_add(args):
    data = read_json(args.file)
    path = '/api/offers' + ('?dry_run=1' if args.dry_run else '')
    out(slim(call(args, 'POST', path, data)))


def cmd_attach(args):
    results = []
    for name in args.paths:
        path = Path(name).expanduser()
        if not path.is_file():
            raise CliError(f'Файл не найден: {path}')
        results.append(call(args, 'POST', f'/api/offers/{args.offer_id}/files', raw=path.read_bytes(), headers={'X-File-Name': urllib.parse.quote(path.name)}, timeout=300))
    out({'attached': [{'id': r['id'], 'name': r['name'], 'size': r['size']} for r in results]})


def cmd_day(args):
    out(slim(call(args, 'POST', f'/api/offers/{args.offer_id}/days', {'day': args.day, 'active': not args.off})))


def cmd_export(args):
    data = call(args, 'GET', '/api/export.json')
    Path(args.path).expanduser().write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding='utf-8')
    out({'saved': str(Path(args.path).expanduser()), 'offers': len(data['offers'])})


def cmd_import(args):
    """Загрузка файла экспорта: без --apply только предпросмотр (ничего не записывается)."""
    path = Path(args.path).expanduser()
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError) as error:
        raise CliError(f'Не удалось прочитать файл экспорта {path}: {error}')
    report = call(args, 'POST', '/api/import?dry_run=' + ('0' if args.apply else '1'), body=data, timeout=300)
    meta = call(args, 'GET', '/api/meta')
    out({**report, 'applied': bool(args.apply), 'in_database_now': {k: meta[k] for k in ('chats', 'companies', 'groups', 'offers')},
         'hint': None if args.apply else 'Это предпросмотр. Проверьте числа и повторите с --apply, чтобы записать.'})


def cmd_prompt(args):
    if args.load:  # перенос данных: шаблон; {EXPORT_FILE} и ожидаемые числа подставляет тот, кто готовил файл
        print((ROOT / 'docs' / 'IMPORT-PROMPT.md').read_text(encoding='utf-8').replace('{PROJECT_DIR}', str(ROOT)))
    elif args.launch:  # готовый текст для вставки в чат агента
        print((ROOT / 'docs' / 'LAUNCH-PROMPT.md').read_text(encoding='utf-8').replace('{PROJECT_DIR}', str(ROOT)))
    else:
        print((ROOT / 'docs' / 'AGENT-FILL-PROMPT.md').read_text(encoding='utf-8'))


def build_parser():
    parser = argparse.ArgumentParser(description='База рынка: точка входа для агентов', formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    parser.add_argument('--url', help='адрес сервера (по умолчанию из .market.json или http://127.0.0.1:8765)')
    sub = parser.add_subparsers(dest='command', required=True)
    sub.add_parser('about').set_defaults(run=cmd_about)
    up = sub.add_parser('up')
    up.add_argument('--port', type=int)
    up.add_argument('--db')
    up.add_argument('--files')
    up.add_argument('--no-seed', action='store_true', help='чистая база без начальных записей из seed.json (для переноса данных с другого компьютера)')
    up.set_defaults(run=cmd_up)
    sub.add_parser('status').set_defaults(run=cmd_status)
    sub.add_parser('down').set_defaults(run=cmd_down)
    context = sub.add_parser('context')
    context.add_argument('--companies', type=int, default=60, help='сколько последних компаний показать')
    context.set_defaults(run=cmd_context)
    search = sub.add_parser('search')
    search.add_argument('-q')
    search.add_argument('--chat-id')
    search.add_argument('--company-id')
    search.add_argument('--date-from')
    search.add_argument('--date-to')
    search.add_argument('--limit', default='20')
    search.add_argument('--archived', action='store_true')
    search.set_defaults(run=cmd_search)
    add = sub.add_parser('add')
    add.add_argument('--file', help='JSON-файл предложения; по умолчанию stdin')
    add.add_argument('--dry-run', action='store_true', help='проверить и показать текст карточки, ничего не записывая')
    add.set_defaults(run=cmd_add)
    attach = sub.add_parser('attach')
    attach.add_argument('offer_id', type=int)
    attach.add_argument('paths', nargs='+')
    attach.set_defaults(run=cmd_attach)
    day = sub.add_parser('day')
    day.add_argument('offer_id', type=int)
    day.add_argument('day')
    day.add_argument('--off', action='store_true')
    day.set_defaults(run=cmd_day)
    export = sub.add_parser('export')
    export.add_argument('path')
    export.set_defaults(run=cmd_export)
    imp = sub.add_parser('import')
    imp.add_argument('path', help='файл экспорта market-base-export (JSON)')
    imp.add_argument('--apply', action='store_true', help='записать в базу; без флага выполняется только предпросмотр')
    imp.set_defaults(run=cmd_import)
    prompt = sub.add_parser('prompt')
    prompt.add_argument('--launch', action='store_true', help='короткий промпт запуска: изучить проект, запустить, стать оператором')
    prompt.add_argument('--load', action='store_true', help='промпт загрузки файла экспорта в пустую базу (перенос данных на другой компьютер)')
    prompt.set_defaults(run=cmd_prompt)
    return parser


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding='utf-8')
        except Exception:
            pass
    args = build_parser().parse_args(argv)
    try:
        args.run(args)
    except CliError as error:
        print(json.dumps({'error': str(error)}, ensure_ascii=False), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
