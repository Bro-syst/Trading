"""Offline, namespace-preserving snapshots of registered collector archives."""
import contextlib
import hashlib
import os
import stat
from pathlib import Path

import platform_pg_telegram_archive as archive
import platform_pg_telegram_backup as collector_backup


class ArchiveBackupError(ValueError):
    pass


def _copy_directory(source_fd, target, prefix=''):
    """Copy through directory descriptors; reject links, devices and changes."""
    files = {}
    for name in sorted(os.listdir(source_fd)):
        if name in ('.collector-writer.lock', '.collector-receiver.lock') and not prefix:
            continue
        if name in ('.', '..') or '/' in name or '\\' in name or '\0' in name:
            raise ArchiveBackupError('unsafe archive name')
        relative = f'{prefix}/{name}' if prefix else name
        info = os.stat(name, dir_fd=source_fd, follow_symlinks=False)
        destination = target / name
        if stat.S_ISDIR(info.st_mode):
            fd = archive._open_dir(name, parent=source_fd)
            try:
                destination.mkdir(mode=0o700)
                files.update(_copy_directory(fd, destination, relative))
            finally:
                os.close(fd)
        elif stat.S_ISREG(info.st_mode):
            fd = os.open(name, os.O_RDONLY | os.O_NONBLOCK | getattr(os, 'O_NOFOLLOW', 0), dir_fd=source_fd)
            try:
                before = os.fstat(fd)
                if not stat.S_ISREG(before.st_mode) or (before.st_dev, before.st_ino) != (info.st_dev, info.st_ino):
                    raise ArchiveBackupError('archive changed')
                digest = hashlib.sha256()
                out = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(out, 'wb') as stream:
                    while True:
                        chunk = os.read(fd, 1024 * 1024)
                        if not chunk:
                            break
                        digest.update(chunk)
                        stream.write(chunk)
                    stream.flush()
                    os.fsync(stream.fileno())
                after = os.fstat(fd)
                current = os.stat(name, dir_fd=source_fd, follow_symlinks=False)
                fingerprint = lambda x: (x.st_dev, x.st_ino, x.st_size, x.st_mtime_ns, x.st_ctime_ns)
                if fingerprint(before) != fingerprint(after) or fingerprint(before) != fingerprint(current):
                    raise ArchiveBackupError('archive changed')
                files[relative] = digest.hexdigest()
            finally:
                os.close(fd)
        else:
            raise ArchiveBackupError('unsafe archive entry')
    return files


def snapshot(items, destination, *, locks_held=False):
    """Copy all accessible roots while holding all collector writer locks.

    An unavailable root is recorded as omitted, never silently treated as an
    empty complete archive. A caller must also stop all other application writers.
    """
    module = collector_backup._module()
    destination = Path(destination)
    destination.mkdir(mode=0o700)
    records = []
    with contextlib.ExitStack() as locks:
        for item in sorted(items, key=lambda x: x['archive_namespace']):
            if item['access'] == 'available' and not locks_held:
                locks.enter_context(module._lock(str(Path(item['root']) / '.collector-writer.lock')))
        for item in sorted(items, key=lambda x: x['archive_namespace']):
            record = {'archive_namespace': item['archive_namespace'], 'label': item['label'], 'role': item['role'],
                      'state': 'available' if item['access'] == 'available' else 'omitted', 'files': {}}
            if record['state'] == 'available':
                target = destination / record['archive_namespace']
                target.mkdir(mode=0o700)
                fd = archive._open_dir(item['root'])
                try:
                    record['files'] = _copy_directory(fd, target)
                finally:
                    os.close(fd)
            records.append(record)
    return {'complete': all(r['state'] == 'available' for r in records), 'items': records}


def verify(source, manifest):
    """Validate namespace list, exact file set, hashes and omitted roots."""
    if not isinstance(manifest, dict) or set(manifest) != {'complete', 'items'} or type(manifest['complete']) is not bool or not isinstance(manifest['items'], list):
        raise ArchiveBackupError('invalid archive manifest')
    seen = set()
    for item in manifest['items']:
        if (not isinstance(item, dict) or set(item) != {'archive_namespace', 'label', 'role', 'state', 'files'}
                or not archive._uuid(item['archive_namespace']) or item['archive_namespace'] in seen
                or not isinstance(item['label'], str) or not item['label'] or item['role'] not in ('active', 'historical')
                or item['state'] not in ('available', 'omitted') or not isinstance(item['files'], dict)):
            raise ArchiveBackupError('invalid archive manifest')
        seen.add(item['archive_namespace'])
        if item['state'] == 'omitted' and item['files']:
            raise ArchiveBackupError('invalid omitted archive')
        if item['state'] == 'available':
            root = Path(source) / item['archive_namespace']
            if root.is_symlink() or not root.is_dir():
                raise ArchiveBackupError('missing archive')
            actual = {}
            for parent, dirs, names in os.walk(root, followlinks=False):
                for name in dirs:
                    if (Path(parent) / name).is_symlink():
                        raise ArchiveBackupError('unsafe archive')
                for name in names:
                    path = Path(parent) / name
                    if path.is_symlink() or not path.is_file():
                        raise ArchiveBackupError('unsafe archive')
                    relative = path.relative_to(root).as_posix()
                    with path.open('rb') as stream:
                        actual[relative] = hashlib.file_digest(stream, 'sha256').hexdigest()
            if actual != item['files']:
                raise ArchiveBackupError('archive differs from manifest')
        elif (Path(source) / item['archive_namespace']).exists():
            raise ArchiveBackupError('unexpected omitted archive')
    if manifest['complete'] != all(item['state'] == 'available' for item in manifest['items']):
        raise ArchiveBackupError('invalid archive completeness')
    root = Path(source)
    if not root.is_dir() or root.is_symlink() or set(os.listdir(root)) != {i['archive_namespace'] for i in manifest['items'] if i['state'] == 'available'}:
        raise ArchiveBackupError('unexpected archive set')
    return manifest['complete']


def restore_into_empty(source, manifest, targets):
    """Populate caller-provisioned empty roots, retaining namespaces and hashes."""
    if not verify(source, manifest):
        raise ArchiveBackupError('incomplete archive backup')
    expected = {item['archive_namespace'] for item in manifest['items']}
    if set(targets) != expected:
        raise ArchiveBackupError('archive target mismatch')
    for item in manifest['items']:
        namespace = item['archive_namespace']
        target = Path(targets[namespace])
        if not target.is_absolute() or target.is_symlink() or not target.is_dir() or str(target.resolve()) != str(target):
            raise ArchiveBackupError('invalid archive target')
        if set(os.listdir(target)) - {'.collector-writer.lock'}:
            raise ArchiveBackupError('archive target is not empty')
        fd = archive._open_dir(str(Path(source) / namespace))
        try:
            copied = _copy_directory(fd, target)
        finally:
            os.close(fd)
        if copied != item['files']:
            raise ArchiveBackupError('archive changed during restore')
