"""Build disposable, human-readable views from the collector's original events.

The archive is authoritative. These views never modify an event or attachment,
never infer links between merely adjacent messages, and can be rebuilt at any time.
"""
import datetime as dt
import json
import os
from pathlib import Path
import tempfile
import urllib.parse
from collections import defaultdict


KINDS = ('message', 'edited_message', 'channel_post', 'edited_channel_post')


def _id(value):
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _one_line(value):
    return str(value or '').replace('\r', ' ').replace('\n', ' ')


def _write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, temp = tempfile.mkstemp(prefix='.tmp-', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def _link(label, source, target):
    relative = os.path.relpath(target, start=source.parent)
    url = urllib.parse.quote(relative, safe='/')
    return f'[{label}]({url})'


def _view(root, key):
    return root / '_представления' / f'чат-{key[0]}' / f'сообщение-{key[1]}.md'


def _parent(m, chat_id):
    """Return an explicitly known parent key and explanation, never guess."""
    reply = m.get('reply_to_message')
    if isinstance(reply, dict):
        message_id = _id(reply.get('message_id'))
        reply_chat = reply.get('chat')
        parent_chat = _id(reply_chat.get('id')) if isinstance(reply_chat, dict) else chat_id
        if message_id is not None and parent_chat is not None:
            return (parent_chat, message_id), 'ответ'
        return None, 'ответ: точный идентификатор недоступен'
    external = m.get('external_reply')
    if isinstance(external, dict):
        chat = external.get('chat')
        parent_chat = _id(chat.get('id')) if isinstance(chat, dict) else None
        message_id = _id(external.get('message_id'))
        if parent_chat is not None and message_id is not None:
            return (parent_chat, message_id), 'внешний ответ'
        return None, 'внешний ответ: чат или идентификатор сообщения недоступен'
    return None, None


def _origin(m):
    origin = m.get('forward_origin')
    if not isinstance(origin, dict):
        return None, None
    if origin.get('type') == 'channel':
        chat = origin.get('chat')
        chat_id = _id(chat.get('id')) if isinstance(chat, dict) else None
        message_id = _id(origin.get('message_id'))
        if chat_id is not None and message_id is not None:
            return (chat_id, message_id), ('автоматическая пересылка из канала' if m.get('is_automatic_forward') else 'переслано из канала')
    # Other origin types don't always expose a message ID. Don't construct links from names.
    return None, 'пересланное сообщение: точный источник сообщения недоступен'


def _version_sort(version):
    m, kind, uid, _ = version
    # Telegram's edit_date is the time of the edit; for equal timestamps update_id breaks ties.
    edited = kind.startswith('edited_')
    return (1 if edited else 0, _id(m.get('edit_date')) or 0, uid)


def _pretty_time(value):
    if _id(value) is None:
        return 'не указано'
    try:
        return dt.datetime.fromtimestamp(value, dt.timezone.utc).isoformat(timespec='seconds')
    except (OverflowError, OSError, ValueError):
        return 'не указано'


def rebuild(root):
    """Rebuild message and index views from persisted events.

    Returns a dict with number of messages/events and malformed event file names.
    Safe for out-of-order arrival; missing relations are reported, not invented.
    A view may temporarily link to an event while its message/files are processing.
    Caller should serialize concurrent rebuilds and run again after new events.
    """
    root = Path(root).expanduser().resolve()
    events_dir = root / '_события'
    records = defaultdict(list)
    bad = []
    events = 0
    for path in sorted(events_dir.glob('*.json')):
        try:
            envelope = json.loads(path.read_text(encoding='utf-8'))
            update = envelope['update']
            uid = _id(update.get('update_id'))
            kind = next((k for k in KINDS if isinstance(update.get(k), dict)), None)
            if uid is None:
                raise ValueError('missing update_id')
            events += 1
            if kind is None:
                continue
            m = update[kind]
            chat = m.get('chat')
            chat_id = _id(chat.get('id')) if isinstance(chat, dict) else None
            message_id = _id(m.get('message_id'))
            if chat_id is None or message_id is None:
                raise ValueError('missing message identity')
            records[(chat_id, message_id)].append((m, kind, uid, path))
        except (OSError, ValueError, KeyError, TypeError, AttributeError, json.JSONDecodeError):
            bad.append(path.name)

    # Locate already-rendered originals and edits. Never rely on mtime for identity.
    rendered = {}
    for path in root.glob('????-??-??/чат-*/сообщение-*/*.json'):
        try:
            update = json.loads(path.read_text(encoding='utf-8'))
            uid = _id(update.get('update_id'))
            if uid is not None:
                md = path.with_suffix('.md')
                rendered[uid] = md if md.is_file() else path
        except (OSError, ValueError, AttributeError):
            continue

    versions = {key: sorted(items, key=_version_sort) for key, items in records.items()}
    latest = {key: items[-1][0] for key, items in versions.items()}
    children = defaultdict(list)
    albums = defaultdict(list)
    message_groups = defaultdict(set)
    origins = defaultdict(list)
    # Relations can appear on an earlier received version and should not vanish on edit.
    parents = {}
    forwards = {}
    for key, items in versions.items():
        for m, _, _, _ in items:
            parent, description = _parent(m, key[0])
            if description:
                parents[key] = parent, description
            origin, description = _origin(m)
            if description:
                forwards[key] = origin, description
            group = m.get('media_group_id')
            if isinstance(group, str) and group:
                albums[(key[0], group)].append(key)
                message_groups[key].add(group)
        if key in parents and parents[key][0] is not None:
            children[parents[key][0]].append(key)
        if key in forwards and forwards[key][0] is not None:
            origins[forwards[key][0]].append(key)
    albums = {k: sorted(set(v)) for k, v in albums.items()}

    def reference(view_path, key):
        if key not in versions:
            return f'чат {key[0]}, сообщение {key[1]} — не найдено в архиве'
        return _link(f'чат {key[0]}, сообщение {key[1]}', view_path, _view(root, key))

    index = root / '_представления' / 'README.md'
    lines = ['# Представления сообщений', '',
             'Данные построены из полученных событий. Полнота архива и альбомов не гарантируется.',
             'Близость сообщений по времени сама по себе не означает связи.', '']
    for key in sorted(versions):
        view = _view(root, key)
        items = versions[key]
        m = latest[key]
        chat = m.get('chat') or {}
        chat_title = _one_line(chat.get('title') or chat.get('username') or 'название не указано')
        sender_chat = m.get('sender_chat') or {}
        sender_user = m.get('from') or {}
        sender_name = ' '.join(str(sender_user.get(x) or '') for x in ('first_name', 'last_name')).strip()
        groups = sorted(message_groups.get(key, ()))
        output = [f'# Сообщение {key[1]}', '', f'- Чат: {chat_title}; ID {key[0]}',
                  f'- Время сообщения UTC: {_pretty_time(m.get("date"))}',
                  f'- Отправитель-пользователь: {_one_line(sender_name) or "не указан"}; ID {_id(sender_user.get("id")) or "не указан"}',
                  f'- Отправитель-чат: {_one_line(sender_chat.get("title")) or "не указан"}; ID {_id(sender_chat.get("id")) or "не указан"}',
                  f'- Тема (ID): {_one_line(m.get("message_thread_id")) or "не указана"}',
                  '', '## Текст или подпись последней полученной версии', '']
        text = m.get('text') if m.get('text') is not None else m.get('caption')
        if text:
            output.extend('> ' + line for line in str(text).splitlines())
        else:
            output.append('Текст или подпись отсутствуют в этой версии.')
        output += ['', '## Связи', '']
        if key in parents:
            parent, description = parents[key]
            output.append('- ' + description + ': ' + (reference(view, parent) if parent else 'ссылка в исходных данных неполная'))
        if key in forwards:
            origin, description = forwards[key]
            output.append('- ' + description + ': ' + (reference(view, origin) if origin else 'ссылка в исходных данных неполная'))
        if key in children:
            output.append('- Ответы: ' + '; '.join(reference(view, child) for child in sorted(set(children[key]))))
        if key in origins:
            output.append('- Полученные пересылки: ' + '; '.join(reference(view, child) for child in sorted(set(origins[key]))))
        for group in groups:
            siblings = albums.get((key[0], group), [])
            output.append('- Альбом ' + _one_line(group) + ': ' + '; '.join(reference(view, child) for child in siblings))
            output.append('  Полученные части показаны; полнота альбома не подтверждена.')
        if key not in parents and key not in forwards and key not in children and key not in origins and not groups:
            output.append('Явных связей в полученных данных нет.')
        output += ['', '## Полученные версии и исходные события', '']
        if not any(not v[1].startswith('edited_') for v in items):
            output.append('Первоначальная версия не получена; ниже доступны только изменения.')
        for version, kind, uid, event in items:
            label = 'изменение' if kind.startswith('edited_') else 'первоначальное сообщение'
            ref = rendered.get(uid)
            source = (_link('запись и вложения', view, ref) + '; ') if ref is not None else 'запись и вложения ещё не подготовлены; '
            output.append(f'- {label}, событие {uid}, изменение UTC: {_pretty_time(version.get("edit_date"))}: '
                          + source + _link('исходное событие JSON', view, event))
        output += ['', 'Простая последовательность сообщений по времени не доказывает принадлежность файла.', '']
        _write(view, '\n'.join(output))
        lines.append('- ' + _link(f'{chat_title}, сообщение {key[1]} (чат {key[0]})', index, view)
                     + ' — ' + _pretty_time(m.get('date')))
    if bad:
        lines += ['', '## Ошибки исходных событий', '',
                  'Не удалось прочитать: ' + ', '.join(_one_line(name) for name in bad)]
    lines.append('')
    _write(index, '\n'.join(lines))
    return {'messages': len(versions), 'events': events, 'malformed': bad}
