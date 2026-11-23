"""Offline PostgreSQL backup and detached, hash-verified restore."""
import argparse
import asyncio
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import tempfile

from sqlalchemy import text

import platform_database
from platform_pg_migrate import VERSION, check_schema
import trading as t


async def registered_file_rows(session):
    return (await session.execute(text("""
        SELECT path,sha256 FROM (
            SELECT 0 AS kind,id,path,sha256 FROM messages UNION ALL
            SELECT 1,id,path,sha256 FROM documents UNION ALL
            SELECT 2,id,source_copy_path,source_copy_sha256 FROM messages WHERE source_copy_path IS NOT NULL
            UNION ALL SELECT 3,id,data::jsonb->>'path',data::jsonb->>'sha256' FROM history
            WHERE entity='document_issue' AND action='open' AND data::jsonb->>'path'<>''
            UNION ALL SELECT 4,id,path,sha256 FROM deal_documents
            UNION ALL SELECT 5,row_number() OVER (ORDER BY blob_id),path,sha256 FROM s1_source_blob
        ) records ORDER BY kind,id
    """))).all()


async def registered_files(session):
    rows = await registered_file_rows(session)
    files = {}
    for path, digest in rows:
        _validate_entry(path, digest)
        t.require(path not in files or files[path] == digest, 'Conflicting registered file hashes')
        files[path] = digest
    return files


def _validate_entry(path, digest):
    t.require(isinstance(path, str) and path and chr(92) not in path and '\0' not in path, 'Invalid file path')
    relative = PurePosixPath(path)
    t.require(not relative.is_absolute() and '..' not in relative.parts and str(relative) == path and path != '.',
              'Invalid file path')
    t.require(isinstance(digest, str) and re.fullmatch(r'[a-f0-9]{64}', digest), 'Invalid file hash')


def _hash(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def _copy(source_root, destination_root, files):
    for relative, digest in files.items():
        source = t.safe(source_root, relative)
        target = t.safe(destination_root, relative)
        t.require(source.is_file() and _hash(source) == digest, 'Registered file is missing or changed')
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        t.require(_hash(source) == digest and _hash(target) == digest, 'File changed during copy')


def _check_file_set(root, expected):
    """Reject unregistered files and symlinks, as well as missing files."""
    actual = set()
    if root.exists():
        t.require(root.is_dir() and not root.is_symlink(), 'Invalid backup file directory')
        for parent, dirs, names in os.walk(root, followlinks=False):
            for name in dirs:
                t.require(not (Path(parent) / name).is_symlink(), 'Unexpected backup symlink')
            for name in names:
                path = Path(parent) / name
                t.require(path.is_file() and not path.is_symlink(), 'Unexpected backup file')
                actual.add(path.relative_to(root).as_posix())
    t.require(actual == set(expected), 'Backup file set differs from manifest')


def _check_deal_orphans(root, files):
    deal_root = root / 'deal-documents'
    expected = {p.removeprefix('deal-documents/') for p in files if p.startswith('deal-documents/')}
    _check_file_set(deal_root, expected)


def _unique_keys(members):
    result = {}
    for key, value in members:
        t.require(key not in result, 'Duplicate backup manifest key')
        result[key] = value
    return result


def _tool(url, binary, *args):
    t.require(not url.query and url.host and url.port and url.username,
              'Backup requires explicit PostgreSQL host, port and user without connection options')
    env = {key: value for key, value in os.environ.items() if not key.startswith('PG')}
    env.update({key: str(value) for key, value in {
        'PGHOST': url.host, 'PGPORT': url.port, 'PGUSER': url.username,
        'PGDATABASE': url.database, 'PGPASSWORD': url.password,
    }.items() if value is not None})
    try:
        result = subprocess.run((binary, '--no-password', *map(str, args)), env=env,
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, check=False)
    except OSError:
        raise ValueError(f'Cannot start {binary}') from None
    t.require(result.returncode == 0, f'{binary} failed with status {result.returncode}')


async def _public_schema(session, *, allow_auth=False):
    t.require(await session.scalar(text('SELECT current_schema()')) == 'public', 'Expected the public schema')
    t.require(not await session.scalar(text("""
        SELECT EXISTS (SELECT FROM pg_namespace WHERE nspname NOT IN ('public', 'information_schema')
                       AND (nspname <> 'auth' OR NOT :allow_auth)
                       AND left(nspname, 3)<>'pg_')
    """), {'allow_auth': allow_auth}), 'Use a dedicated application database')


async def backup(sessions, url, file_root, destination):
    file_root = file_root.resolve()
    destination = destination.resolve()
    t.require(not destination.exists(), 'Backup destination exists')
    async with sessions() as session:
        await _public_schema(session, allow_auth=True)
        t.require(not await session.scalar(text("""
            SELECT to_regnamespace('auth') IS NOT NULL AND to_regclass('auth.auth_sessions') IS NULL
        """)), 'Auth schema is not migrated')
        await check_schema(session)
        files = await registered_files(session)
    await asyncio.to_thread(_check_deal_orphans, file_root, files)
    with tempfile.TemporaryDirectory(prefix='.pg-backup-', dir=destination.parent) as temporary:
        staged = Path(temporary) / 'result'
        staged.mkdir(mode=0o700)
        dump = staged / 'registry.dump'
        await asyncio.to_thread(_tool, url, 'pg_dump', '--format=custom', '--file', dump)
        await asyncio.to_thread(_copy, file_root, staged / 'files', files)
        manifest = {'schema_version': VERSION, 'database_sha256': _hash(dump), 'files': files}
        with (staged / 'manifest.json').open('x', encoding='utf-8') as stream:
            stream.write(t.canonical(manifest))
            stream.flush()
            os.fsync(stream.fileno())
        t.require(not destination.exists(), 'Backup destination exists')
        staged.rename(destination)
    return {'path': str(destination), 'files': len(files)}


async def _disable_restored_links(session):
    result = await session.execute(text("""
        INSERT INTO history(entity,entity_id,action,data,at)
        SELECT 'document_share',entity_id,'disable',
               jsonb_build_object('term_id', term_id, 'reason', 'restore')::text,:at
        FROM (
            SELECT DISTINCT ON (entity_id,data::jsonb->'term_id')
                   entity_id, data::jsonb->'term_id' AS term_id, action
            FROM history WHERE entity='document_share'
            ORDER BY entity_id,data::jsonb->'term_id',id DESC
        ) latest WHERE action='enable'
    """), {'at': t.now()})
    return result.rowcount


async def _disable_restored_sessions(session):
    if await session.scalar(text("SELECT to_regnamespace('auth')")) is None:
        return None
    result = await session.execute(text("""
        UPDATE auth.auth_sessions
        SET revoked_at = CURRENT_TIMESTAMP, revocation_reason = 'restore'
        WHERE revoked_at IS NULL
    """))
    return result.rowcount


async def restore(sessions, url, source, destination):
    source = source.resolve()
    destination = destination.resolve()
    t.require(not destination.exists(), 'Restore destination exists')
    manifest = json.loads(t.safe(source, 'manifest.json').read_text(encoding='utf-8'),
                          object_pairs_hook=_unique_keys)
    t.require(isinstance(manifest, dict) and manifest.get('schema_version') == VERSION
              and isinstance(manifest.get('files'), dict), 'Invalid backup manifest')
    files = manifest['files']
    for path, digest in files.items():
        _validate_entry(path, digest)
    await asyncio.to_thread(_check_file_set, source / 'files', files)
    dump = t.safe(source, 'registry.dump')
    t.require(_hash(dump) == manifest.get('database_sha256'), 'Backup database hash mismatch')

    async with sessions() as session:
        await _public_schema(session)
        t.require(not await session.scalar(text("""
            SELECT EXISTS (
                SELECT FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public'
                UNION ALL SELECT FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname='public'
            )
        """)), 'Restore requires a new empty database')

    with tempfile.TemporaryDirectory(prefix='.pg-restore-', dir=destination.parent) as temporary:
        staged = Path(temporary) / 'files'
        staged.mkdir(mode=0o700)
        await asyncio.to_thread(_copy, t.safe(source, 'files'), staged, files)
        await asyncio.to_thread(_tool, url, 'pg_restore', '--single-transaction', '--exit-on-error',
                                '--no-owner', '--no-privileges', '--dbname', url.database, dump)
        async with sessions.begin() as session:
            await _public_schema(session, allow_auth=True)
            await check_schema(session)
            t.require(await registered_files(session) == files, 'Backup manifest differs from database')
            revoked = await _disable_restored_links(session)
            revoked_sessions = await _disable_restored_sessions(session)
        t.require(not destination.exists(), 'Restore destination exists')
        staged.rename(destination)
    result = {'path': str(destination), 'files': len(files), 'revoked_links': revoked}
    if revoked_sessions is not None:
        result['revoked_sessions'] = revoked_sessions
    return result


async def _run(args):
    url = platform_database.database_url()
    engine, sessions = platform_database.create_database(url)
    try:
        action = backup if args.action == 'backup' else restore
        return await action(sessions, url, args.source, args.destination)
    finally:
        await engine.dispose()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('backup', 'restore'))
    parser.add_argument('source', type=Path, help='File root for backup or backup directory for restore')
    parser.add_argument('destination', type=Path, help='New directory in an existing parent')
    args = parser.parse_args()
    try:
        print(t.canonical(asyncio.run(_run(args))))
    except (OSError, ValueError, RuntimeError) as error:
        parser.exit(1, f'Backup or restore failed: {error}\n')
    except Exception as error:
        parser.exit(1, f'Backup or restore failed: {type(error).__name__}\n')


if __name__ == '__main__':
    main()
