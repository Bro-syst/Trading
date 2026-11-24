"""Offline PostgreSQL backup and detached, hash-verified restore."""
import argparse
import contextlib
import datetime as dt
import asyncio
import hashlib
import hmac
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import tempfile
from uuid import uuid4

from sqlalchemy import text

import platform_database
import platform_pg_telegram
import platform_pg_telegram_backup
import platform_pg_telegram_archive as telegram_archive
import platform_pg_telegram_archive_backup as archive_backup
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
            UNION ALL SELECT 6,0,path,sha256 FROM telegram_notification_files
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
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700 if relative.startswith('telegram-notification-files/') else 0o777)
        if relative.startswith('telegram-notification-files/'):
            target.parent.chmod(0o700)
        shutil.copyfile(source, target)
        if relative.startswith('telegram-notification-files/'):
            target.chmod(0o600)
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


async def backup(sessions, url, file_root, destination, *, collector_lock_held=False, collector_allow_unavailable=False):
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
        bot_verifier = await session.scalar(text('SELECT verifier FROM telegram_bot_settings'))
        key = None
        if bot_verifier is not None:
            key = platform_pg_telegram.load_key()
            t.require(hmac.compare_digest(bot_verifier, platform_pg_telegram.verifier(key)),
                      'Telegram key does not match the database')
    await asyncio.to_thread(_check_deal_orphans, file_root, files)
    collector_backup = await asyncio.to_thread(platform_pg_telegram_backup.collect, key, lock_held=collector_lock_held,
                                               allow_unavailable_archive=collector_allow_unavailable)
    with tempfile.TemporaryDirectory(prefix='.pg-backup-', dir=destination.parent) as temporary:
        staged = Path(temporary) / 'result'
        staged.mkdir(mode=0o700)
        dump = staged / 'registry.dump'
        await asyncio.to_thread(_tool, url, 'pg_dump', '--format=custom', '--file', dump)
        await asyncio.to_thread(_copy, file_root, staged / 'files', files)
        manifest = {'schema_version': VERSION, 'database_sha256': _hash(dump), 'files': files}
        if key is not None:
            secret = staged / 'telegram-hmac.key'
            fd = os.open(secret, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, 'wb') as stream:
                stream.write(key)
                stream.flush()
                os.fsync(stream.fileno())
            manifest['telegram_key_verifier'] = bot_verifier
        if collector_backup is not None:
            collector_files, collector_mac = collector_backup
            await asyncio.to_thread(platform_pg_telegram_backup.write_backup, staged, collector_files)
            manifest['collector_backup_mac'] = collector_mac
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


async def restore(sessions, url, source, destination, *, totp_config=None):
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
    expected_verifier = manifest.get('telegram_key_verifier')
    configured = None
    if expected_verifier is not None:
        t.require(isinstance(expected_verifier, str) and re.fullmatch(r'[a-f0-9]{64}', expected_verifier), 'Invalid Telegram verifier')
        saved_key = source / 'telegram-hmac.key'
        t.require(saved_key.is_file() and not saved_key.is_symlink() and saved_key.stat().st_mode & 0o077 == 0,
                  'Invalid protected Telegram key backup')
        saved = saved_key.read_bytes()
        configured = platform_pg_telegram.load_key()
        t.require(len(saved) >= 32 and hmac.compare_digest(expected_verifier, platform_pg_telegram.verifier(saved))
                  and hmac.compare_digest(expected_verifier, platform_pg_telegram.verifier(configured)),
                  'Telegram key does not match the backup')

    async with sessions() as session:
        await _public_schema(session)
        t.require(not await session.scalar(text("""
            SELECT EXISTS (
                SELECT FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public'
                UNION ALL SELECT FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname='public'
            )
        """)), 'Restore requires a new empty database')

    await asyncio.to_thread(platform_pg_telegram_backup.prepare_restore, source, manifest.get('collector_backup_mac'), configured,
                            snapshot_at=manifest.get('snapshot_at') if totp_config is not None else None,
                            manifest_sha256=_hash(source / 'manifest.json') if totp_config is not None else None)

    with tempfile.TemporaryDirectory(prefix='.pg-restore-', dir=destination.parent) as temporary:
        staged = Path(temporary) / 'files'
        staged.mkdir(mode=0o700)
        await asyncio.to_thread(_copy, t.safe(source, 'files'), staged, files)
        try:
            await asyncio.to_thread(_tool, url, 'pg_restore', '--single-transaction', '--exit-on-error',
                                    '--no-owner', '--no-privileges', '--dbname', url.database, dump)
            async with sessions.begin() as session:
                await _public_schema(session, allow_auth=True)
                await check_schema(session)
                if totp_config is not None:
                    from app.infrastructure.db.readiness import get_expected_migration_head
                    actual = (await session.scalars(text('SELECT version_num FROM auth.alembic_version'))).all()
                    t.require(actual == [manifest.get('auth_revision')] and actual == [get_expected_migration_head()],
                              'Restored authentication schema revision differs')
                    await _validate_totp_keys(session, *totp_config)
                restored_verifier = await session.scalar(text('SELECT verifier FROM telegram_bot_settings'))
                t.require(restored_verifier == expected_verifier, 'Telegram verifier differs from backup')
                # A snapshot cannot prove the old process has stopped, nor make an
                # old client revision current again after restore.
                await session.execute(text('UPDATE telegram_commands SET recovery_allowed=FALSE, generation=generation+1 WHERE status=\'pending\''))
                await session.execute(text('UPDATE telegram_bot_settings SET revision=:revision'), {'revision': str(uuid4())})
                await session.execute(text('UPDATE chats SET roles_revision=gen_random_uuid()'))
                await session.execute(text('UPDATE chats SET route_revision=gen_random_uuid()'))
                await session.execute(text('UPDATE telegram_bindings SET revision=gen_random_uuid()'))
                await session.execute(text('UPDATE telegram_previews SET revision=gen_random_uuid()'))
                await session.execute(text("""WITH revisions AS MATERIALIZED
                    (SELECT operation_id, gen_random_uuid() AS revision FROM telegram_operations)
                    UPDATE telegram_operations AS o SET revision=r.revision,
                        snapshot=jsonb_set(o.snapshot, '{revision}', to_jsonb(r.revision::text))
                    FROM revisions AS r WHERE o.operation_id=r.operation_id"""))
                await session.execute(text("""UPDATE telegram_delivery_control SET owner=NULL,owner_pid=NULL,generation=generation+1,
                    state='quarantine',restore_review=TRUE,owner_unconfirmed=TRUE,history_incomplete=TRUE"""))
                t.require(await registered_files(session) == files, 'Backup manifest differs from database')
                revoked = await _disable_restored_links(session)
                revoked_sessions = await _disable_restored_sessions(session)
            t.require(not destination.exists(), 'Restore destination exists')
            staged.rename(destination)
        except Exception as error:
            raise RuntimeError(
                'Restore failed after starting database load. Keep the target database offline. '
                'Retry in a new empty database and a new file destination.'
            ) from error
    result = {'path': str(destination), 'files': len(files), 'revoked_links': revoked}
    if revoked_sessions is not None:
        result['revoked_sessions'] = revoked_sessions
    return result


async def _run(args):
    url = platform_database.database_url()
    engine, sessions = platform_database.create_database(url)
    try:
        if args.action == 'full-backup':
            return await full_backup(sessions, url, args.source, args.destination,
                                     stopped=args.stopped, reason=args.reason)
        if args.action == 'full-restore':
            return await full_restore(sessions, url, args.source, args.destination)
        action = backup if args.action == 'backup' else restore
        return await action(sessions, url, args.source, args.destination)
    finally:
        await engine.dispose()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('backup', 'restore', 'full-backup', 'full-restore'))
    parser.add_argument('source', type=Path, help='File root for backup or backup directory for restore')
    parser.add_argument('destination', type=Path, help='New directory in an existing parent')
    parser.add_argument('--stopped', action='store_true', help='Attest that all application and collector writers are stopped')
    parser.add_argument('--reason', help='Offline shutdown and verification basis')
    args = parser.parse_args()
    try:
        print(t.canonical(asyncio.run(_run(args))))
    except (OSError, ValueError, RuntimeError) as error:
        parser.exit(1, f'Backup or restore failed: {error}\n')
    except Exception as error:
        parser.exit(1, f'Backup or restore failed: {type(error).__name__}\n')




async def _validate_totp_keys(session, active, previous):
    """Verify every supported IAM ciphertext using the runtime key parser."""
    from app.infrastructure.config.settings import Settings
    from app.infrastructure.security.secret_protector import SecretProtector
    try:
        settings = Settings(_env_file=None, totp_secret_wrap_key=active, totp_secret_previous_wrap_keys=previous)
        protector = SecretProtector(settings)
        values = (await session.scalars(text('''SELECT totp_secret FROM auth.admin_users WHERE totp_secret IS NOT NULL
            UNION ALL SELECT secret FROM auth.admin_totp_enrollments WHERE secret IS NOT NULL
            UNION ALL SELECT totp_secret FROM auth.client_users WHERE totp_secret IS NOT NULL
            UNION ALL SELECT secret FROM auth.client_totp_enrollments WHERE secret IS NOT NULL'''))).all()
        for value in values:
            protector.reveal(value)
    except Exception:
        raise ValueError('TOTP keys cannot verify protected authentication data') from None


async def full_backup(sessions, url, file_root, destination, *, stopped, reason):
    """Explicit operator-attested offline bundle; preserves the legacy backup API."""
    if stopped is not True or not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 500:
        raise ValueError('Explicit offline shutdown and reason required')
    destination = destination.resolve()
    t.require(not destination.exists(), 'Backup destination exists')
    items = telegram_archive.registry()
    for item in items:
        root = Path(item['root'])
        t.require(not destination.is_relative_to(root) and not root.is_relative_to(destination),
                  'Backup destination overlaps an archive')
    configured = platform_pg_telegram_backup._configured(allow_unavailable_archive=True)
    if items and configured is None:
        raise ValueError('Collector configuration required')
    module = platform_pg_telegram_backup._module()
    async with sessions() as guard:
        t.require(await guard.scalar(text('SELECT pg_try_advisory_lock(:a,:b)'), {'a': 5526087, 'b': 5523276}),
                  'Delivery owner is active')
        try:
            state = (await guard.execute(text('SELECT state FROM telegram_delivery_control'))).scalar_one()
            inflight = await guard.scalar(text('''SELECT EXISTS(SELECT 1 FROM telegram_operations WHERE
                jsonb_path_exists(snapshot, '$.recipients[*].parts[*].attempts[*] ? (@.state == "in_flight")'))'''))
            t.require(state != 'running' and not inflight, 'Delivery state requires reconciliation')
            has_auth = await guard.scalar(text("SELECT to_regnamespace('auth') IS NOT NULL"))
            auth_revision = None
            auth_complete = False
            if has_auth and await guard.scalar(text("SELECT to_regclass('auth.alembic_version') IS NOT NULL")):
                from app.infrastructure.db.readiness import get_expected_migration_head
                revisions = (await guard.scalars(text('SELECT version_num FROM auth.alembic_version'))).all()
                required = await guard.scalar(text("""SELECT to_regclass('auth.auth_sessions') IS NOT NULL
                    AND to_regclass('auth.admin_users') IS NOT NULL AND to_regclass('auth.client_users') IS NOT NULL"""))
                if len(revisions) == 1:
                    auth_revision = revisions[0]
                    auth_complete = bool(required and auth_revision == get_expected_migration_head())
            key = os.environ.get('OTC_TOTP_SECRET_WRAP_KEY')
            previous = os.environ.get('OTC_TOTP_SECRET_PREVIOUS_WRAP_KEYS', '')
            if has_auth:
                t.require(isinstance(key, str) and len(key.encode('utf-8')) >= 32, 'TOTP wrap key required')
                if auth_complete:
                    await _validate_totp_keys(guard, key, previous)
            await guard.commit()
            with contextlib.ExitStack() as locks:
                if configured:
                    config = configured[1]
                    locks.enter_context(module._lock(config['registry'] + '.receiver.lock'))
                for item in sorted(items, key=lambda entry: entry['archive_namespace']):
                    if item['access'] == 'available':
                        locks.enter_context(module._lock(str(Path(item['root']) / '.collector-writer.lock')))
                if configured:
                    locks.enter_context(module._lock(config['lock']))
                with tempfile.TemporaryDirectory(prefix='.pg-full-backup-', dir=destination.parent) as temporary:
                    staged = Path(temporary) / 'bundle'
                    snapshot_at = dt.datetime.now(dt.timezone.utc).isoformat()
                    await backup(sessions, url, file_root, staged, collector_lock_held=bool(configured),
                                 collector_allow_unavailable=True)
                    archives = await asyncio.to_thread(archive_backup.snapshot, items, staged / 'archives', locks_held=True)
                    manifest_path = staged / 'manifest.json'
                    manifest = json.loads(manifest_path.read_text(encoding='utf-8'), object_pairs_hook=_unique_keys)
                    complete = bool(auth_complete and configured is not None and archives['complete'])
                    manifest.update(bundle_version=1, snapshot_at=snapshot_at,
                                    offline_reason=reason.strip(), archives=archives, complete=complete,
                                    auth_schema_present=bool(auth_complete), auth_revision=auth_revision)
                    if has_auth:
                        payload = json.dumps({'active': key, 'previous': previous}, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
                        secret_path = staged / 'totp-keys.json'
                        fd = os.open(secret_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                        with os.fdopen(fd, 'wb') as stream:
                            stream.write(payload); stream.flush(); os.fsync(stream.fileno())
                        manifest['totp_keys_sha256'] = hashlib.sha256(payload).hexdigest()
                    with manifest_path.open('w', encoding='utf-8') as stream:
                        stream.write(t.canonical(manifest)); stream.flush(); os.fsync(stream.fileno())
                    t.require(not destination.exists(), 'Backup destination exists')
                    staged.rename(destination)
            return {'path': str(destination), 'complete': complete, 'archives': len(archives['items'])}
        finally:
            await guard.rollback()
            await guard.execute(text('SELECT pg_advisory_unlock(:a,:b)'), {'a': 5526087, 'b': 5523276})
            await guard.commit()


async def full_restore(sessions, url, source, destination):
    """Restore a complete bundle into a new DB, file root and empty archive roots."""
    source, destination = source.resolve(), destination.resolve()
    manifest = json.loads(t.safe(source, 'manifest.json').read_text(encoding='utf-8'), object_pairs_hook=_unique_keys)
    t.require(isinstance(manifest, dict) and manifest.get('bundle_version') == 1
              and manifest.get('auth_schema_present') is True and manifest.get('complete') is True,
              'A complete offline bundle is required')
    archives = manifest.get('archives')
    t.require(archive_backup.verify(source / 'archives', archives), 'Incomplete archive backup')
    key_path = source / 'totp-keys.json'
    t.require(key_path.is_file() and not key_path.is_symlink() and key_path.stat().st_mode & 0o077 == 0,
              'Protected TOTP key backup required')
    key_bytes = key_path.read_bytes()
    t.require(hashlib.sha256(key_bytes).hexdigest() == manifest.get('totp_keys_sha256'), 'TOTP key backup differs')
    key_data = json.loads(key_bytes.decode('utf-8'), object_pairs_hook=_unique_keys)
    t.require(isinstance(key_data, dict) and set(key_data) == {'active', 'previous'}
              and isinstance(key_data['active'], str) and len(key_data['active'].encode('utf-8')) >= 32
              and key_data['active'] == os.environ.get('OTC_TOTP_SECRET_WRAP_KEY')
              and key_data['previous'] == os.environ.get('OTC_TOTP_SECRET_PREVIOUS_WRAP_KEYS', ''),
              'Configured TOTP keys do not match backup')
    items = telegram_archive.registry()
    expected = {item['archive_namespace']: item for item in archives['items']}
    t.require({item['archive_namespace'] for item in items} == set(expected), 'Archive namespace registry mismatch')
    targets = {item['archive_namespace']: item['root'] for item in items}
    for item in items:
        wanted = expected[item['archive_namespace']]
        t.require(item['role'] == wanted['role'] and item['label'] == wanted['label'] and item['access'] == 'available',
                  'Archive metadata or target mismatch')
        t.require(not set(os.listdir(item['root'])) - {'.collector-writer.lock'}, 'Archive target is not empty')
    configured = platform_pg_telegram_backup._configured()
    if items:
        t.require(configured is not None, 'Collector configuration required')
        saved_registry = platform_pg_telegram_backup._module()._read_json(source / 'archive-registry')
        old_roots = [Path(item['root']) for item in saved_registry['archives']]
        for target in map(Path, targets.values()):
            t.require(not any(target.is_relative_to(old) or old.is_relative_to(target) for old in old_roots),
                      'Restore requires new archive roots')
            t.require(not target.is_relative_to(source) and not target.is_relative_to(destination)
                      and not destination.is_relative_to(target), 'Archive roots overlap backup or file root')
    module = platform_pg_telegram_backup._module()
    with contextlib.ExitStack() as locks:
        if configured:
            locks.enter_context(module._lock(configured[1]['registry'] + '.receiver.lock'))
        for item in sorted(items, key=lambda entry: entry['archive_namespace']):
            locks.enter_context(module._lock(str(Path(item['root']) / '.collector-writer.lock')))
        result = await restore(sessions, url, source, destination, totp_config=(key_data['active'], key_data['previous']))
        try:
            await asyncio.to_thread(archive_backup.restore_into_empty, source / 'archives', archives, targets)
        except Exception as error:
            raise RuntimeError('Restore archives failed. Keep the restored database and collector offline; retry with new empty targets.') from error
    return {**result, 'archives': len(items), 'complete': True}


if __name__ == '__main__':
    main()
