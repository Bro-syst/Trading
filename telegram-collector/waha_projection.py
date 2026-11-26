"""Rebuildable human-readable projections of the committed WAHA events.

No attempt is made to infer short action IDs before WEBJS is verified. Raw
and metadata files are authoritative; everything produced here is disposable.
"""
import argparse
import datetime as dt
import fcntl
import hashlib
import json
import os
import re
import stat
from pathlib import Path
import tempfile
import uuid
from zoneinfo import ZoneInfo

from waha_canonical import canonical, Rejected
from waha_binding import read_binding
from waha_webhook import _sync_dir


def _replace(path, content, root):
    relative = path.relative_to(root)
    current = root
    for part in relative.parts[:-1]:
        current = current / part
        if current.is_symlink(): raise ValueError('unsafe projection directory')
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(prefix='.projection-', dir=path.parent)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, 'wb') as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
        _sync_dir(path.parent)
    finally:
        if os.path.exists(temp): os.unlink(temp)


def _safe_hash(*parts):
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()


def _read(path):
    if path.is_symlink(): raise ValueError('unsafe event reference')
    metadata = json.loads(path.read_bytes())
    expected_name = path.stem + '.raw'
    if metadata.get('raw_file') != expected_name:
        raise ValueError('invalid raw file reference')
    raw_path = path.parent / expected_name
    if raw_path.is_symlink() or not raw_path.is_file():
        raise ValueError('raw file unavailable')
    raw = raw_path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != metadata.get('raw_bytes_sha256'):
        raise ValueError('raw hash mismatch')
    if hashlib.sha256(canonical(raw, webhook=True)).hexdigest() != metadata.get('event_key'):
        raise ValueError('event hash mismatch')
    data = json.loads(raw)
    if data.get('event') != metadata.get('event') or data.get('session') != metadata.get('session'):
        raise ValueError('metadata mismatch')
    return metadata, data


_VIEW_PATH = re.compile(r'(?:[0-9]{4}-[0-9]{2}-[0-9]{2}/чат-[0-9a-f]{64}/сообщение-[0-9a-f]{64}/(?:сообщение\.(?:json|md)|вложения/[0-9a-f]{64}\.(?:bin|pdf|png|jpg|webp|mp4|mp3|ogg|txt|docx|xlsx))|_представления/(?:проблемы\.json|действия\.md))\Z')


def _view_target(root, relative):
    if not isinstance(relative, str) or not _VIEW_PATH.fullmatch(relative):
        raise ValueError('invalid projection manifest path')
    target = root / relative
    current = root
    for part in Path(relative).parts:
        current = current / part
        if current.is_symlink(): raise ValueError('unsafe projection path')
    return target


def _allocation_catalog(root, stage_root):
    catalog = stage_root / 'allocations.json'
    if catalog.is_symlink() or stage_root.is_symlink():
        raise ValueError('unsafe projection allocation catalog')
    if not catalog.exists(): return {}
    records = json.loads(catalog.read_bytes())
    if not isinstance(records, dict): raise ValueError('invalid projection allocation catalog')
    for name, record in records.items():
        if (not isinstance(name, str) or not re.fullmatch(r'[0-9a-f]{32}\.blob', name)
                or not isinstance(record, dict) or set(record) != {'dev', 'ino', 'sha256'}
                or type(record['dev']) is not int or type(record['ino']) is not int
                or not isinstance(record['sha256'], str) or not re.fullmatch('[0-9a-f]{64}', record['sha256'])):
            raise ValueError('invalid projection allocation record')
    return records


def _save_allocations(root, stage_root, records):
    _replace(stage_root / 'allocations.json', json.dumps(records, sort_keys=True).encode(), root)


def _stage_file(root, stage_root, records, content, sha):
    name = uuid.uuid4().hex + '.blob'
    stage = stage_root / name
    fd = os.open(stage, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0), 0o600)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
            info = os.fstat(stream.fileno())
        _sync_dir(stage_root)
        records[name] = {'dev': info.st_dev, 'ino': info.st_ino, 'sha256': sha}
        _save_allocations(root, stage_root, records)
    except BaseException:
        # Until the allocation record is durable, ownership cannot be proved
        # after a crash; retain any such orphan for manual inspection.
        raise
    return name


def _collect_allocations(root, stage_root, manifest):
    """Collect only explicitly recorded, unreferenced and unmodified blobs."""
    records = _allocation_catalog(root, stage_root)
    protected = {entry['name'] for mapping in (manifest.get('anchors', {}), manifest.get('staged', {}))
                 for entry in mapping.values()}
    changed = False
    for name, record in list(records.items()):
        if name in protected: continue
        path = stage_root / name
        try:
            info = path.lstat()
        except FileNotFoundError:
            del records[name]; changed = True
            continue
        if not stat.S_ISREG(info.st_mode) or (info.st_dev, info.st_ino) != (record['dev'], record['ino']):
            continue
        if hashlib.sha256(path.read_bytes()).hexdigest() != record['sha256']:
            continue
        path.unlink()
        del records[name]; changed = True
    if changed:
        _sync_dir(stage_root)
        _save_allocations(root, stage_root, records)


def _publish_views(root, output):
    """Rebuild only owned files; staged hard links prove interrupted writes."""
    control = root / '_представления' / 'проекции.json'
    stage_root = root / '_представления' / '.staging'
    if control.is_symlink() or control.parent.is_symlink() or stage_root.is_symlink():
        raise ValueError('unsafe projection manifest')
    known = {}
    anchors = {}
    manifest = None
    if control.exists():
        manifest = json.loads(control.read_bytes())
        if manifest.get('version') not in (1, 2) or manifest.get('state') not in ('current', 'building'):
            raise ValueError('invalid projection manifest')
        if manifest['version'] == 1:
            raise ValueError('legacy projection ownership needs manual inspection')
        known = manifest.get('owned')
        if not isinstance(known, dict): raise ValueError('invalid projection manifest')
        for relative, hashes in known.items():
            _view_target(root, relative)
            if not isinstance(hashes, list) or not hashes or any(not isinstance(h, str) or not re.fullmatch('[0-9a-f]{64}', h) for h in hashes):
                raise ValueError('invalid projection manifest hashes')
        anchors = manifest.get('anchors')
        if not isinstance(anchors, dict) or set(anchors) != set(known):
            raise ValueError('projection ownership anchors unavailable')
        if manifest['state'] == 'building':
            staged = manifest.get('staged')
            if not isinstance(staged, dict): raise ValueError('invalid staged projections')
            for relative, entry in staged.items():
                target = _view_target(root, relative)
                if not isinstance(entry, dict) or set(entry) != {'name', 'sha256'}:
                    raise ValueError('invalid staged projection')
                name, sha = entry['name'], entry['sha256']
                if not isinstance(name, str) or not re.fullmatch(r'[0-9a-f]{32}\.blob', name) or not isinstance(sha, str) or not re.fullmatch('[0-9a-f]{64}', sha):
                    raise ValueError('invalid staged projection')
                stage = stage_root / name
                if stage.is_symlink() or not stage.is_file():
                    raise ValueError('staged projection unavailable')
                if hashlib.sha256(stage.read_bytes()).hexdigest() != sha:
                    raise ValueError('staged projection changed')
                if target.exists():
                    if os.path.samefile(target, stage):
                        known[relative] = list(set(known.get(relative, [])) | {sha})
                        anchors[relative] = entry
                    elif relative not in anchors:
                        raise ValueError('projection conflict: interrupted target is not owned')
        for relative, entry in anchors.items():
            if not isinstance(entry, dict) or set(entry) != {'name', 'sha256'}:
                raise ValueError('invalid projection anchor')
            name, sha = entry['name'], entry['sha256']
            if not isinstance(name, str) or not re.fullmatch(r'[0-9a-f]{32}\.blob', name) or sha not in known[relative]:
                raise ValueError('invalid projection anchor')
            anchor = stage_root / name
            if anchor.is_symlink() or not anchor.is_file() or hashlib.sha256(anchor.read_bytes()).hexdigest() != sha:
                raise ValueError('projection anchor unavailable or changed')
            target = _view_target(root, relative)
            if target.exists() and not os.path.samefile(target, anchor):
                published = manifest.get('staged', {}).get(relative) if manifest['state'] == 'building' else None
                published_path = stage_root / published['name'] if published else None
                if not published_path or not os.path.samefile(target, published_path):
                    raise ValueError('projection conflict: file identity changed')
    # Once published, a verified attachment remains evidence even if its source
    # event or file later becomes unreadable. Never adopt unowned paths.
    for relative in known:
        if '/вложения/' in relative and relative not in output:
            target = _view_target(root, relative)
            if target.is_file():
                output[relative] = target.read_bytes()
    desired = {relative: hashlib.sha256(content).hexdigest() for relative, content in output.items()}
    for relative in set(known) | set(desired):
        target = _view_target(root, relative)
        if target.exists():
            if not target.is_file(): raise ValueError('projection path is not a file')
            actual = hashlib.sha256(target.read_bytes()).hexdigest()
            if actual not in set(known.get(relative, [])):
                raise ValueError('projection conflict: existing file was not generated or was modified')
    if manifest and manifest['state'] == 'current' and known == {p: [h] for p, h in desired.items()}:
        if all(_view_target(root, p).is_file() for p in desired):
            _collect_allocations(root, stage_root, manifest)
            return
    stage_root.mkdir(mode=0o700, parents=True, exist_ok=True)
    staged = {}
    allocations = _allocation_catalog(root, stage_root)
    for relative, contents in sorted(output.items()):
        name = _stage_file(root, stage_root, allocations, contents, desired[relative])
        staged[relative] = {'name': name, 'sha256': desired[relative]}
    preparing = {'version': 2, 'state': 'building', 'owned': known, 'anchors': anchors, 'staged': staged}
    _replace(control, json.dumps(preparing, ensure_ascii=False, sort_keys=True).encode(), root)
    for relative, entry in sorted(staged.items()):
        target = _view_target(root, relative)
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        stage = stage_root / entry['name']
        if not target.exists():
            os.link(stage, target)  # Exclusive: never adopt a pre-existing file.
        else:
            fd, tmp = tempfile.mkstemp(prefix='.projection-link-', dir=target.parent)
            os.close(fd); os.unlink(tmp)
            try:
                os.link(stage, tmp)
                os.replace(tmp, target)
            finally:
                if os.path.exists(tmp): os.unlink(tmp)
        _sync_dir(target.parent)
    for relative in sorted(set(known) - set(desired)):
        target = _view_target(root, relative)
        if target.exists():
            target.unlink()
            _sync_dir(target.parent)
    final = {'version': 2, 'state': 'current', 'owned': {p: [h] for p, h in desired.items()}, 'anchors': staged}
    _replace(control, json.dumps(final, ensure_ascii=False, sort_keys=True).encode(), root)
    _collect_allocations(root, stage_root, final)


def rebuild(root, timezone='Europe/Podgorica'):
    read_binding(root, timezone=timezone)
    root = Path(root).resolve()
    lock_path = root / '.projection.lock'
    if lock_path.is_symlink(): raise ValueError('unsafe projection lock')
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | getattr(os, 'O_NOFOLLOW', 0), 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RuntimeError('projection rebuild already active') from exc
        return _rebuild(root, timezone)
    finally:
        os.close(fd)


def _rebuild(root, timezone='Europe/Podgorica'):
    zone = ZoneInfo(timezone)
    seen, messages, issues, actions = set(), {}, [], []
    output = {}
    for path in sorted((root / '_события').glob('*.json')):
        try:
            meta, data = _read(path)
            key = (meta['session'], meta['event'], meta['event_key'])
            if key in seen:
                continue
            seen.add(key)
            payload = data.get('payload')
            if not isinstance(payload, dict):
                raise ValueError('payload unavailable')
            if meta['event'] != 'message.any':
                issues.append({'event': path.name, 'reason': 'action_link_unverified'})
                actions.append((meta, payload, path.name))
                continue
            chat, message_id = meta['chat_id'], payload.get('id')
            timestamp = payload.get('timestamp')
            if not isinstance(message_id, str) or not message_id or type(timestamp) not in (int, float):
                raise ValueError('message identity or date unavailable')
            date = dt.datetime.fromtimestamp(timestamp, dt.timezone.utc).astimezone(zone).date().isoformat()
            identity = (meta['session'], chat, message_id)
            messages.setdefault(identity, []).append((date, meta, payload, path.name))
        except (OSError, ValueError, KeyError, TypeError, OverflowError, Rejected, json.JSONDecodeError):
            issues.append({'event': path.name, 'reason': 'unreadable_or_incomplete'})
    def value(v): return str(v) if v is not None and v != '' else 'не указано'
    for (session, chat, message_id), versions in messages.items():
        # Different canonical messages with one ID have no proven order.
        versions.sort(key=lambda x: (x[1]['received_at'], x[1]['event_key']))
        date, meta, payload, event_path = versions[0]
        folder = root / date / ('чат-' + _safe_hash(session, chat)) / ('сообщение-' + _safe_hash(session, chat, message_id))
        record = {'source': 'whatsapp', 'session': session, 'chat_id': chat, 'message_id': message_id,
                  'order_ambiguous': len(versions) > 1, 'versions': [
                      {'event_key': item[1]['event_key'], 'event_ref': item[3], 'received_at': item[1]['received_at'],
                       'payload': item[2]} for item in versions]}
        output[str((folder / 'сообщение.json').relative_to(root))] = json.dumps(record, ensure_ascii=False, indent=2).encode()
        media_lines = []
        for _, version_meta, version_payload, _ in versions:
            if version_payload.get('hasMedia') is not True:
                continue
            event_key = version_meta['event_key']
            media = 'pending'
            folder_media = root / '_состояние' / 'файлы' / event_key
            try:
                for part in (root / '_состояние', root / '_состояние' / 'файлы', folder_media):
                    if part.is_symlink(): raise ValueError('unsafe media directory')
                state_path = folder_media / 'status.json'
                if state_path.is_symlink(): raise ValueError('unsafe state')
                if state_path.exists():
                    state = json.loads(state_path.read_bytes())
                    media = state.get('state', 'error')
                    if media == 'saved':
                        content = folder_media / 'content'
                        if content.is_symlink() or not content.is_file() or content.stat().st_size > 20 * 1024 * 1024:
                            media = 'corrupt'
                        else:
                            actual = content.read_bytes()
                            if not actual or len(actual) != state.get('size') or hashlib.sha256(actual).hexdigest() != state.get('sha256'):
                                media = 'corrupt'
                            else:
                                extension = {'application/pdf': 'pdf', 'image/png': 'png', 'image/jpeg': 'jpg',
                                             'image/webp': 'webp', 'video/mp4': 'mp4', 'audio/mpeg': 'mp3',
                                             'audio/ogg': 'ogg', 'text/plain': 'txt',
                                             'application/vnd.openxmlformats-officedocument.wordprocessingml.document': 'docx',
                                             'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet': 'xlsx'}.get(state.get('mime'), 'bin')
                                name = event_key + '.' + extension
                                output[str((folder / 'вложения' / name).relative_to(root))] = actual
                                media = f"saved: [открыть файл](вложения/{name}); размер {len(actual)}; SHA-256 {state['sha256']}"
            except (OSError, ValueError, TypeError, json.JSONDecodeError):
                media = 'error'
            media_lines.append(f"Событие {event_key}: {media}")
        media = '\n'.join(media_lines) if media_lines else 'не указано'
        reply = payload.get('replyTo')
        reply_id = reply.get('id') if isinstance(reply, dict) else None
        if isinstance(reply_id, str) and reply_id:
            reply_status = 'найдено в архиве' if (session, chat, reply_id) in messages else 'исходное сообщение не найдено в этом чате архива'
        else:
            reply_status = 'связь неизвестна' if reply is not None else 'не указано'
        try:
            message_utc = dt.datetime.fromtimestamp(payload['timestamp'], dt.timezone.utc)
            utc_time = message_utc.isoformat()
            local_time = message_utc.astimezone(zone).isoformat()
        except (KeyError, TypeError, ValueError, OverflowError, OSError):
            utc_time = local_time = 'неизвестно'
        lines = ['# Сообщение WhatsApp', '', f"Источник: WhatsApp", f"Сессия: {session}",
                 f"Чат (поле chatName, не проверено на WAHA): {value(payload.get('chatName') if isinstance(payload.get('chatName'), str) else None)}", f"ID чата: {chat}", f"Отправитель (поля authorName / pushName, не проверены на WAHA): {value(payload.get('authorName') if isinstance(payload.get('authorName'), str) and payload.get('authorName') else payload.get('pushName') if isinstance(payload.get('pushName'), str) else None)}",
                 f"ID отправителя: {value(payload.get('participant'))}",
                 f"Направление: {'исходящее' if payload.get('fromMe') is True else 'входящее' if payload.get('fromMe') is False else 'неизвестно'}",
                 f"Время сообщения (исходный timestamp): {value(payload.get('timestamp'))}",
                 f"Время сообщения UTC: {utc_time}", f"Время сообщения ({timezone}): {local_time}", 'Дата изменения: не указано',
                 f"Получено сборщиком: {meta['received_at']}", f"ID сообщения: {message_id}",
                 f"ID события: {meta['event_key']}", f"Ответ на сообщение: {value(reply_id)} ({reply_status})",
                 '', '## Исходный текст или подпись', '', value(payload.get('body')), '',
                 '## Вложения', '', media, '', f"Исходный JSON: _события/{event_path}",
                 '', f"Порядок версий: {'не определён' if len(versions) > 1 else 'одна известная версия'}", '']
        if len(versions) > 1:
            lines.extend(['## Все известные варианты', '',
                          'Порядок получения не подтверждает порядок изменения; актуальный вариант не определён.', ''])
            for _, version_meta, version_payload, version_path in versions:
                lines.extend([f"### Событие {version_meta['event_key']}", '',
                              f"Получено: {version_meta['received_at']}",
                              f"Исходный JSON: _события/{version_path}", '',
                              value(version_payload.get('body')), ''])
        output[str((folder / 'сообщение.md').relative_to(root))] = '\n'.join(lines).encode()
    output['_представления/проблемы.json'] = json.dumps(issues, ensure_ascii=False, indent=2).encode()
    action_lines = ['# Правки и удаления с неподтверждённой связью', '',
                    'Связь с исходным сообщением и порядок изменений не установлены. События сохранены отдельно.', '']
    for meta, payload, event_path in sorted(actions, key=lambda item: (item[0]['received_at'], item[0]['event_key'])):
        action_lines.extend([f"## {meta['event']}", '', f"Чат: {meta['chat_id']}",
                             f"Получено: {meta['received_at']}", f"Событие: {meta['event_key']}",
                             f"Исходный JSON: _события/{event_path}", '',
                             'Текст события:', '', value(payload.get('body')), ''])
    output['_представления/действия.md'] = '\n'.join(action_lines).encode()
    _publish_views(root, output)
    return {'messages': len(messages), 'issues': len(issues)}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('archive')
    parser.add_argument('--timezone', default='Europe/Podgorica')
    args = parser.parse_args()
    print(json.dumps(rebuild(args.archive, args.timezone), ensure_ascii=False))


if __name__ == '__main__': main()
