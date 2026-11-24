"""Read-only, namespace-scoped projections of collector events and attachments."""
import base64
import datetime as dt
import errno
import hashlib
import os
import re
import stat
import tempfile
from uuid import UUID, uuid5

from starlette.datastructures import QueryParams

import platform_pg_telegram as telegram
import platform_pg_telegram_archive as archive
import platform_pg_telegram_bindings as bindings
import platform_pg_chats as chats

MAX_FILE = 20 * 1024 * 1024
KINDS = ('message', 'edited_message', 'channel_post', 'edited_channel_post')
MEDIA = ('document', 'photo', 'video', 'audio', 'voice', 'video_note', 'animation', 'sticker')
UNSUPPORTED = ('paid_media', 'live_photo', 'game', 'invoice', 'dice', 'story')


def _id(namespace, kind, value):
    return str(uuid5(UUID(namespace), f'{kind}:{value}'))


def _ns(value):
    if not archive._uuid(value):
        raise telegram.TelegramError(422, 'invalid_request')
    return value


def _query(query, allowed, required):
    if set(query) - allowed or not required <= set(query) or any(len(query.getlist(k)) != 1 for k in query):
        raise telegram.TelegramError(422, 'invalid_request')
    _ns(query['archive_namespace'])


def _limit(value, maximum):
    if not value.isascii() or not value.isdigit() or not 1 <= int(value) <= maximum:
        raise telegram.TelegramError(422, 'invalid_request')
    return int(value)


def _cursor_decode(value, filters):
    try:
        token = archive.decode_cursor(value)
        if not isinstance(token, dict) or set(token) != {'filters', 'after'} or token['filters'] != filters:
            raise ValueError()
        return token['after']
    except (ValueError, TypeError, UnicodeError):
        raise telegram.TelegramError(422, 'invalid_cursor') from None


def _cursor(filters, after):
    return base64.urlsafe_b64encode(archive._canonical({'filters': filters, 'after': after})).decode().rstrip('=')


def _item(namespace):
    try:
        items = archive.registry()
    except (archive.ArchiveError, OSError, ValueError, TypeError):
        raise telegram.TelegramError(503, 'archive_unavailable') from None
    item = next((item for item in items if item['archive_namespace'] == namespace), None)
    if item is None:
        raise telegram.TelegramError(404, 'archive_item_not_found')
    if item['access'] != 'available':
        raise telegram.TelegramError(503, 'archive_unavailable')
    return item


def _timestamp(value):
    if not archive._tg_id(value):
        return None
    try:
        return dt.datetime.fromtimestamp(value, dt.timezone.utc).isoformat(timespec='seconds')
    except (ValueError, OverflowError, OSError):
        return None


def _state(root, update_id):
    try:
        state = archive._open_dir('_состояние', parent=root)
        try:
            directory = archive._open_dir('файлы', parent=state)
            try:
                value = archive._read(directory, str(update_id) + '.json', 65536)
            finally:
                os.close(directory)
        finally:
            os.close(state)
    except FileNotFoundError:
        return None
    if not isinstance(value, dict) or type(value.get('update_id')) is not int or value['update_id'] != update_id or value.get('state') not in ('saved', 'pending', 'error', 'unavailable', 'corrupt', 'unsupported'):
        raise archive.ArchiveError('invalid file state')
    return value


def _media(message):
    for kind in MEDIA:
        value = message.get(kind)
        if not value:
            continue
        if kind == 'photo':
            if not isinstance(value, list) or not value or any(not isinstance(v, dict) for v in value):
                raise archive.ArchiveError('invalid photo')
            value = max(value, key=lambda v: (v.get('width', 0) * v.get('height', 0), v.get('file_size', 0)))
        if not isinstance(value, dict):
            raise archive.ArchiveError('invalid media')
        return kind, value
    return None


def _name(value, kind):
    if not isinstance(value, str):
        value = kind
    value = value.replace('\\', '/').split('/')[-1]
    value = re.sub(r'[\x00-\x1f\x7f/]', '_', value).strip(' .')
    return (value or 'file')[:180]


def _file_data(root, state, *, copy=False):
    path, digest, expected = state.get('path'), state.get('sha256'), state.get('expected_size')
    if not isinstance(path, str) or not path or path.startswith('/') or '\\' in path or any(x in ('', '.', '..') for x in path.split('/')):
        return 'corrupt', None, None
    if not isinstance(digest, str) or not re.fullmatch(r'[0-9a-f]{64}', digest):
        return 'corrupt', None, None
    if expected is not None and (type(expected) is not int or expected < 0 or expected > MAX_FILE):
        return 'corrupt', None, None
    dirs = []
    file_fd = None
    output = None
    try:
        parent = root
        parts = path.split('/')
        for part in parts[:-1]:
            parent = archive._open_dir(part, parent=parent)
            dirs.append(parent)
        file_fd = os.open(parts[-1], os.O_RDONLY | os.O_NONBLOCK | getattr(os, 'O_NOFOLLOW', 0), dir_fd=parent)
        before = os.fstat(file_fd)
        if not stat.S_ISREG(before.st_mode) or before.st_size <= 0 or before.st_size > MAX_FILE or (expected is not None and before.st_size != expected):
            return 'corrupt', None, None
        checksum = hashlib.sha256()
        output = tempfile.TemporaryFile(mode='w+b') if copy else None
        total = 0
        while True:
            chunk = os.read(file_fd, 1024 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_FILE:
                return 'corrupt', None, None
            checksum.update(chunk)
            if output is not None:
                output.write(chunk)
        after = os.fstat(file_fd)
        path_info = os.stat(parts[-1], dir_fd=parent, follow_symlinks=False)
        if (total != before.st_size or checksum.hexdigest() != digest or
                (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns, before.st_ctime_ns) !=
                (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns) or
                (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns) !=
                (path_info.st_dev, path_info.st_ino, path_info.st_size, path_info.st_mtime_ns, path_info.st_ctime_ns)):
            return 'corrupt', None, None
        if output is not None:
            output.seek(0)
            result, output = output, None
        else:
            result = None
        return 'saved', total, result
    except FileNotFoundError:
        return 'unavailable', None, None
    except OSError as exc:
        if exc.errno not in (errno.ELOOP, errno.ENOTDIR):
            raise archive.ArchiveError('file read failed') from None
        return 'corrupt', None, None
    except (ValueError, TypeError):
        return 'corrupt', None, None
    finally:
        if output is not None:
            output.close()
        if file_fd is not None:
            os.close(file_fd)
        for fd in reversed(dirs):
            os.close(fd)


def _file(root, namespace, uid, message):
    media = _media(message)
    state = _state(root, uid)
    if media is None:
        if any(k in message for k in UNSUPPORTED) or (state and state['state'] == 'unsupported'):
            return [{'file_id': None, 'file_version_ref': None, 'name': None, 'mime_type': None,
                     'size_bytes': None, 'sha256': None, 'state': 'unsupported'}]
        return []
    kind, obj = media
    if state and state['state'] == 'unsupported':
        return [{'file_id': None, 'file_version_ref': None, 'name': None, 'mime_type': None,
                 'size_bytes': None, 'sha256': None, 'state': 'unsupported'}]
    name = _name(obj.get('file_name') or (state or {}).get('original_name'), kind)
    mime = obj.get('mime_type')
    if not isinstance(mime, str) or not re.fullmatch(r"[A-Za-z0-9!#$&^_.+-]{1,127}/[A-Za-z0-9!#$&^_.+-]{1,127}", mime):
        mime = None
    status = state['state'] if state else 'pending'
    size, checksum = None, None
    if status == 'saved':
        status, size, _ = _file_data(root, state)
        if status == 'saved':
            checksum = state['sha256']
            if _state(root, uid) != state:
                status, size, checksum = 'pending', None, None
    marker = checksum if status == 'saved' else 'missing' if status in ('error', 'unavailable') else status
    return [{'file_id': _id(namespace, 'file', uid), 'file_version_ref': _id(namespace, 'file-version', f'{uid}:{marker}'),
             'name': name, 'mime_type': mime, 'size_bytes': size, 'sha256': checksum, 'state': status}]


def _conflicts(root, events):
    try:
        state = archive._open_dir('_состояние', parent=root)
        try:
            directory = archive._open_dir('конфликты', parent=state)
        finally:
            os.close(state)
    except FileNotFoundError:
        return {}
    try:
        names = os.listdir(directory)
        if len(names) > archive.MAX_ENTRIES:
            raise archive.ArchiveError('too many conflicts')
        result = {}
        for name in names:
            match = re.fullmatch(r'([0-9]+)-([0-9a-f]{64})\.json', name)
            if not match:
                continue
            uid = int(match.group(1))
            proof = archive._read(directory, name, archive.MAX_STORED_EVENT)
            original = events.get(uid)
            if not original or not isinstance(proof, dict) or proof.get('update_id') != uid or not isinstance(proof.get('update'), dict) or proof['update'].get('update_id') != uid:
                raise archive.ArchiveError('invalid conflict')
            original_json = archive._canonical(original['update'])
            incoming = archive._canonical(proof['update'])
            if len(incoming) > archive.MAX_CANONICAL_EVENT:
                raise archive.ArchiveError('update too large')
            original_hash = hashlib.sha256(original_json).hexdigest()
            incoming_hash = hashlib.sha256(incoming).hexdigest()
            received = archive._instant(proof.get('received_at'))
            if (proof.get('original_sha256') != original_hash or proof.get('incoming_sha256') != incoming_hash
                    or match.group(2) != incoming_hash or not received):
                raise archive.ArchiveError('invalid conflict proof')
            result.setdefault(uid, []).append({'sha256': incoming_hash, 'received_at': received,
                                               'update_json': incoming.decode('utf-8')})
        for entries in result.values():
            entries.sort(key=lambda v: v['sha256'])
        return result
    finally:
        os.close(directory)


def _events(root):
    try:
        directory = archive._open_dir('_события', parent=root)
    except FileNotFoundError:
        return {}
    try:
        names = os.listdir(directory)
        if len(names) > archive.MAX_ENTRIES:
            raise archive.ArchiveError('too many events')
        result = {}
        for name in names:
            if not re.fullmatch(r'[0-9]+\.json', name):
                continue
            event = archive._read(directory, name, archive.MAX_STORED_EVENT)
            if not isinstance(event, dict) or not isinstance(event.get('update'), dict):
                raise archive.ArchiveError('invalid event')
            uid = event['update'].get('update_id')
            if len(archive._canonical(event['update'])) > archive.MAX_CANONICAL_EVENT:
                raise archive.ArchiveError('update too large')
            if not archive._tg_id(uid) or uid < 0 or name != str(uid) + '.json' or not archive._instant(event.get('received_at')):
                raise archive.ArchiveError('invalid event')
            archive._chat_message(event['update'])
            result[uid] = event
        return result
    finally:
        os.close(directory)


def _author(message):
    sender = message.get('sender_chat') or message.get('from')
    if not isinstance(sender, dict):
        return None
    title = sender.get('title')
    if isinstance(title, str) and title:
        return title
    name = ' '.join(v for v in (sender.get('first_name'), sender.get('last_name')) if isinstance(v, str) and v)
    return name or ('@' + sender['username'] if isinstance(sender.get('username'), str) and sender['username'] else None)


def _project(item, bot_id, chat_id):
    namespace = item['archive_namespace']
    root = archive._open_dir(item['root'])
    try:
        events = _events(root)
        conflicts = _conflicts(root, events)
        for uid, alternatives in conflicts.items():
            original = archive._chat_message(events[uid]['update'])
            for alternative in alternatives:
                message = archive._chat_message(archive._decode(alternative['update_json'].encode('utf-8')))
                if message and message['chat']['id'] == chat_id and (not original or original['chat']['id'] != chat_id):
                    raise telegram.TelegramError(409, 'archive_collision')
        rows = []
        for uid, envelope in events.items():
            update = envelope['update']
            message = archive._chat_message(update)
            if message is None or message['chat']['id'] != chat_id:
                continue
            kind = next(k for k in KINDS if k in update)
            message_id = message['message_id']
            original_at, edit_at = _timestamp(message.get('date')), _timestamp(message.get('edit_date'))
            provenance = archive._identity(root, envelope, namespace, bot_id)
            provenance = {key: provenance[key] for key in ('identity', 'observer_bot_id', 'run_id')}
            text = message.get('text') if message.get('text') is not None else message.get('caption')
            if text is not None and not isinstance(text, str):
                raise archive.ArchiveError('invalid text')
            reply = message.get('reply_to_message')
            reply_id = reply.get('message_id') if isinstance(reply, dict) else None
            if not archive._tg_id(reply_id) or reply_id <= 0:
                reply_id = None
            group = message.get('media_group_id')
            if not isinstance(group, str):
                group = None
            files = _file(root, namespace, uid, message)
            row = {'observation_id': _id(namespace, 'version', uid), 'message_ref': _id(namespace, 'message', f'{chat_id}:{message_id}'),
                   'archive_namespace': namespace, 'telegram_chat_id': str(chat_id), 'message_id': str(message_id), 'update_id': str(uid),
                   'event_kind': kind, 'revision': '', 'original_at': original_at, 'edit_at': edit_at,
                   'received_at': envelope['received_at'], 'current_version': False, 'current_version_confidence': 'confirmed_order',
                   'conflict': 'detected' if uid in conflicts else 'none_observed', 'provenance': provenance,
                   'author': _author(message), 'text': text, 'reply_message_id': str(reply_id) if reply_id is not None else None,
                   'media_group_id': group, 'files': files, 'completeness': 'partial'}
            order_time = original_at or envelope['received_at']
            instant = dt.datetime.fromisoformat(order_time.replace('Z', '+00:00')).astimezone(dt.timezone.utc)
            delta = instant - dt.datetime(1970, 1, 1, tzinfo=dt.timezone.utc)
            order_timestamp = ((delta.days * 86400 + delta.seconds) * 1000000 + delta.microseconds)
            edit_number = message.get('edit_date') if edit_at else 0
            key = [order_timestamp, message_id, chat_id, int(kind.startswith('edited_')), edit_number, uid]
            rows.append((key, row, envelope))
        groups = {}
        for key, row, envelope in rows:
            groups.setdefault(row['message_ref'], []).append((key, row, envelope))
        for group in groups.values():
            latest = max(group, key=lambda r: (r[0][3], r[0][4], r[0][5]))
            latest[1]['current_version'] = True
            uncertain = any((row['event_kind'].startswith('edited_') and row['edit_at'] is None) or row['conflict'] == 'detected'
                            for _, row, _ in group)
            uncertain = uncertain or len({row['original_at'] for _, row, _ in group}) > 1 or sum(not row['event_kind'].startswith('edited_') for _, row, _ in group) > 1
            if uncertain:
                for _, row, _ in group:
                    row['current_version_confidence'] = 'preliminary'
        for _, row, envelope in rows:
            row['revision'] = hashlib.sha256(archive._canonical({'event': envelope, 'files': row['files'],
                    'conflict': row['conflict'], 'current_version': row['current_version'],
                    'current_version_confidence': row['current_version_confidence']})).hexdigest()
        rows.sort(key=lambda row: row[0])
        return rows
    finally:
        os.close(root)


async def list_messages(session_factory, binding_id, query):
    import asyncio
    if not archive._uuid(binding_id):
        raise telegram.TelegramError(422, 'invalid_request')
    _query(query, {'archive_namespace', 'limit', 'cursor', 'date_from', 'date_to'}, {'archive_namespace'})
    namespace = query['archive_namespace']
    item = await asyncio.to_thread(_item, namespace)
    limit = _limit(query.get('limit', '50'), 100)
    filters = {'binding_id': binding_id, 'archive_namespace': namespace, 'limit': limit,
               'date_from': query.get('date_from'), 'date_to': query.get('date_to')}
    dates = []
    for value in (filters['date_from'], filters['date_to']):
        try:
            if value is not None and (not re.fullmatch(r'\d{4}-\d{2}-\d{2}', value) or dt.date.fromisoformat(value).isoformat() != value):
                raise ValueError()
            dates.append(dt.date.fromisoformat(value) if value else None)
        except ValueError:
            raise telegram.TelegramError(422, 'invalid_request') from None
    if dates[0] and dates[1] and dates[0] > dates[1]:
        raise telegram.TelegramError(422, 'invalid_request')
    after = None
    if query.get('cursor') is not None:
        after = _cursor_decode(query['cursor'], filters)
        if not isinstance(after, list) or len(after) != 6 or any(type(v) is not int for v in after):
            raise telegram.TelegramError(422, 'invalid_cursor')
    options = {'scope': 'all', 'archive_namespace': namespace, 'limit': '100'}
    matches = []
    while True:
        page = await bindings.list_bindings(session_factory, QueryParams(options))
        matches.extend(row for row in page['items'] if row['binding_id'] == binding_id)
        if not page['next_cursor']:
            break
        options['cursor'] = page['next_cursor']
    if len(matches) != 1:
        raise telegram.TelegramError(409 if len(matches) > 1 else 404, 'binding_conflict' if matches else 'archive_item_not_found')
    chat_id = int(matches[0]['telegram_chat_id'])
    async with session_factory() as session:
        from sqlalchemy import text
        await chats.pin_schema(session)
        bot_id = await session.scalar(text('SELECT bot_id FROM telegram_bot_settings'))
    try:
        rows = await asyncio.to_thread(_project, item, bot_id, chat_id)
    except (archive.ArchiveError, OSError, ValueError, TypeError, UnicodeError):
        raise telegram.TelegramError(503, 'archive_unavailable') from None
    filtered = []
    for key, row, _ in rows:
        day = (dt.datetime(1970, 1, 1, tzinfo=dt.timezone.utc) + dt.timedelta(microseconds=key[0])).date()
        if (dates[0] and day < dates[0]) or (dates[1] and day > dates[1]) or (after is not None and key <= after):
            continue
        filtered.append((key, row))
    page = filtered[:limit]
    return {'items': [row for _, row in page], 'next_cursor': _cursor(filters, page[-1][0]) if len(filtered) > limit else None,
            'coverage': 'partial'}


def _find(item, observation_id):
    if not archive._uuid(observation_id):
        raise telegram.TelegramError(422, 'invalid_request')
    root = archive._open_dir(item['root'])
    try:
        events = _events(root)
        matches = [uid for uid in events if _id(item['archive_namespace'], 'version', uid) == observation_id]
        if len(matches) != 1:
            raise telegram.TelegramError(409 if matches else 404, 'archive_collision' if matches else 'archive_item_not_found')
        uid = matches[0]
        return root, uid, events
    except BaseException:
        os.close(root)
        raise


def conflicts(observation_id, query):
    _query(query, {'archive_namespace', 'limit', 'cursor'}, {'archive_namespace'})
    item = _item(query['archive_namespace'])
    limit = _limit(query.get('limit', '50'), 50)
    filters = {'archive_namespace': item['archive_namespace'], 'observation_id': observation_id, 'limit': limit}
    after = _cursor_decode(query['cursor'], filters) if query.get('cursor') is not None else ''
    if not isinstance(after, str) or (after and not re.fullmatch(r'[0-9a-f]{64}', after)):
        raise telegram.TelegramError(422, 'invalid_cursor')
    try:
        root, uid, events = _find(item, observation_id)
        try:
            proofs = _conflicts(root, events).get(uid, [])
            if not proofs:
                raise telegram.TelegramError(404, 'archive_item_not_found')
            canonical = archive._canonical(events[uid]['update'])
            original_hash = hashlib.sha256(canonical).hexdigest()
            filtered = [proof for proof in proofs if proof['sha256'] > after]
            page = filtered[:limit]
            return {'original_sha256': original_hash, 'original_update_json': canonical.decode('utf-8'),
                    'alternatives': page, 'next_cursor': _cursor(filters, page[-1]['sha256']) if len(filtered) > limit else None}
        finally:
            os.close(root)
    except (archive.ArchiveError, OSError, ValueError, TypeError, UnicodeError):
        raise telegram.TelegramError(503, 'archive_unavailable') from None


def download(observation_id, file_id, query):
    _query(query, {'archive_namespace', 'file_version_ref'}, {'archive_namespace', 'file_version_ref'})
    if not archive._uuid(file_id) or not archive._uuid(query['file_version_ref']):
        raise telegram.TelegramError(422, 'invalid_request')
    item = _item(query['archive_namespace'])
    try:
        root, uid, events = _find(item, observation_id)
        try:
            if uid in _conflicts(root, events):
                raise telegram.TelegramError(409, 'archive_collision')
            message = archive._chat_message(events[uid]['update'])
            if message is None:
                raise telegram.TelegramError(404, 'archive_item_not_found')
            files = _file(root, item['archive_namespace'], uid, message)
            if not files or files[0]['file_id'] != file_id:
                raise telegram.TelegramError(404, 'archive_item_not_found')
            entry = files[0]
            if entry['state'] != 'saved' or entry['file_version_ref'] != query['file_version_ref']:
                raise telegram.TelegramError(409, 'file_not_available')
            state = _state(root, uid)
            status, size, data = _file_data(root, state, copy=True)
            if status != 'saved' or _state(root, uid) != state or size != entry['size_bytes'] or state.get('sha256') != entry['sha256']:
                if data:
                    data.close()
                raise telegram.TelegramError(409, 'file_not_available')
            return data, entry
        finally:
            os.close(root)
    except (archive.ArchiveError, OSError, ValueError, TypeError, UnicodeError):
        raise telegram.TelegramError(503, 'archive_unavailable') from None
