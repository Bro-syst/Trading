#!/usr/bin/env python3
"""Separate, local analysis ledger over the collector's immutable event archive."""
import argparse
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import secrets
import sqlite3
import sys
from zoneinfo import ZoneInfo

KINDS = ('message', 'edited_message', 'channel_post', 'edited_channel_post')
RESULTS = ('needs_review', 'analyzed', 'skipped')
MEDIA_FIELDS = ('document', 'photo', 'video', 'audio', 'voice', 'video_note', 'animation', 'sticker', 'paid_media', 'live_photo', 'game', 'invoice', 'dice', 'story')


def digest(obj):
    return hashlib.sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def file_digest(path):
    h = hashlib.sha256()
    with path.open('rb') as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def message_key(message):
    chat_id = message.get('chat', {}).get('id')
    msg_id = message.get('message_id')
    if not all(isinstance(v, int) and not isinstance(v, bool) for v in (chat_id, msg_id)):
        return None
    return chat_id, msg_id


def snapshot(root, zone):
    """Build a snapshot directly from saved events, including all confirmed context.

    Unknown/missing replies remain missing; proximity alone never creates a link.
    Each fingerprint covers event versions, explicit reply/album links, file state,
    and actual attachment bytes for every known message in the connected context.
    """
    root = Path(root).expanduser().resolve()
    messages = {}
    warnings = []
    for path in sorted((root / '_события').glob('*.json')):
        try:
            envelope = json.loads(path.read_text(encoding='utf-8'))
            update = envelope['update']
            kind = next((k for k in KINDS if isinstance(update.get(k), dict)), None)
            if not kind:
                continue
            msg = update[kind]
            key = message_key(msg)
            uid = update.get('update_id')
            date = msg.get('date')
            if key is None or not isinstance(uid, int) or not isinstance(date, int):
                raise ValueError('нет ключа, ID события или даты')
            local_day = dt.datetime.fromtimestamp(date, dt.timezone.utc).astimezone(zone).date().isoformat()
            received = envelope.get('received_at') or ''
            msgfolder = root / local_day / f'чат-{key[0]}' / f'сообщение-{key[1]}'
            status_path = root / '_состояние' / 'файлы' / f'{uid}.json'
            status = None
            if status_path.exists():
                raw_status = json.loads(status_path.read_text(encoding='utf-8'))
                status = {k: raw_status.get(k) for k in ('state', 'path', 'sha256', 'actual_sha256', 'expected_size', 'reason')}
            elif any(field in msg for field in MEDIA_FIELDS):
                status = {'state': 'pending', 'reason': 'Вложение ещё не обработано сборщиком'}
            if status and status.get('state') == 'saved':
                try:
                    name = status.get('path')
                    if not isinstance(name, str) or not name:
                        raise ValueError('нет пути к файлу')
                    target = (root / name).resolve()
                    if root not in target.parents or not target.is_file():
                        raise ValueError('сохранённый файл отсутствует или путь вне архива')
                    actual = file_digest(target)
                    expected_hash = status.get('sha256')
                    if not expected_hash or actual != expected_hash:
                        raise ValueError('контрольная сумма отсутствует или не совпадает')
                    size = status.get('expected_size')
                    if isinstance(size, int) and target.stat().st_size != size:
                        raise ValueError('размер файла не совпадает с ожидаемым')
                    status['actual_sha256'] = actual
                except (OSError, ValueError) as exc:
                    status['state'] = 'corrupt'
                    status['reason'] = str(exc)
            record = messages.setdefault(key, {'chat_id': key[0], 'message_id': key[1], 'day': local_day,
                'date': date, 'folder': str(msgfolder), 'versions': [], 'edges': set(), 'albums': set(), 'unknown_references': []})
            record['versions'].append({'update_id': uid, 'kind': kind, 'received_at': received,
                                       'message': msg, 'event_digest': digest(update), 'file_status': status})
            reply = msg.get('reply_to_message') or {}
            if isinstance(reply.get('message_id'), int):
                reply_chat = reply.get('chat')
                reply_chat_id = reply_chat.get('id') if isinstance(reply_chat, dict) else key[0]
                if isinstance(reply_chat_id, int) and not isinstance(reply_chat_id, bool):
                    record['edges'].add((reply_chat_id, reply['message_id']))
            external = msg.get('external_reply') or {}
            ext_chat = external.get('chat') or {}
            if isinstance(ext_chat.get('id'), int) and isinstance(external.get('message_id'), int):
                record['edges'].add((ext_chat['id'], external['message_id']))
            elif external:
                record['unknown_references'].append({'update_id': uid, 'reason': 'Внешний ответ: оригинал не определён'})
            origin = msg.get('forward_origin') or {}
            source = origin.get('chat') or {}
            if origin.get('type') == 'channel' and isinstance(source.get('id'), int) and isinstance(origin.get('message_id'), int):
                record['edges'].add((source['id'], origin['message_id']))
            if msg.get('media_group_id') is not None:
                record['albums'].add((key[0], str(msg['media_group_id'])))
        except (OSError, ValueError, TypeError, KeyError, OverflowError) as exc:
            warnings.append(f'{path.name}: {type(exc).__name__}')
    # A connected context includes explicit links (including descendants), and each
    # Telegram album; disconnected/unobserved source messages are not invented.
    adjacency = {key: set() for key in messages}
    album_groups = {}
    for key, record in messages.items():
        for other in record['edges']:
            if other in messages and other != key:
                adjacency[key].add(other)
                adjacency[other].add(key)
        for album in record['albums']:
            album_groups.setdefault(album, set()).add(key)
    for group in album_groups.values():
        if len(group) > 1:
            anchor = min(group)
            for other in group - {anchor}:
                adjacency[anchor].add(other)
                adjacency[other].add(anchor)
    components = {}
    for key in sorted(messages):
        if key in components:
            continue
        seen, todo = set(), [key]
        while todo:
            current = todo.pop()
            if current in seen:
                continue
            seen.add(current)
            todo.extend(adjacency[current] - seen)
        member_data = []
        component_receipts = []
        problems = []
        for member in sorted(seen):
            record = messages[member]
            for missing in sorted(record['edges']):
                if missing not in messages:
                    problems.append({'type': 'missing_parent', 'message': member, 'parent': missing})
            for unknown in record['unknown_references']:
                problems.append({'type': 'unknown_parent', 'message': member, **unknown})
            for version in record['versions']:
                status = version['file_status']
                if status and status.get('state') != 'saved':
                    problems.append({'type': 'attachment', 'message': member, 'update_id': version['update_id'], 'state': status.get('state') or 'unknown', 'reason': status.get('reason')})
            attachments = []
            folder = Path(record['folder']) / 'вложения'
            if folder.is_dir():
                for path in sorted(folder.iterdir()):
                    if path.is_file() and not path.name.startswith('.tmp-'):
                        try:
                            attachments.append({'name': path.name, 'sha256': file_digest(path)})
                        except OSError as exc:
                            warnings.append(f'{path}: {type(exc).__name__}')
                            attachments.append({'name': path.name, 'error': type(exc).__name__})
            versions = sorted(record['versions'], key=lambda v: (v['received_at'], v['update_id']))
            component_receipts.extend(v['received_at'] for v in versions if v['received_at'])
            member_data.append({'key': member, 'events': [{'update_id': v['update_id'],
                'event_digest': v['event_digest'], 'file_status': v['file_status']} for v in versions],
                'attachments': attachments})
        fp = digest(member_data)
        for member in seen:
            components[member] = (sorted(seen), fp, sorted(set(component_receipts)), problems)
    for key, record in messages.items():
        record['versions'].sort(key=lambda v: (v['received_at'], v['update_id']))
        # Delivery order is not version order: a delayed original must not
        # supersede an edit already received. Telegram edit_date is authoritative
        # when available; update_id breaks timestamp ties.
        def version_order(v):
            message = v['message']
            edited = v['kind'].startswith('edited_')
            edited_at = message.get('edit_date')
            moment = edited_at if edited and isinstance(edited_at, int) else 0
            return int(edited), moment, v['update_id']
        latest = max(record['versions'], key=version_order)
        msg = latest['message']
        record['latest_update_id'] = latest['update_id']
        record['latest_received_at'] = max(v['received_at'] for v in record['versions'])
        record['chat_title'] = msg.get('chat', {}).get('title') or msg.get('chat', {}).get('username') or ''
        record['text'] = msg.get('text') if msg.get('text') is not None else msg.get('caption')
        record['file_status'] = latest['file_status']
        record['context_members'], record['fingerprint'], record['context_received_at'], record['problems'] = components[key]
        record['unavailable_references'] = sorted(other for other in record['edges'] if other not in messages)
        del record['versions'], record['edges'], record['albums'], record['unknown_references']
    return messages, warnings


class Ledger:
    def __init__(self, path):
        self.path = Path(path).expanduser().resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if not self.path.exists():
            try:
                fd = os.open(str(self.path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            except FileExistsError:
                pass
            else:
                os.close(fd)
        self.db = sqlite3.connect(str(self.path), timeout=15, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.executescript('''
        CREATE TABLE IF NOT EXISTS decisions (
          chat_id INTEGER NOT NULL, message_id INTEGER NOT NULL, status TEXT NOT NULL,
          fingerprint TEXT NOT NULL, note TEXT NOT NULL, actor TEXT NOT NULL, at TEXT NOT NULL,
          PRIMARY KEY(chat_id,message_id));
        CREATE TABLE IF NOT EXISTS claims (
          chat_id INTEGER NOT NULL, message_id INTEGER NOT NULL, token TEXT NOT NULL,
          owner TEXT NOT NULL, fingerprint TEXT NOT NULL, expires REAL NOT NULL,
          PRIMARY KEY(chat_id,message_id));
        CREATE TABLE IF NOT EXISTS history (
          id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id INTEGER NOT NULL, message_id INTEGER NOT NULL,
          action TEXT NOT NULL, fingerprint TEXT NOT NULL, note TEXT NOT NULL, actor TEXT NOT NULL, at TEXT NOT NULL);
        ''')

    def close(self):
        self.db.close()

    @staticmethod
    def now():
        return dt.datetime.now(dt.timezone.utc)

    def status(self, key, fingerprint):
        row = self.db.execute('SELECT * FROM decisions WHERE chat_id=? AND message_id=?', key).fetchone()
        claim = self.db.execute('SELECT owner,expires,fingerprint FROM claims WHERE chat_id=? AND message_id=?', key).fetchone()
        previous = dict(row) if row else None
        changed = bool(row and row['fingerprint'] != fingerprint)
        if claim and claim['expires'] > self.now().timestamp():
            changed = changed or claim['fingerprint'] != fingerprint
            status = 'in_progress'
            owner = claim['owner']
        else:
            status = ('changed' if changed else row['status']) if row else 'new'
            owner = None
        return {'status': status, 'context_changed': changed, 'owner': owner, 'last_decision': previous}

    def claim(self, key, fingerprint, owner, lease_seconds=900, members=None):
        if not owner.strip() or not 1 <= lease_seconds <= 86400:
            raise ValueError('Укажите владельца и срок захвата от 1 до 86400 секунд')
        now = self.now()
        members = sorted(set(members or [key]))
        if key not in members:
            raise ValueError('Сообщение отсутствует в захватываемом контексте')
        self.db.execute('BEGIN IMMEDIATE')
        try:
            for member in members:
                existing = self.db.execute('SELECT owner,expires FROM claims WHERE chat_id=? AND message_id=?', member).fetchone()
                if existing and existing['expires'] > now.timestamp():
                    raise ValueError('Сообщение или связанная цепочка уже в работе у другого исполнителя')
            token = secrets.token_urlsafe(24)
            for member in members:
                self.db.execute('INSERT OR REPLACE INTO claims VALUES (?,?,?,?,?,?)',
                                (*member, token, owner, fingerprint, now.timestamp() + lease_seconds))
                self.db.execute('INSERT INTO history(chat_id,message_id,action,fingerprint,note,actor,at) VALUES (?,?,?,?,?,?,?)',
                                (*member, 'claim', fingerprint, '', owner, now.isoformat()))
            self.db.execute('COMMIT')
            return token
        except Exception:
            self.db.execute('ROLLBACK')
            raise

    def finish(self, key, token, current_fingerprint, status, note, problems=None):
        if status not in RESULTS:
            raise ValueError('Недопустимый статус решения')
        if not note.strip():
            raise ValueError('Укажите результат или причину решения')
        if status == 'analyzed' and problems:
            raise ValueError('Контекст неполон или файлы не готовы; используйте needs_review или skipped с объяснением')
        self.db.execute('BEGIN IMMEDIATE')
        try:
            claim = self.db.execute('SELECT * FROM claims WHERE chat_id=? AND message_id=?', key).fetchone()
            if not claim or not secrets.compare_digest(claim['token'], token) or claim['expires'] <= self.now().timestamp():
                raise ValueError('Захват отсутствует, истёк или принадлежит другому исполнителю')
            if claim['fingerprint'] != current_fingerprint:
                raise ValueError('Контекст изменился после захвата: необходимо прочитать его снова')
            now = self.now().isoformat()
            members = self.db.execute('SELECT chat_id,message_id FROM claims WHERE token=?', (token,)).fetchall()
            for member in members:
                member_key = (member['chat_id'], member['message_id'])
                self.db.execute('INSERT OR REPLACE INTO decisions VALUES (?,?,?,?,?,?,?)',
                                (*member_key, status, current_fingerprint, note, claim['owner'], now))
                self.db.execute('INSERT INTO history(chat_id,message_id,action,fingerprint,note,actor,at) VALUES (?,?,?,?,?,?,?)',
                                (*member_key, status, current_fingerprint, note, claim['owner'], now))
            self.db.execute('DELETE FROM claims WHERE token=?', (token,))
            self.db.execute('COMMIT')
        except Exception:
            self.db.execute('ROLLBACK')
            raise

    def release(self, key, token):
        self.db.execute('BEGIN IMMEDIATE')
        try:
            claim = self.db.execute('SELECT * FROM claims WHERE chat_id=? AND message_id=?', key).fetchone()
            if not claim or not secrets.compare_digest(claim['token'], token):
                raise ValueError('Захват отсутствует или принадлежит другому исполнителю')
            members = self.db.execute('SELECT chat_id,message_id FROM claims WHERE token=?', (token,)).fetchall()
            for member in members:
                self.db.execute('INSERT INTO history(chat_id,message_id,action,fingerprint,note,actor,at) VALUES (?,?,?,?,?,?,?)',
                                (member['chat_id'], member['message_id'], 'release', claim['fingerprint'], '', claim['owner'], self.now().isoformat()))
            self.db.execute('DELETE FROM claims WHERE token=?', (token,))
            self.db.execute('COMMIT')
        except Exception:
            self.db.execute('ROLLBACK')
            raise

    def history(self, key):
        return [dict(row) for row in self.db.execute('SELECT * FROM history WHERE chat_id=? AND message_id=? ORDER BY id', key)]


def iso_day(value):
    try:
        return dt.date.fromisoformat(value).isoformat()
    except ValueError as exc:
        raise argparse.ArgumentTypeError('Дата должна быть в формате ГГГГ-ММ-ДД') from exc


def main(argv=None):
    home = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(description='Учёт анализа архива Telegram; исходники не изменяются')
    parser.add_argument('--data', default=os.getenv('COLLECTOR_DATA_DIR', str(home / 'data')))
    parser.add_argument('--db', default=os.getenv('COLLECTOR_ANALYSIS_DB', str(home / 'analysis-state' / 'analysis.sqlite3')))
    parser.add_argument('--timezone', default=os.getenv('COLLECTOR_TIMEZONE', 'Europe/Podgorica'))
    sub = parser.add_subparsers(dest='command', required=True)
    listing = sub.add_parser('list', help='Список и состояние анализа')
    listing.add_argument('--from-date', type=iso_day)
    listing.add_argument('--to-date', type=iso_day)
    listing.add_argument('--received-from', type=iso_day)
    listing.add_argument('--received-to', type=iso_day)
    listing.add_argument('--chat', type=int, action='append')
    listing.add_argument('--status', choices=('new', 'in_progress', 'needs_review', 'analyzed', 'skipped', 'changed'))
    for name in ('show', 'claim', 'finish', 'release', 'history'):
        p = sub.add_parser(name)
        p.add_argument('--chat', type=int, required=True)
        p.add_argument('--message', type=int, required=True)
        if name == 'claim':
            p.add_argument('--owner', required=True)
            p.add_argument('--fingerprint', required=True, help='Отпечаток из list или show')
            p.add_argument('--lease-seconds', type=int, default=900)
        if name in ('finish', 'release'):
            p.add_argument('--token', required=True, help='Токен захвата из claim')
        if name == 'finish':
            p.add_argument('--status', required=True, choices=RESULTS)
            p.add_argument('--note', required=True, help='Результат или причина; текст либо @путь к UTF-8 файлу')
    args = parser.parse_args(argv)
    zone = ZoneInfo(args.timezone)
    data_path = Path(args.data).expanduser().resolve()
    db_path = Path(args.db).expanduser().resolve()
    if data_path == db_path or data_path in db_path.parents:
        raise ValueError('База анализа должна находиться вне каталога исходного архива')
    archive, warnings = snapshot(data_path, zone)
    ledger = Ledger(db_path)
    ledger.db.execute('CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL)')
    ledger.db.execute('INSERT OR IGNORE INTO metadata VALUES (?,?)', ('archive_path', str(data_path)))
    archive_binding = ledger.db.execute('SELECT value FROM metadata WHERE key=?', ('archive_path',)).fetchone()['value']
    if archive_binding != str(data_path):
        ledger.close()
        raise ValueError('База анализа привязана к другому архиву; укажите отдельный --db')
    try:
        if args.command == 'list':
            if args.from_date and args.to_date and args.from_date > args.to_date:
                raise ValueError('Начало периода сообщений позже конца')
            if args.received_from and args.received_to and args.received_from > args.received_to:
                raise ValueError('Начало периода получения позже конца')
            results = []
            for key, record in archive.items():
                received_days = []
                for received in record['context_received_at']:
                    try:
                        received_days.append(dt.datetime.fromisoformat(received.replace('Z', '+00:00')).astimezone(zone).date().isoformat())
                    except ValueError:
                        pass
                if args.from_date and record['day'] < args.from_date or args.to_date and record['day'] > args.to_date:
                    continue
                if (args.received_from or args.received_to) and not any(
                        (not args.received_from or day >= args.received_from) and
                        (not args.received_to or day <= args.received_to) for day in received_days):
                    continue
                if args.chat and key[0] not in args.chat:
                    continue
                result = {**record, **ledger.status(key, record['fingerprint'])}
                if not args.status or result['status'] == args.status:
                    results.append(result)
            results.sort(key=lambda r: (r['date'], r['chat_id'], r['message_id']))
            output = {'items': results, 'warnings': warnings, 'coverage': 'Неизвестна: отсутствие событий не подтверждает полноту сбора'}
        else:
            key = args.chat, args.message
            if args.command == 'history':
                output = {'history': ledger.history(key), 'warnings': warnings}
            else:
                if key not in archive:
                    raise ValueError('Сообщение не найдено в архиве')
                record = archive[key]
                if warnings and args.command in ('claim', 'finish'):
                    raise ValueError('Архив содержит нечитаемые события; исправьте их до принятия решения: ' + '; '.join(warnings))
                if args.command == 'show':
                    output = {'item': {**record, **ledger.status(key, record['fingerprint'])}, 'warnings': warnings}
                elif args.command == 'claim':
                    if args.fingerprint != record['fingerprint']:
                        raise ValueError('Контекст изменился; обновите список и прочитайте сообщение')
                    output = {'token': ledger.claim(key, record['fingerprint'], args.owner, args.lease_seconds, record['context_members']), 'fingerprint': record['fingerprint']}
                elif args.command == 'finish':
                    note = Path(args.note[1:]).read_text(encoding='utf-8') if args.note.startswith('@') else args.note
                    ledger.finish(key, args.token, record['fingerprint'], args.status, note, record['problems'])
                    output = {'status': args.status, 'fingerprint': record['fingerprint']}
                else:
                    ledger.release(key, args.token)
                    output = {'released': True}
        print(json.dumps(output, ensure_ascii=False, indent=2))
        return 0
    finally:
        ledger.close()


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (OSError, ValueError, sqlite3.Error) as exc:
        print(f'Ошибка: {exc}', file=sys.stderr)
        sys.exit(1)
