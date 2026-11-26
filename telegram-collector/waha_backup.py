"""Offline backup/restore for a bound WAHA archive, optionally with its ledger.

A bundle is a directory, not a tar extractor: symlinks and special files are
rejected. No existing destination is replaced. The service and other writers
must be stopped; this is not an online backup protocol.
"""
import fcntl
import ctypes
import datetime as dt
import re
import sys
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import stat
import tempfile
import time
from zoneinfo import ZoneInfo

from waha_binding import read_binding, root_path
from waha_webhook import _sync_dir, group_chat, MESSAGE_EVENTS
from waha_projection import _read, _view_target
from waha_media import LIMIT


def _overlap(a, b):
    return a == b or a in b.parents or b in a.parents


def _files(root):
    result = []
    for directory, dirs, files in os.walk(root, followlinks=False):
        base = Path(directory)
        for name in dirs:
            if (base / name).is_symlink(): raise ValueError('symlink in archive')
        for name in files:
            path = base / name
            info = path.lstat()
            if not stat.S_ISREG(info.st_mode): raise ValueError('nonregular archive file')
            result.append(path.relative_to(root).as_posix())
    return sorted(result)


def _inspect(root, with_identity=False):
    groups, result = {}, {}
    for rel in _files(root):
        path = root / rel
        info = path.stat()
        group = groups.setdefault((info.st_dev, info.st_ino), rel)
        with path.open('rb') as stream:
            sha = hashlib.file_digest(stream, 'sha256').hexdigest()
        item = {'sha256': sha, 'size': info.st_size, 'group': group}
        if with_identity: item.update({'dev': info.st_dev, 'ino': info.st_ino})
        result[rel] = item
    return result


def _copy_links(source, dest):
    dest.mkdir(mode=0o700)
    groups = {}
    for rel in _files(source):
        src, target = source / rel, dest / rel
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        info = src.stat()
        key = info.st_dev, info.st_ino
        if key in groups:
            os.link(groups[key], target)
        else:
            with src.open('rb') as inp, target.open('xb') as out:
                os.chmod(target, 0o600)
                shutil.copyfileobj(inp, out, 1024 * 1024)
                out.flush(); os.fsync(out.fileno())
            groups[key] = target
    for directory, dirs, _ in os.walk(dest, topdown=False):
        _sync_dir(Path(directory))


def _shape(files):
    return {p: {k: item[k] for k in ('sha256', 'size', 'group')} for p, item in files.items()}


def _snapshot_db(source, target, root, binding):
    if not source.is_file() or source.is_symlink(): raise ValueError('ledger unavailable')
    src = sqlite3.connect(source.as_uri() + '?mode=ro', uri=True)
    dst = sqlite3.connect(str(target))
    try:
        if src.execute('PRAGMA integrity_check').fetchone()[0] != 'ok': raise ValueError('ledger corrupt')
        row = src.execute('SELECT archive,namespace,session,source FROM archive_binding WHERE singleton=1').fetchone()
        expected = (str(root), binding['namespace'], binding['session'], 'whatsapp')
        if row != expected: raise ValueError('ledger binding mismatch')
        src.backup(dst)
        if dst.execute('PRAGMA integrity_check').fetchone()[0] != 'ok': raise ValueError('backup ledger corrupt')
        snapshot_row = dst.execute('SELECT archive,namespace,session,source FROM archive_binding WHERE singleton=1').fetchone()
        if snapshot_row != expected: raise ValueError('ledger binding changed during backup')
    finally:
        src.close(); dst.close()
    os.chmod(target, 0o600)
    with target.open('rb') as stream: os.fsync(stream.fileno())


def _sha(path):
    with path.open('rb') as stream: return hashlib.file_digest(stream, 'sha256').hexdigest()


def _verify_catalog(root, identities):
    relative = '_представления/.staging/allocations.json'
    catalog = root / relative
    if not catalog.exists(): return
    records = json.loads(catalog.read_bytes())
    if not isinstance(records, dict): raise ValueError('invalid allocations')
    for name, record in records.items():
        if not isinstance(name, str) or not re.fullmatch(r'[0-9a-f]{32}\.blob', name):
            raise ValueError('invalid allocation name')
        rel = '_представления/.staging/' + name
        item = identities.get(rel)
        if (not isinstance(record, dict) or not item or record.get('sha256') != item['sha256']
                or record.get('dev') != item.get('dev') or record.get('ino') != item.get('ino')):
            raise ValueError('allocation provenance cannot be verified')


def _audit_archive(root, binding):
    """Validate committed evidence and report known gaps without its contents."""
    warnings = {}
    def note(code, count=1): warnings[code] = warnings.get(code, 0) + count
    events = root / '_события'
    raw_refs, media_events, action_events, incomplete_messages = set(), set(), set(), set()
    if not events.is_dir() or events.is_symlink(): raise ValueError('event directory unavailable')
    for path in sorted(events.glob('*.json')):
        try:
            meta, event = _read(path)
            payload = event.get('payload')
            if (meta.get('session') != binding['session'] or meta.get('hmac_verified') is not True
                    or meta.get('source_hash_profile') != 'waha-event-v1'
                    or event.get('event') not in MESSAGE_EVENTS
                    or not isinstance(meta.get('chat_id'), str) or not meta['chat_id'].endswith('@g.us')
                    or not isinstance(payload, dict) or group_chat(payload, event.get('event')) != meta.get('chat_id')):
                raise ValueError('event identity mismatch')
            raw_refs.add(meta['raw_file'])
            if event.get('event') != 'message.any':
                action_events.add(meta['event_key'])
            else:
                ident, timestamp = payload.get('id'), payload.get('timestamp')
                try:
                    if not isinstance(ident, str) or not ident or type(timestamp) not in (int, float):
                        raise ValueError('missing message identity or time')
                    dt.datetime.fromtimestamp(timestamp, dt.timezone.utc).astimezone(ZoneInfo(binding['timezone']))
                except (ValueError, TypeError, OverflowError, OSError):
                    incomplete_messages.add(meta['event_key'])
            if payload.get('hasMedia') is True:
                media_events.add(meta['event_key'])
        except (OSError, ValueError, TypeError, KeyError) as exc:
            raise ValueError('committed event failed integrity validation') from exc
    if action_events: note('unresolved_actions', len(action_events))
    if incomplete_messages: note('messages_incomplete', len(incomplete_messages))
    orphan_count = sum(1 for path in events.glob('*.raw') if path.name not in raw_refs)
    if orphan_count: note('uncommitted_deliveries', orphan_count)
    files = root / '_состояние' / 'файлы'
    if files.is_symlink(): raise ValueError('unsafe media directory')
    statuses = {}
    if files.exists():
        if not files.is_dir(): raise ValueError('media directory unavailable')
        for directory in sorted(files.iterdir()):
            if not directory.is_dir() or not re.fullmatch('[0-9a-f]{64}', directory.name):
                raise ValueError('invalid media state directory')
            state_path = directory / 'status.json'
            if not state_path.exists():
                statuses[directory.name] = 'pending'
                continue
            try:
                state = json.loads(state_path.read_bytes())
                status = state['state']
                if not isinstance(status, str) or status not in ('pending', 'saved', 'error', 'unavailable', 'corrupt', 'unsupported'):
                    raise ValueError('unknown media state')
                content = directory / 'content'
                if status == 'saved' or (status == 'pending' and state.get('publication_pending') is True and content.exists()):
                    if (content.is_symlink() or not content.is_file() or type(state.get('size')) is not int
                            or not 0 < state['size'] <= LIMIT or content.stat().st_size != state['size']
                            or not isinstance(state.get('sha256'), str) or _sha(content) != state['sha256']):
                        raise ValueError('media integrity mismatch')
                statuses[directory.name] = status
            except (OSError, ValueError, TypeError, KeyError) as exc:
                raise ValueError('media state failed integrity validation') from exc
    for key in media_events:
        status = statuses.get(key, 'pending')
        if status != 'saved': note('media_' + status)
    for key in set(statuses) - media_events:
        note('unmatched_media_state')
    projection = root / '_представления' / 'проекции.json'
    if not projection.exists():
        note('projections_unavailable')
    else:
        try:
            state = json.loads(projection.read_bytes())
            if state.get('state') != 'current':
                note('projections_incomplete')
            elif state.get('version') != 2:
                note('projections_legacy_unverified')
            else:
                anchors, owned = state['anchors'], state['owned']
                if not isinstance(anchors, dict) or not isinstance(owned, dict) or set(anchors) != set(owned):
                    raise ValueError('invalid projection ownership')
                staging = root / '_представления' / '.staging'
                for relative, entry in anchors.items():
                    target = _view_target(root, relative)
                    if not isinstance(entry, dict) or set(entry) != {'name', 'sha256'}:
                        raise ValueError('invalid projection anchor')
                    name, sha = entry['name'], entry['sha256']
                    if (not isinstance(name, str) or not re.fullmatch(r'[0-9a-f]{32}\.blob', name)
                            or not isinstance(sha, str) or not re.fullmatch('[0-9a-f]{64}', sha)
                            or owned[relative] != [sha]):
                        raise ValueError('invalid projection anchor')
                    anchor = staging / name
                    if (anchor.is_symlink() or target.is_symlink() or not anchor.is_file() or not target.is_file()
                            or not os.path.samefile(anchor, target) or _sha(anchor) != sha):
                        raise ValueError('projection identity or integrity mismatch')
        except (OSError, ValueError, TypeError, KeyError) as exc:
            raise ValueError('projection failed integrity validation') from exc
    return {'history_completeness': 'unknown', 'warnings': warnings}


def _audit_ledger(path):
    db = sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)
    try:
        if db.execute('PRAGMA integrity_check').fetchone()[0] != 'ok': raise ValueError('ledger corrupt')
        count = db.execute('SELECT COUNT(*) FROM claims WHERE expires > ?', (time.time(),)).fetchone()[0]
        return {'active_claims': count}
    finally: db.close()


def _new_destination(dest, *sources):
    if dest.is_symlink() or dest.exists(): raise ValueError('destination already exists')
    dest = dest.expanduser().resolve()
    if any(_overlap(dest, src) for src in sources): raise ValueError('destination overlaps source')
    dest.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    return dest


def _publish_directory(source, destination):
    # Both platforms expose an exclusive rename; never replace an existing path.
    libc = ctypes.CDLL(None, use_errno=True)
    src, dst = os.fsencode(source), os.fsencode(destination)
    if sys.platform == 'darwin':
        rename = libc.renamex_np
        rename.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint]
        result = rename(src, dst, 4)  # RENAME_EXCL
    elif sys.platform.startswith('linux'):
        rename = libc.renameat2
        rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
        result = rename(-100, src, -100, dst, 1)  # RENAME_NOREPLACE
    else:
        raise RuntimeError('exclusive directory publication unsupported')
    if result:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error))


def backup(archive, ledger, destination):
    root = root_path(archive)
    binding = read_binding(root)
    if ledger is not None:
        ledger = Path(ledger).expanduser()
        if ledger.is_symlink(): raise ValueError('unsafe ledger path')
        ledger = ledger.resolve()
        if _overlap(root, ledger): raise ValueError('ledger overlaps archive')
    sources = (root, ledger) if ledger is not None else (root,)
    dest = _new_destination(Path(destination), *sources)
    lock_path = root / '.writer.lock'
    if lock_path.is_symlink(): raise ValueError('unsafe lock')
    lock = os.open(lock_path, os.O_CREAT | os.O_RDWR | getattr(os, 'O_NOFOLLOW', 0), 0o600)
    stage = None
    projection_lock = None
    media_locks = []
    try:
        try: fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc: raise ValueError('collector is active') from exc
        projection_path = root / '.projection.lock'
        projection_lock = os.open(projection_path, os.O_CREAT | os.O_RDWR | getattr(os, 'O_NOFOLLOW', 0), 0o600)
        try: fcntl.flock(projection_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc: raise ValueError('projection writer is active') from exc
        _files(root)  # Reject symlinks before discovering per-file locks.
        for media_lock in sorted((root / '_состояние' / 'файлы').glob('*/.download.lock')):
            fd = os.open(media_lock, os.O_RDWR | getattr(os, 'O_NOFOLLOW', 0))
            media_locks.append(fd)
            try: fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc: raise ValueError('media writer is active') from exc
        before = _inspect(root, with_identity=True)
        _verify_catalog(root, before)
        archive_report = _audit_archive(root, binding)
        stage = Path(tempfile.mkdtemp(prefix='.waha-backup-', dir=dest.parent))
        _copy_links(root, stage / 'archive')
        if ledger is not None:
            _snapshot_db(ledger, stage / 'analysis.sqlite3', root, binding)
        after = _inspect(root, with_identity=True)
        copied = _inspect(stage / 'archive')
        if before != after or _shape(before) != copied: raise ValueError('archive changed during backup')
        if _audit_archive(stage / 'archive', binding) != archive_report: raise ValueError('backup audit mismatch')
        report = dict(archive_report)
        metadata = {'version': 1 if ledger is not None else 2, 'completeness': report,
                    'binding': binding, 'source_root': str(root), 'files': before}
        if ledger is not None:
            report.update(_audit_ledger(stage / 'analysis.sqlite3'))
            metadata['ledger_sha256'] = _sha(stage / 'analysis.sqlite3')
        else:
            metadata['mode'] = 'archive_only'
        manifest = stage / 'manifest.json'
        with manifest.open('xb') as out:
            out.write(json.dumps(metadata, ensure_ascii=False, sort_keys=True).encode()); out.flush(); os.fsync(out.fileno())
        _sync_dir(stage)
        _publish_directory(stage, dest); stage = None; _sync_dir(dest.parent)
    finally:
        for fd in media_locks: os.close(fd)
        if projection_lock is not None: os.close(projection_lock)
        os.close(lock)
        if stage is not None: shutil.rmtree(stage)
    return dest


def restore(bundle, destination):
    bundle = Path(bundle).expanduser().resolve()
    if not bundle.is_dir() or (bundle / 'manifest.json').is_symlink(): raise ValueError('invalid backup')
    dest = _new_destination(Path(destination), bundle)
    metadata = json.loads((bundle / 'manifest.json').read_bytes())
    if (not isinstance(metadata.get('files'), dict) or
            not (metadata.get('version') == 1 or
                 (metadata.get('version') == 2 and metadata.get('mode') == 'archive_only'
                  and 'ledger_sha256' not in metadata))):
        raise ValueError('invalid backup manifest')
    with_ledger = metadata['version'] == 1
    source = bundle / 'archive'
    binding = read_binding(source)
    if binding != metadata.get('binding') or _inspect(source) != _shape(metadata['files']): raise ValueError('backup archive mismatch')
    ledger_backup = bundle / 'analysis.sqlite3'
    if with_ledger:
        if ledger_backup.is_symlink() or not ledger_backup.is_file(): raise ValueError('invalid backup ledger')
        if _sha(ledger_backup) != metadata.get('ledger_sha256'): raise ValueError('backup ledger mismatch')
    elif ledger_backup.exists() or ledger_backup.is_symlink():
        raise ValueError('unexpected ledger in archive-only bundle')
    _verify_catalog(source, metadata['files'])
    source_report = _audit_archive(source, binding)
    if source_report != {k: metadata['completeness'][k] for k in ('history_completeness', 'warnings')}:
        raise ValueError('backup audit mismatch')
    if with_ledger: _audit_ledger(ledger_backup)
    stage = Path(tempfile.mkdtemp(prefix='.waha-restore-', dir=dest.parent))
    try:
        _copy_links(source, stage / 'archive')
        if _inspect(stage / 'archive') != _shape(metadata['files']): raise ValueError('restored archive mismatch')
        if with_ledger:
            db_path = stage / 'analysis.sqlite3'
            shutil.copyfile(bundle / 'analysis.sqlite3', db_path)
            os.chmod(db_path, 0o600)
            db = sqlite3.connect(str(db_path), isolation_level=None)
            try:
                if db.execute('PRAGMA integrity_check').fetchone()[0] != 'ok': raise ValueError('ledger corrupt')
                expected = (metadata['source_root'], binding['namespace'], binding['session'], 'whatsapp')
                row = db.execute('SELECT archive,namespace,session,source FROM archive_binding WHERE singleton=1').fetchone()
                if row != expected: raise ValueError('backup ledger binding mismatch')
                db.execute('BEGIN IMMEDIATE')
                db.execute('UPDATE archive_binding SET archive=? WHERE singleton=1', (str(dest / 'archive'),))
                db.execute('COMMIT')
            finally: db.close()
        catalog = stage / 'archive' / '_представления' / '.staging' / 'allocations.json'
        if catalog.exists():
            if catalog.stat().st_nlink != 1: raise ValueError('allocation catalog must not be hard-linked')
            records = json.loads(catalog.read_bytes())
            for name, record in records.items():
                info = (catalog.parent / name).stat()
                record.update({'dev': info.st_dev, 'ino': info.st_ino})
            with catalog.open('wb') as out:
                out.write(json.dumps(records, sort_keys=True).encode()); out.flush(); os.fsync(out.fileno())
        restored_report = _audit_archive(stage / 'archive', binding)
        if restored_report != source_report: raise ValueError('restored archive audit mismatch')
        report = {**restored_report, **_audit_ledger(db_path)} if with_ledger else restored_report
        with (stage / 'restore-report.json').open('xb') as output:
            output.write(json.dumps(report, sort_keys=True).encode()); output.flush(); os.fsync(output.fileno())
        if with_ledger:
            with db_path.open('rb') as stream: os.fsync(stream.fileno())
        _sync_dir(stage)
        _publish_directory(stage, dest); stage = None; _sync_dir(dest.parent)
    finally:
        if stage is not None: shutil.rmtree(stage)
    return dest


def main():
    import argparse
    parser = argparse.ArgumentParser(description='Offline WAHA archive backup, optionally with ledger')
    sub = parser.add_subparsers(dest='command', required=True)
    create = sub.add_parser('backup')
    create.add_argument('--archive', required=True)
    create.add_argument('--ledger', help='optional existing ledger bound to this archive')
    create.add_argument('--destination', required=True)
    recover = sub.add_parser('restore')
    recover.add_argument('--bundle', required=True)
    recover.add_argument('--destination', required=True)
    args = parser.parse_args()
    if args.command == 'backup':
        destination = backup(args.archive, args.ledger, args.destination)
        report = json.loads((destination / 'manifest.json').read_bytes())['completeness']
    else:
        destination = restore(args.bundle, args.destination)
        report = json.loads((destination / 'restore-report.json').read_bytes())
    print(json.dumps({'status': 'verified', 'command': args.command, 'completeness': report}))


if __name__ == '__main__': main()
