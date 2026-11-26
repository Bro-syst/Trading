#!/usr/bin/env python3
"""Standalone Telegram webhook archive. Python standard library only."""
import argparse
import contextlib
import datetime as dt
import hashlib
import hmac
import json
import logging
import os
import queue
from pathlib import Path
import re
import secrets
import sys
import tempfile
import threading
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from zoneinfo import ZoneInfo

import relations
from managed_webhook import GuardError

LOG = logging.getLogger('collector')
MAX_BODY = 4 * 1024 * 1024
MAX_FILE = 20 * 1024 * 1024


class ArchivePersistenceError(RuntimeError):
    pass


def atomic_bytes(path, data):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, name = tempfile.mkstemp(prefix='.tmp-', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def fsync_directory(path):
    fd = os.open(path, os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0))
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def durable_directory(path):
    path = Path(path)
    for parent in (path, *path.parents):
        if parent.is_symlink():
            raise OSError('symlink in archive path')
    missing = []
    while not path.exists():
        missing.append(path)
        path = path.parent
    for directory in reversed(missing):
        try:
            directory.mkdir(mode=0o700)
        except FileExistsError:
            if not directory.is_dir():
                raise
        fsync_directory(directory.parent)


def durable_create(path, data):
    """Publish without replacement; sync contents and directory before ACK."""
    durable_directory(path.parent)
    fd, name = tempfile.mkstemp(prefix='.tmp-', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            os.link(name, path)
        except FileExistsError:
            return False
        fsync_directory(path.parent)
        return True
    finally:
        os.unlink(name)


def canonical_json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')


def unique_json_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate JSON key')
        result[key] = value
    return result


def strict_json(data):
    return json.loads(data.decode('utf-8'), object_pairs_hook=unique_json_pairs,
                      parse_constant=lambda _: (_ for _ in ()).throw(ValueError('invalid JSON number')))


def save_json(path, obj):
    atomic_bytes(path, (json.dumps(obj, ensure_ascii=False, indent=2) + '\n').encode())


def safe_name(name):
    name = str(name or 'файл').replace('\\', '/').split('/')[-1]
    name = re.sub(r'[\x00-\x1f\x7f/]', '_', name).strip(' .')
    # Leave room for the digest and respect byte-based filesystem limits.
    suffix = Path(name).suffix[:16]
    stem = name[:-len(suffix)] if suffix else name
    while len((stem + suffix).encode('utf-8')) > 180:
        stem = stem[:-1]
    return (stem + suffix) or 'файл'


def line(value):
    return str(value if value is not None and value != '' else 'не указано').replace('\r', ' ').replace('\n', ' ')


def timestamp(value, zone):
    if value is None:
        return 'не указано'
    return dt.datetime.fromtimestamp(value, dt.timezone.utc).astimezone(zone).isoformat(timespec='seconds')


class Telegram:
    def __init__(self, token):
        self.token = token
        self.api_base = 'https://api.telegram.org'
        fake = os.getenv('COLLECTOR_FAKE_API_BASE')
        if fake:
            parsed = urllib.parse.urlsplit(fake)
            if (os.getenv('COLLECTOR_CLOSED_TEST') != '1' or parsed.scheme != 'http'
                    or parsed.hostname != '127.0.0.1' or parsed.port is None or parsed.username is not None
                    or parsed.password is not None or parsed.path not in ('', '/') or parsed.query or parsed.fragment):
                raise ValueError('Invalid fake Bot API configuration')
            self.api_base = fake.rstrip('/')

    def api(self, method, data):
        body = urllib.parse.urlencode(data).encode()
        req = urllib.request.Request(f'{self.api_base}/bot{self.token}/{method}', data=body)
        try:
            with urllib.request.urlopen(req, timeout=30) as response:
                result = json.load(response)
        except (urllib.error.URLError, ValueError, OSError) as exc:
            raise RuntimeError('Telegram API недоступен или вернул ошибку') from exc
        if not result.get('ok'):
            raise RuntimeError('Telegram API отклонил запрос')
        return result['result']

    def download(self, file_id, target):
        info = self.api('getFile', {'file_id': file_id})
        file_path = info.get('file_path')
        if not file_path:
            raise RuntimeError('Telegram не предоставил путь к файлу')
        url = f'{self.api_base}/file/bot{self.token}/' + urllib.parse.quote(file_path, safe='/')
        try:
            with urllib.request.urlopen(url, timeout=90) as response:
                data = response.read(MAX_FILE + 1)
            if len(data) > MAX_FILE:
                raise RuntimeError('файл превышает лимит 20 МиБ')
            expected = info.get('file_size')
            if expected is not None and len(data) != expected:
                raise RuntimeError('размер файла не совпадает с данными Telegram')
            atomic_bytes(target, data)
        except (urllib.error.URLError, OSError) as exc:
            raise RuntimeError('не удалось скачать или сохранить файл') from exc


def media(message):
    """A Telegram message normally has one media payload; photos have sizes."""
    for key in ('document', 'photo', 'video', 'audio', 'voice', 'video_note', 'animation', 'sticker'):
        item = message.get(key)
        if not item:
            continue
        if key == 'photo':
            item = max(item, key=lambda p: (p.get('width', 0) * p.get('height', 0), p.get('file_size', 0)))
        ext = {'photo': '.jpg', 'voice': '.ogg', 'video_note': '.mp4', 'sticker': '.webp'}.get(key, '')
        return key, item, item.get('file_name') or (key + ext)
    return None


class Collector:
    def __init__(self, root, zone, telegram, *, identity=None):
        self.root = Path(root).expanduser().resolve()
        self.zone = zone
        self.telegram = telegram
        self.identity = identity
        self.lock = threading.Lock()
        self.queue = queue.Queue()
        self.retry_scheduled = set()
        self.retry_lock = threading.Lock()
        self.views_dirty = threading.Event()
        self.stop_event = threading.Event()
        self.threads = []

    def accept(self, update):
        uid = update.get('update_id')
        if not isinstance(uid, int) or isinstance(uid, bool) or uid < 0:
            raise ValueError('invalid update_id')
        incoming = canonical_json(update)
        # Persist before acknowledging. Event file is the recovery queue as well as the original.
        event = self.root / '_события' / f'{uid}.json'
        with self.lock:
            if not event.exists():
                envelope = {'received_at': dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds'), 'update': update}
                if self.identity is not None:
                    envelope['collector_identity'] = self.identity
                durable_create(event, canonical_json(envelope) + b'\n')
            try:
                envelope = strict_json(event.read_bytes())
                if not isinstance(envelope, dict) or not isinstance(envelope.get('update'), dict):
                    raise ValueError('invalid saved envelope')
                original = canonical_json(envelope['update'])
            except (ValueError, TypeError, UnicodeError):
                raise ArchivePersistenceError('invalid saved event') from None
            if original != incoming:
                original_sha = hashlib.sha256(original).hexdigest()
                incoming_sha = hashlib.sha256(incoming).hexdigest()
                conflict = self.root / '_состояние' / 'конфликты' / f'{uid}-{incoming_sha}.json'
                proof = {'update_id': uid, 'original_sha256': original_sha, 'incoming_sha256': incoming_sha,
                         'received_at': dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds'), 'update': update}
                if not durable_create(conflict, canonical_json(proof) + b'\n'):
                    try:
                        stored = strict_json(conflict.read_bytes())
                        if not isinstance(stored, dict) or stored.get('original_sha256') != original_sha or canonical_json(stored.get('update')) != incoming:
                            raise ValueError('conflict evidence mismatch')
                    except (ValueError, TypeError, UnicodeError):
                        raise ArchivePersistenceError('invalid conflict evidence') from None
                    fsync_directory(conflict.parent)
                return
            # A prior interrupted sync must not be acknowledged until the
            # existing directory entry has also been durably flushed.
            fsync_directory(event.parent)
            self.queue.put(event)
            self.views_dirty.set()

    def start_worker(self):
        def work():
            while True:
                path = self.queue.get()
                if path is None:
                    self.queue.task_done()
                    return
                try:
                    result = self.render(json.loads(path.read_text(encoding='utf-8')))
                    self.views_dirty.set()
                    error_path = self.root / '_состояние' / 'ошибки' / path.name
                    if error_path.exists():
                        error_path.unlink()
                    if result == 'retry':
                        self.schedule_retry(path)
                except Exception as exc:
                    LOG.exception('Не обработано событие %s; повторите команду retry', path.name)
                    try:
                        save_json(self.root / '_состояние' / 'ошибки' / path.name, {'event': path.stem, 'error': type(exc).__name__})
                    except OSError:
                        LOG.error('Не удалось записать состояние ошибки события %s', path.name)
                finally:
                    self.queue.task_done()
        def build_views():
            while True:
                self.views_dirty.wait()
                if self.stop_event.is_set():
                    return
                # Coalesce a burst of messages before scanning the archive.
                if self.stop_event.wait(2):
                    return
                self.views_dirty.clear()
                try:
                    relations.rebuild(self.root)
                except Exception:
                    LOG.exception('Не удалось обновить представления связей')
        self.threads = []
        for target in (build_views, work):
            thread = threading.Thread(target=target, daemon=True)
            thread.start()
            self.threads.append(thread)
        self.views_dirty.set()
        for path in sorted((self.root / '_события').glob('*.json')):
            self.queue.put(path)

    def stop_worker(self):
        self.stop_event.set()
        self.views_dirty.set()
        self.queue.put(None)
        for thread in self.threads:
            thread.join()

    def schedule_retry(self, path):
        with self.retry_lock:
            if path in self.retry_scheduled:
                return
            self.retry_scheduled.add(path)
        def later():
            with self.retry_lock:
                self.retry_scheduled.discard(path)
            self.queue.put(path)
        timer = threading.Timer(60, later)
        timer.daemon = True
        timer.start()

    def render(self, envelope):
        update = envelope['update']
        kind = next((k for k in ('message', 'edited_message', 'channel_post', 'edited_channel_post') if isinstance(update.get(k), dict)), None)
        if not kind:
            return
        msg = update[kind]
        chat = msg.get('chat', {})
        chat_id, msg_id, date = chat.get('id'), msg.get('message_id'), msg.get('date')
        if not all(isinstance(v, int) and not isinstance(v, bool) for v in (chat_id, msg_id, date)):
            raise ValueError('message has no valid chat, message or date')
        day = dt.datetime.fromtimestamp(date, dt.timezone.utc).astimezone(self.zone).date().isoformat()
        folder = self.root / day / f'чат-{chat_id}' / f'сообщение-{msg_id}'
        edited = kind.startswith('edited_')
        base = f"изменение-{update['update_id']}" if edited else 'сообщение'
        raw = folder / f'{base}.json'
        if not raw.exists():
            save_json(raw, update)
        sender = msg.get('sender_chat') or msg.get('from') or {}
        name = ' '.join(filter(None, [sender.get('first_name'), sender.get('last_name')])) or sender.get('title')
        username = '@' + sender['username'] if sender.get('username') else None
        media_info = media(msg)
        attachment = 'Нет'
        result = None
        state_path = self.root / '_состояние' / 'файлы' / f"{update['update_id']}.json"
        if media_info:
            typ, obj, original_name = media_info
            original = safe_name(original_name)
            file_id = obj.get('file_id')
            digest = hashlib.sha256(str(file_id).encode()).hexdigest()[:12]
            filename = f'{digest}-{original}'
            target = folder / 'вложения' / filename
            expected = obj.get('file_size')
            previous = {}
            if state_path.exists():
                previous = json.loads(state_path.read_text(encoding='utf-8'))
            state, reason, file_hash = 'saved', None, None
            if not target.exists():
                if not file_id:
                    state, reason = 'unavailable', 'Telegram не предоставил file_id'
                elif expected is not None and expected > MAX_FILE:
                    state, reason = 'unavailable', 'файл больше 20 МиБ'
                else:
                    try:
                        self.telegram.download(file_id, target)
                    except Exception as exc:
                        LOG.warning('Не скачано вложение события %s: %s', update['update_id'], type(exc).__name__)
                        state, reason, result = 'error', 'ошибка загрузки; будет повторено', 'retry'
            if target.exists():
                with target.open('rb') as f:
                    file_hash = hashlib.file_digest(f, 'sha256').hexdigest() if hasattr(hashlib, 'file_digest') else hashlib.sha256(f.read()).hexdigest()
                if expected is not None and target.stat().st_size != expected:
                    state, reason = 'corrupt', 'размер не совпадает с данными Telegram; файл сохранён для проверки'
                elif previous.get('sha256') and previous['sha256'] != file_hash:
                    state, reason = 'corrupt', 'контрольная сумма изменилась; файл сохранён для проверки'
            state_data = {'update_id': update['update_id'], 'state': state,
                          'path': str(target.relative_to(self.root)), 'sha256': file_hash,
                          'expected_size': expected, 'original_name': original_name, 'reason': reason}
            # Preserve the original checksum when corruption is detected.
            if state == 'corrupt' and previous.get('sha256'):
                state_data['sha256'] = previous['sha256']
                state_data['actual_sha256'] = file_hash
            save_json(state_path, state_data)
            label = {'saved': 'сохранено', 'error': 'не сохранено', 'unavailable': 'недоступно', 'corrupt': 'требует проверки'}[state]
            attachment = (f'- Тип: {line(typ)}\n- Оригинальное имя: {line(original_name)}\n'
                          f'- Состояние: {label}' + (f': {reason}' if reason else '') +
                          f'\n- Размер по данным Telegram: {line(expected)}\n- SHA-256: {line(file_hash)}\n- Файл: ' +
                          (f'[открыть](вложения/{urllib.parse.quote(filename)})' if target.exists() else 'отсутствует'))
        else:
            unsupported = [key for key in ('paid_media', 'live_photo', 'game', 'invoice', 'dice', 'story') if key in msg]
            if unsupported:
                attachment = 'Обнаружен неподдерживаемый тип содержимого: ' + ', '.join(unsupported) + '; подробности в JSON.'
                save_json(state_path, {'update_id': update['update_id'], 'state': 'unsupported', 'reason': ', '.join(unsupported), 'path': None, 'sha256': None, 'expected_size': None})
        reply = msg.get('reply_to_message') or {}
        title = chat.get('title') or ' '.join(filter(None, [chat.get('first_name'), chat.get('last_name')])) or chat.get('username')
        text = msg.get('text') if msg.get('text') is not None else msg.get('caption')
        hidden_links = [entry['url'] for entry in (msg.get('entities') or []) + (msg.get('caption_entities') or []) if entry.get('type') == 'text_link' and entry.get('url')]
        description = '\n'.join([
            '# ' + ('Изменение сообщения Telegram' if edited else 'Сообщение Telegram'), '',
            f'- Чат: {line(title)}', f'- ID чата: {chat_id}',
            f'- Отправитель: {line(name)}', f'- Имя пользователя: {line(username)}',
            f'- ID отправителя: {line(sender.get("id"))}',
            f'- Отправитель-чат: {line((msg.get("sender_chat") or {}).get("title"))} (ID: {line((msg.get("sender_chat") or {}).get("id"))})',
            f'- Дата сообщения: {timestamp(date, self.zone)}',
            f'- Дата изменения: {timestamp(msg.get("edit_date"), self.zone)}',
            f'- Получено сборщиком: {line(envelope.get("received_at"))}',
            f'- ID сообщения: {msg_id}', f'- ID события: {update["update_id"]}',
            f'- Ответ на сообщение: {line(reply.get("message_id"))}',
            f'- Внешний ответ: чат {line(((msg.get("external_reply") or {}).get("chat") or {}).get("id"))}, сообщение {line((msg.get("external_reply") or {}).get("message_id"))}',
            f'- Тема чата: {line(msg.get("message_thread_id"))}',
            f'- Группа вложений: {line(msg.get("media_group_id"))}', '',
            '## Исходный текст или подпись', '', text if text else '(нет текста или подписи)', '',
            '## Вложения', '', attachment, '',
            '## Ссылки в форматировании', '', '\n'.join('- ' + line(url) for url in hidden_links) if hidden_links else 'Нет скрытых ссылок', '',
            f'Исходные данные Telegram: [{base}.json]({urllib.parse.quote(base)}.json)', ''
        ])
        atomic_bytes(folder / f'{base}.md', description.encode('utf-8'))
        return result

    def retry(self):
        failures = 0
        with self.lock:
            for path in sorted((self.root / '_события').glob('*.json')):
                try:
                    self.render(json.loads(path.read_text(encoding='utf-8')))
                    error_path = self.root / '_состояние' / 'ошибки' / path.name
                    if error_path.exists():
                        error_path.unlink()
                except Exception:
                    failures += 1
                    LOG.exception('Не обработано событие %s', path.name)
        return failures


def file_problems(root):
    problems = []
    for p in sorted((Path(root) / '_состояние' / 'файлы').glob('*.json')):
        try:
            state = json.loads(p.read_text(encoding='utf-8'))
            if not isinstance(state, dict) or state.get('state') not in ('saved', 'error', 'unavailable', 'corrupt', 'unsupported'):
                raise ValueError('invalid file status')
            state.setdefault('update_id', p.stem)
            if state.get('state') != 'saved':
                problems.append(state)
            else:
                target = (Path(root) / state['path']).resolve()
                if Path(root).resolve() not in target.parents:
                    raise ValueError('file outside archive')
                if not target.is_file():
                    problems.append(dict(state, state='missing', reason='сохранённый файл отсутствует'))
                else:
                    with target.open('rb') as f:
                        digest = hashlib.sha256(f.read()).hexdigest()
                    if digest != state.get('sha256'):
                        problems.append(dict(state, state='corrupt', reason='контрольная сумма изменилась'))
        except (OSError, ValueError, KeyError, TypeError):
            problems.append({'update_id': p.stem, 'state': 'error', 'reason': 'не удалось прочитать состояние'})
    # Events can be persisted before the asynchronous file worker starts.
    for event in sorted((Path(root) / '_события').glob('*.json')):
        try:
            update = json.loads(event.read_text(encoding='utf-8'))['update']
            msg = next((update[k] for k in ('message', 'edited_message', 'channel_post', 'edited_channel_post') if isinstance(update.get(k), dict)), {})
            has_payload = media(msg) or any(k in msg for k in ('paid_media', 'live_photo', 'game', 'invoice', 'dice', 'story'))
            if has_payload and not (Path(root) / '_состояние' / 'файлы' / event.name).exists():
                problems.append({'update_id': update.get('update_id', event.stem), 'state': 'pending', 'reason': 'обработка вложения ещё не подтверждена'})
        except (OSError, ValueError, KeyError, TypeError):
            problems.append({'update_id': event.stem, 'state': 'error', 'reason': 'не удалось прочитать событие'})
    return problems


def make_handler(collector, secret, *, receive_guard=None):
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            if self.path != '/telegram':
                self.send_error(404); return
            supplied = self.headers.get('X-Telegram-Bot-Api-Secret-Token', '')
            if not hmac.compare_digest(supplied.encode(), secret.encode()):
                self.send_error(403); return
            try:
                length = int(self.headers.get('Content-Length', '0'))
                if length <= 0 or length > MAX_BODY:
                    self.send_error(413); return
                data = self.rfile.read(length)
                if len(data) != length:
                    raise ValueError('incomplete body')
                update = strict_json(data)
                if not isinstance(update, dict):
                    raise ValueError('update is not an object')
                with receive_guard() if receive_guard else contextlib.nullcontext():
                    collector.accept(update)
            except GuardError:
                self.send_error(503); return
            except (ValueError, UnicodeError, json.JSONDecodeError):
                self.send_error(400); return
            except Exception:
                LOG.exception('Не удалось сохранить событие')
                self.send_error(500); return
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'OK')

        def log_message(self, fmt, *args):
            LOG.info('%s %s', self.client_address[0], fmt % args)
    return Handler


def main():
    parser = argparse.ArgumentParser(description='Локальный архив сообщений Telegram')
    parser.add_argument('command', choices=['serve', 'set-webhook', 'webhook-info', 'delete-webhook', 'retry', 'status', 'rebuild'])
    parser.add_argument('--url', help='Публичный HTTPS URL целиком, с /telegram')
    parser.add_argument('--port', type=int, default=int(os.getenv('COLLECTOR_PORT', '8768')))
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
    token = os.getenv('TELEGRAM_BOT_TOKEN', '')
    secret = os.getenv('TELEGRAM_WEBHOOK_SECRET', '')
    managed_config_path = os.getenv('COLLECTOR_MANAGED_CONFIG')
    managed_config = None
    if managed_config_path:
        import managed_webhook
        managed_config = managed_webhook.load_config(managed_config_path)
        if args.command in ('serve', 'retry'):
            token, secret = managed_webhook._inputs(managed_config)
    if args.command not in ('status', 'rebuild') and (not token or not re.fullmatch(r'[A-Za-z0-9_-]{1,256}', secret)):
        parser.error('Задайте TELEGRAM_BOT_TOKEN и TELEGRAM_WEBHOOK_SECRET (1–256 латинских букв, цифр, _ или -)')
    zone = ZoneInfo(os.getenv('COLLECTOR_TIMEZONE', 'Europe/Podgorica'))
    collector = Collector(os.getenv('COLLECTOR_DATA_DIR', str(Path(__file__).resolve().parent / 'data')), zone, Telegram(token))
    collector.root.mkdir(parents=True, exist_ok=True, mode=0o700)
    if managed_config and Path(managed_config['archive_root']) != collector.root:
        raise ValueError('Managed archive configuration mismatch')
    if args.command == 'serve':
        import managed_archive
        if not managed_config and ((collector.root / '.collector-managed.json').exists() or (collector.root / '_состояние' / 'collector-identity.json').exists()):
            raise ValueError('Managed archive requires protected configuration')
        owner = (managed_archive.confirmed_run(managed_config, collector.telegram,
                  attach_existing_unknown=os.getenv('COLLECTOR_ATTACH_EXISTING_UNKNOWN') == '1')
                 if managed_config else managed_archive.writer_lock(collector.root))
        with owner as identity:
            if not managed_config and (collector.root / '.collector-managed.json').exists():
                raise ValueError('Managed archive requires protected configuration')
            collector.identity = identity
            server = session_path = session = None
            try:
                collector.start_worker()
                guard = (lambda: managed_webhook.receive_guard(managed_config)) if managed_config else None
                server = ThreadingHTTPServer(('127.0.0.1', args.port), make_handler(collector, secret, receive_guard=guard))
                # Retain archive ownership until every admitted request has
                # finished persisting its event, including on shutdown.
                server.daemon_threads = False
                server.block_on_close = True
                session_path = collector.root / '_состояние' / 'запуски' / (dt.datetime.now(dt.timezone.utc).strftime('%Y%m%dT%H%M%S%fZ') + '-' + secrets.token_hex(4) + '.json')
                session = {'started_at': dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds'), 'stopped_at': None, 'note': 'Запуск сборщика не подтверждает доступность туннеля или полноту сообщений'}
                save_json(session_path, session)
                LOG.info('Слушаем 127.0.0.1:%s/telegram; архив: %s', args.port, collector.root)
                try:
                    server.serve_forever()
                except KeyboardInterrupt:
                    pass
            finally:
                try:
                    if server is not None:
                        server.server_close()
                finally:
                    collector.stop_worker()
                if session is not None:
                    session['stopped_at'] = dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds')
                    save_json(session_path, session)
    elif args.command == 'retry':
        import managed_archive
        if not managed_config and ((collector.root / '.collector-managed.json').exists() or (collector.root / '_состояние' / 'collector-identity.json').exists()):
            raise ValueError('Managed archive requires protected configuration')
        owner = (managed_archive.confirmed_run(managed_config, collector.telegram) if managed_config
                 else managed_archive.writer_lock(collector.root))
        with owner:
            failures = collector.retry()
            problems = file_problems(collector.root)
        print(f'Ошибок обработки событий: {failures}; проблем с вложениями: {len(problems)}')
        for item in problems:
            print(f"Событие {item['update_id']}: {item['state']} — {item.get('reason') or 'проверить'}")
        return int(bool(failures or problems))
    elif args.command == 'rebuild':
        import managed_archive
        with managed_archive.writer_lock(collector.root):
            result = relations.rebuild(collector.root)
        print(f"Представлений сообщений: {result['messages']}; ошибок исходных событий: {len(result['malformed'])}")
        return int(bool(result['malformed']))
    elif args.command == 'status':
        problems = file_problems(collector.root)
        processing_errors = list((collector.root / '_состояние' / 'ошибки').glob('*.json'))
        print(f'Ошибок обработки событий: {len(processing_errors)}')
        print(f'Событий в архиве: {len(list((collector.root / "_события").glob("*.json")))}; проблем с вложениями: {len(problems)}')
        for item in problems:
            print(f"Событие {item['update_id']}: {item['state']} — {item.get('reason') or 'проверить'}")
        sessions = sorted((collector.root / '_состояние' / 'запуски').glob('*.json'))
        if sessions:
            try:
                last = json.loads(sessions[-1].read_text(encoding='utf-8'))
                print('Последний зафиксированный запуск:', last.get('started_at'), '; остановка:', last.get('stopped_at') or 'не зафиксирована (процесс мог завершиться аварийно или ещё работает)')
            except (OSError, ValueError):
                print('Последняя запись запуска недоступна для чтения')
        print('Полнота архива и доступность Telegram этим отчётом не подтверждаются.')
    elif args.command == 'set-webhook':
        import managed_webhook
        parsed = urllib.parse.urlparse(args.url or '')
        if parsed.scheme != 'https' or not parsed.hostname or parsed.path != '/telegram' or parsed.query or parsed.fragment or parsed.username:
            parser.error('Укажите --url https://имя-домена/telegram')
        with managed_webhook.legacy_guard(os.getenv('COLLECTOR_WEBHOOK_REGISTRY'),
                                          os.getenv('COLLECTOR_WEBHOOK_RESTORE_GUARD'),
                                          os.getenv('COLLECTOR_WEBHOOK_LOCK'), collector.telegram):
            collector.telegram.api('setWebhook', {'url': args.url, 'secret_token': secret,
                                   'allowed_updates': json.dumps(['message', 'edited_message', 'channel_post', 'edited_channel_post']),
                                   'drop_pending_updates': 'false'})
        print('Webhook установлен. Предыдущий webhook этого бота заменён.')
    elif args.command == 'delete-webhook':
        import managed_webhook
        with managed_webhook.legacy_guard(os.getenv('COLLECTOR_WEBHOOK_REGISTRY'),
                                          os.getenv('COLLECTOR_WEBHOOK_RESTORE_GUARD'),
                                          os.getenv('COLLECTOR_WEBHOOK_LOCK'), collector.telegram):
            collector.telegram.api('deleteWebhook', {'drop_pending_updates': 'false'})
        print('Webhook удалён; ожидающие обновления не сброшены.')
    else:
        info = collector.telegram.api('getWebhookInfo', {})
        print(json.dumps(info, ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (RuntimeError, OSError, ValueError) as exc:
        print(f'Ошибка: {exc}', file=sys.stderr)
        sys.exit(1)
