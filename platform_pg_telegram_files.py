"""Private immutable notification file snapshots for Telegram previews."""
import asyncio
import base64
import binascii
import errno
import hashlib
import mimetypes
import os
import re
import stat
from uuid import uuid4

from sqlalchemy import text

import platform_pg_chats as chats
import platform_pg_telegram as telegram
import platform_pg_telegram_archive as archive
import platform_pg_telegram_incoming as incoming
import platform_pg_telegram_roles as roles
import platform_pg_invoices as invoices
import web_core

MAX_FILE = 10 * 1024 * 1024
MAX_TOTAL = 20 * 1024 * 1024


def valid_upload(payload):
    if set(payload) != {'name', 'mime_type', 'content_base64'}:
        return False
    name, mime, content = payload['name'], payload['mime_type'], payload['content_base64']
    return (isinstance(name, str) and 1 <= len(name) <= 255 and name not in ('.', '..')
            and not any(ord(c) < 32 or ord(c) == 127 or 0xD800 <= ord(c) <= 0xDFFF or c in '/\\' for c in name)
            and (mime is None or isinstance(mime, str) and 1 <= len(mime) <= 255 and all(32 <= ord(c) <= 126 for c in mime))
            and isinstance(content, str))


def decode_upload(payload):
    if not valid_upload(payload):
        raise telegram.TelegramError(422, 'invalid_file')
    encoded = payload['content_base64']
    if len(encoded) > ((MAX_FILE + 2) // 3) * 4:
        raise telegram.TelegramError(413, 'file_too_large')
    try:
        result = base64.b64decode(encoded.encode('ascii'), validate=True)
    except (UnicodeError, ValueError, binascii.Error):
        raise telegram.TelegramError(422, 'invalid_file') from None
    if base64.b64encode(result).decode('ascii') != encoded or not result:
        raise telegram.TelegramError(422, 'invalid_file')
    if len(result) > MAX_FILE:
        raise telegram.TelegramError(413, 'file_too_large')
    return result


def valid_registered(payload):
    if set(payload) != {'document_id', 'term_id', 'offer_date', 'document_scope'}:
        return False
    if not roles.valid_id(payload['document_id']) or not roles.valid_id(payload['term_id']) or payload['document_scope'] not in ('offer', 'company'):
        return False
    import datetime as dt
    value = payload['offer_date']
    try:
        return isinstance(value, str) and bool(re.fullmatch(r'\d{4}-\d{2}-\d{2}', value)) and dt.date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def _open_root(root):
    if root is None:
        raise telegram.TelegramError(503, 'storage_unavailable')
    try:
        return archive._open_dir(str(root))
    except OSError:
        raise telegram.TelegramError(503, 'storage_unavailable') from None


def _publish(root, file_id, data):
    fd = _open_root(root)
    directory = None
    tmp = None
    filename = None
    linked = False
    try:
        try:
            os.mkdir('telegram-notification-files', 0o700, dir_fd=fd)
        except FileExistsError:
            pass
        # Always sync: an earlier attempt may have created the directory but
        # failed before its parent entry became durable.
        os.fsync(fd)
        directory = archive._open_dir('telegram-notification-files', parent=fd)
        info = os.fstat(directory)
        if info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise telegram.TelegramError(503, 'storage_unavailable')
        filename = file_id.replace('-', '')
        # All operations stay relative to the verified directory descriptor.
        tmp = '.pending-' + uuid4().hex
        handle = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0), 0o600, dir_fd=directory)
        try:
            with os.fdopen(handle, 'wb') as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            os.link(tmp, filename, src_dir_fd=directory, dst_dir_fd=directory, follow_symlinks=False)
            linked = True
            os.unlink(tmp, dir_fd=directory)
            tmp = None
            check_fd = os.open(filename, os.O_RDONLY | os.O_NONBLOCK | getattr(os, 'O_NOFOLLOW', 0), dir_fd=directory)
            try:
                before = os.fstat(check_fd)
                digest = hashlib.sha256()
                count = 0
                while chunk := os.read(check_fd, 1024 * 1024):
                    count += len(chunk)
                    if count > len(data):
                        raise OSError('snapshot size mismatch')
                    digest.update(chunk)
                after = os.fstat(check_fd)
                current = os.stat(filename, dir_fd=directory, follow_symlinks=False)
                identity = lambda v: (v.st_dev, v.st_ino, v.st_size, v.st_mtime_ns, v.st_ctime_ns)
                if (not stat.S_ISREG(before.st_mode) or count != len(data) or digest.digest() != hashlib.sha256(data).digest()
                        or identity(before) != identity(after) or identity(after) != identity(current)):
                    raise OSError('snapshot verification failed')
            finally:
                os.close(check_fd)
            os.fsync(directory)
        except BaseException:
            if tmp is not None:
                try:
                    os.unlink(tmp, dir_fd=directory)
                except OSError:
                    pass
            raise
        return 'telegram-notification-files/' + filename
    except (OSError, ValueError) as original:
        # Publication has not been reported to the transaction yet.  If a
        # later unlink/fsync failed, compensate the known pre-commit link.
        if linked and directory is not None:
            try:
                os.unlink(filename, dir_fd=directory)
            except OSError:
                pass
        if directory is not None and (tmp is not None or linked):
            try:
                os.fsync(directory)
            except OSError:
                pass
        raise telegram.TelegramError(503, 'storage_unavailable') from original
    finally:
        if directory is not None:
            os.close(directory)
        os.close(fd)


def _check(root, row):
    root_fd = _open_root(root)
    try:
        state = {'path': row['path'], 'sha256': row['sha256'], 'expected_size': row['size_bytes']}
        try:
            status, _, _ = incoming._file_data(root_fd, state)
        except archive.ArchiveError:
            raise telegram.TelegramError(503, 'storage_unavailable') from None
        return 'available' if status == 'saved' else status
    finally:
        os.close(root_fd)


def _source_size(root_fd, path):
    if not isinstance(path, str) or not path or path.startswith('/') or '\\' in path or any(p in ('', '.', '..') for p in path.split('/')):
        raise telegram.TelegramError(409, 'file_not_available')
    directories, file_fd = [], None
    try:
        parent = root_fd
        parts = path.split('/')
        for part in parts[:-1]:
            parent = archive._open_dir(part, parent=parent)
            directories.append(parent)
        file_fd = os.open(parts[-1], os.O_RDONLY | os.O_NONBLOCK | getattr(os, 'O_NOFOLLOW', 0), dir_fd=parent)
        info = os.fstat(file_fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size <= 0:
            raise telegram.TelegramError(409, 'file_not_available')
        return info.st_size
    except FileNotFoundError:
        raise telegram.TelegramError(409, 'file_not_available') from None
    except OSError as exc:
        if exc.errno in (errno.ELOOP, errno.ENOTDIR):
            raise telegram.TelegramError(409, 'file_not_available') from None
        raise telegram.TelegramError(503, 'storage_unavailable') from None
    finally:
        if file_fd is not None:
            os.close(file_fd)
        for directory in reversed(directories):
            os.close(directory)


def discard_uncommitted(root, published):
    if not published:
        return
    root_fd = _open_root(root)
    directory = None
    try:
        directory = archive._open_dir('telegram-notification-files', parent=root_fd)
        for path in published:
            prefix = 'telegram-notification-files/'
            name = path.removeprefix(prefix)
            if not path.startswith(prefix) or not re.fullmatch(r'[0-9a-f]{32}', name):
                raise telegram.TelegramError(503, 'storage_unavailable')
            try:
                os.unlink(name, dir_fd=directory)
            except FileNotFoundError:
                pass
        os.fsync(directory)
        published.clear()
    finally:
        if directory is not None:
            os.close(directory)
        os.close(root_fd)


def dto(row, state):
    return {'file_id': str(row['file_id']), 'name': row['name'], 'mime_type': row['mime_type'],
            'size_bytes': row['size_bytes'], 'sha256': row['sha256'], 'state': state}


async def lookup(session, root, *, file_id=None, command_key=None):
    if not archive._uuid(file_id if file_id is not None else command_key):
        raise telegram.TelegramError(422, 'invalid_request')
    field, value = ('file_id', file_id) if file_id is not None else ('command_key', command_key)
    row = (await session.execute(text(f'SELECT * FROM telegram_notification_files WHERE {field}=CAST(:value AS uuid)'), {'value': value})).mappings().first()
    if row is None:
        raise telegram.TelegramError(404, 'not_found')
    status = await asyncio.to_thread(_check, root, row)
    return dto(row, status)


async def get_file(session_factory, root, **lookup_args):
    async with session_factory() as session:
        await chats.pin_schema(session)
        return {'file': await lookup(session, root, **lookup_args)}


async def save_bytes(session, root, key, name, mime, data, *, published=None):
    file_id = str(uuid4())
    digest = hashlib.sha256(data).hexdigest()
    path = await asyncio.to_thread(_publish, root, file_id, data)
    if published is not None:
        published.append(path)
    row = (await session.execute(text('''INSERT INTO telegram_notification_files
        (file_id,name,mime_type,size_bytes,sha256,path,command_key)
        VALUES (CAST(:id AS uuid),:name,:mime,:size,:sha,:path,CAST(:key AS uuid)) RETURNING *'''),
        {'id': file_id, 'name': name, 'mime': mime, 'size': len(data), 'sha': digest, 'path': path, 'key': key})).mappings().one()
    return {'file': dto(row, 'available')}


def normalized_mime(value):
    if value is None:
        return None
    return value if re.fullmatch(r'[A-Za-z0-9!#$&^_.+-]{1,127}/[A-Za-z0-9!#$&^_.+-]{1,127}', value) else 'application/octet-stream'


async def save_registered(session, root, key, payload, *, published=None):
    if await session.scalar(text("SELECT to_regclass('s1_position') IS NOT NULL")):
        # This checkout has no resolver for position-scoped ownership.
        raise telegram.TelegramError(503, 'storage_unavailable')
    # Guard the existing card's provenance and classification until publication.
    await session.execute(text('LOCK TABLE documents, document_classification, invoice_offers, invoices, messages, offers, terms IN SHARE MODE'))
    row = (await session.execute(text('''SELECT d.id,d.name,d.path,d.sha256,d.status,d.company_id,
            COALESCE(dc.classification,'legacy') AS classification,dc.invoice_id,
            (i.id IS NOT NULL) AS owned_invoice
        FROM terms t JOIN offers o ON o.id=t.offer_id JOIN messages m ON m.id=o.message_id
        JOIN documents d ON d.company_id=o.company_id
        LEFT JOIN document_classification dc ON dc.document_id=d.id
        LEFT JOIN invoices i ON i.id=dc.invoice_id AND i.company_id=d.company_id
        WHERE t.id=:term AND t.active=1 AND m.date=:day AND d.id=:document'''),
        {'term': payload['term_id'], 'day': payload['offer_date'], 'document': payload['document_id']})).mappings().first()
    if row is None:
        raise telegram.TelegramError(404, 'not_found')
    invoice = await invoices.invoice_for_term(session, payload['term_id'])
    invoice_id = invoice['id'] if invoice else None
    if (row['invoice_id'] is not None and not row['owned_invoice']) or (payload['document_scope'] == 'offer'
            and not web_core.document_in_scope(row['classification'], row['invoice_id'], invoice_id)):
        raise telegram.TelegramError(404, 'not_found')
    if not valid_upload({'name': row['name'], 'mime_type': None, 'content_base64': ''}):
        raise telegram.TelegramError(409, 'file_not_available')
    root_fd = _open_root(root)
    tracked = published if published is not None else []
    try:
        source = {'path': row['path'], 'sha256': row['sha256'], 'expected_size': None}
        if await asyncio.to_thread(_source_size, root_fd, row['path']) > MAX_FILE:
            raise telegram.TelegramError(413, 'file_too_large')
        try:
            state, size, copy = await asyncio.to_thread(incoming._file_data, root_fd, source, copy=True)
        except archive.ArchiveError:
            raise telegram.TelegramError(503, 'storage_unavailable') from None
        if state != 'saved':
            raise telegram.TelegramError(409, 'file_not_available')
        try:
            if size > MAX_FILE:
                raise telegram.TelegramError(413, 'file_too_large')
            data = await asyncio.to_thread(copy.read)
        finally:
            copy.close()
        try:
            final_state, final_size, _ = await asyncio.to_thread(incoming._file_data, root_fd, source)
        except archive.ArchiveError:
            raise telegram.TelegramError(503, 'storage_unavailable') from None
        if final_state != 'saved' or final_size != size:
            raise telegram.TelegramError(409, 'file_not_available')
        mime = mimetypes.guess_type(row['name'])[0] or 'application/octet-stream'
        result = await save_bytes(session, root, key, row['name'], normalized_mime(mime), data, published=tracked)
        try:
            final_state, final_size, _ = await asyncio.to_thread(incoming._file_data, root_fd, source)
        except archive.ArchiveError:
            raise telegram.TelegramError(503, 'storage_unavailable') from None
        if final_state != 'saved' or final_size != size:
            raise telegram.TelegramError(409, 'file_not_available')
        return result
    except BaseException:
        if published is None:
            await asyncio.to_thread(discard_uncommitted, root, tracked)
        raise
    finally:
        os.close(root_fd)
