"""Explicit local PostgreSQL entry point for the registry JSON CLI."""
import argparse
import asyncio
from datetime import date, datetime
from functools import partial
import json
import os
from pathlib import Path
import sys
from uuid import uuid4

from anyio import CancelScope
from asyncpg import PostgresError
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

import platform_database
import platform_pg_write_gateway
import platform_pg_backup
import platform_pg_blocks
import platform_pg_card_search
import platform_pg_chats
import platform_pg_companies
import platform_pg_confirm
import platform_pg_export
import platform_pg_history
import platform_pg_import
import platform_pg_invoices
import platform_pg_messages
import platform_pg_migrate
import platform_pg_pricing
import platform_pg_queue
import platform_pg_review
import platform_pg_updates
import trading as t
import web_core as core


_READ = {
    'search': platform_pg_card_search.search,
    'export': platform_pg_export.export,
    'review': platform_pg_review.review,
    'status': platform_pg_review.status,
    'list': platform_pg_review.status,
}
_WRITES = {
    'chat': platform_pg_chats.create_chat,
    'chat-platform': platform_pg_chats.set_platform,
    'chat-visibility': platform_pg_chats.set_visibility,
    'recipient': platform_pg_chats.set_recipient,
    'company-create': platform_pg_companies.create,
    'invoice-create': platform_pg_invoices.create,
    'invoice-update': partial(platform_pg_invoices.agent_update, check_version=False),
    'invoice-link-offer': partial(platform_pg_invoices.agent_link_offer, check_version=False),
    'invoice-link-document': partial(platform_pg_invoices.agent_link_document, check_version=False),
    'company-vat': platform_pg_pricing.company_vat,
    'document-classify': platform_pg_updates.classify_document,
    'correction': platform_pg_confirm.correction,
}
_ROOT_WRITES = {
    'invoice-review': platform_pg_invoices.review,
    'invoice-offer-to-company': partial(platform_pg_invoices.agent_invoice_to_company, check_version=False),
    'update': partial(platform_pg_updates.update, check_version=False),
    'web-prepare': platform_pg_blocks.prepare,
}
_FILE_WRITES = {
    'ingest': partial(platform_pg_messages.ingest, local_source_file=True),
    'document': platform_pg_updates.register_document,
    'document-issue-resolve': platform_pg_updates.resolve_document_issue,
}
_COMMANDS = {*_READ, *_WRITES, *_ROOT_WRITES, *_FILE_WRITES, 'init', 'history', 'invoice-show', 'web-block',
             'coverage', 'verify', 'pricing', 'plan', 'tasks', 'web-confirm',
             'import', 'backup', 'restore'}
_V1_ONLY = {'draft', 'check-draft', 'confirm'}
_COVERAGE_WARNING = 'Наличие сообщений не доказывает полноту интервала.'


async def _coverage(session, payload):
    chat_id = payload.get('chat_id')
    t.require(type(chat_id) is int, 'chats id required')
    t.require(-(2**63) <= chat_id < 2**63, f'chats {chat_id} not found')
    await platform_pg_chats._chat(session, chat_id)
    if 'record' in payload:
        t.require(isinstance(payload['record'], dict), 'record must be object')
        await session.execute(text("""
            INSERT INTO coverage(chat_id,data,recorded_at) VALUES (:chat,:data,:at)
        """), {'chat': chat_id, 'data': t.canonical(payload['record']), 'at': t.now()})
    rows = (await session.execute(text("""
        SELECT id,data,recorded_at FROM coverage WHERE chat_id=:chat ORDER BY id
    """), {'chat': chat_id})).mappings()
    return {
        'records': [{**row, 'data': json.loads(row['data'])} for row in rows],
        'warning': _COVERAGE_WARNING,
    }


async def _write_files(sessions, root, payload, operation):
    saved = []
    async with sessions() as session:
        await session.begin()
        try:
            await platform_pg_write_gateway.acquire(session)
            await platform_pg_migrate.check_schema(session)
            root.mkdir(parents=True, exist_ok=True)
            result = await operation(session, root, payload, saved)
        except BaseException:
            try:
                with CancelScope(shield=True):
                    await session.rollback()
            finally:
                for relative in saved:
                    try:
                        t.safe(root, relative).unlink(missing_ok=True)
                    except (ValueError, OSError):
                        pass
            raise
        try:
            await session.commit()
        except Exception:
            raise ValueError('Результат записи PostgreSQL неизвестен') from None
        return result


async def execute(root, command, payload):
    t.require(isinstance(payload, dict), 'JSON input must be an object')
    t.require(command not in _V1_ONLY,
              'Команда v1 недоступна для v2; используйте web-prepare/web-confirm/web-block')
    t.require(command in _COMMANDS, 'unknown command')
    if command in ('init', 'backup', 'restore'):
        root.mkdir(parents=True, exist_ok=True)
    source_url = platform_database.database_url()
    url = source_url
    if command == 'restore':
        url = platform_database.parse_database_url(os.environ.get('RESTORE_DATABASE_URL'), 'RESTORE_DATABASE_URL')
        t.require(url.database != source_url.database, 'Восстановление требует другого имени базы PostgreSQL')
    engine, sessions = platform_database.create_database(url)
    try:
        if command == 'init':
            await platform_pg_migrate.migrate(engine)
            return {'schema_version': platform_pg_migrate.VERSION}
        if command in _FILE_WRITES:
            return await _write_files(sessions, root, payload, _FILE_WRITES[command])
        if command == 'backup':
            default = 'backups/' + datetime.now().strftime('%Y%m%d-%H%M%S') + '-' + uuid4().hex[:8]
            destination = t.safe(root, payload.get('directory', default))
            destination.parent.mkdir(parents=True, exist_ok=True)
            result = await platform_pg_backup.backup(sessions, url, root, destination)
            return {**result, 'path': str(destination.relative_to(root))}
        if command == 'restore':
            source = t.safe(root, payload.get('backup_directory', ''))
            destination = t.safe(root, payload.get('destination', ''))
            t.require(source.is_dir() and source != root, 'backup directory required')
            t.require(destination != root and not destination.exists(), 'restore destination must not exist')
            destination.parent.mkdir(parents=True, exist_ok=True)
            result = await platform_pg_backup.restore(sessions, url, source, destination)
            return {**result, 'path': str(destination.relative_to(root)), 'database': url.database}
        async with sessions.begin() as session:
            # Export creates report files beneath the instance root and must
            # not publish them concurrently with another Trading writer.
            writes = command in _WRITES or command in _ROOT_WRITES or command in ('pricing', 'plan', 'tasks', 'web-confirm', 'export')
            writes = writes or command == 'import' and not payload.get('preview')
            if not writes and (command != 'coverage' or 'record' not in payload):
                await session.execute(text('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY'))
            if writes or command == 'coverage' and 'record' in payload:
                await platform_pg_write_gateway.acquire(session)
            await platform_pg_migrate.check_schema(session)
            if writes or command == 'coverage' and 'record' in payload:
                root.mkdir(parents=True, exist_ok=True)
            if command in _WRITES:
                return await _WRITES[command](session, payload)
            if command in _ROOT_WRITES:
                return await _ROOT_WRITES[command](session, root, payload)
            if command == 'pricing':
                return await platform_pg_pricing.pricing(session, payload, check_versions=False)
            if command == 'import':
                if payload.get('preview'):
                    return await platform_pg_import.preview(session, root, {**payload, 'preview': True})
                return await platform_pg_import.apply_import(session, root, {**payload, 'preview': False})
            if command in _READ:
                if command in ('search', 'export'):
                    return await _READ[command](session, root, payload)
                return await _READ[command](session, root)
            if command == 'history':
                return await platform_pg_history.agent_history(session)
            if command == 'invoice-show':
                return await platform_pg_invoices.invoice_show(session, root, payload.get('invoice_id'))
            if command in ('web-block', 'web-confirm'):
                block_id = payload.get('block_id')
                t.require(type(block_id) is int, 'blocks id required')
                if command == 'web-confirm':
                    return await platform_pg_confirm.confirm(session, root, block_id, payload)
                return await platform_pg_blocks.block(session, root, block_id)
            if command == 'verify':
                return t.verify_files(root, await platform_pg_backup.registered_file_rows(session), [])
            if command in ('plan', 'tasks'):
                chat = await platform_pg_chats._chat(session, payload.get('chat_id'), lock=True)
                day = payload.get('date', date.today().isoformat())
                return {'items': await platform_pg_queue.queue(session, root, chat['id'], day),
                        'recipient': bool(chat['recipient']), 'coverage_warning': core.SEARCH_COVERAGE_WARNING}
            return await _coverage(session, payload)
    finally:
        await engine.dispose()


def main(argv=None):
    parser = argparse.ArgumentParser(description='Локальный реестр PostgreSQL. JSON на stdin и stdout.')
    parser.add_argument('--root', default='.', help='корень файлов экземпляра PostgreSQL')
    parser.add_argument('command', help='поддерживаемые команды: ' + ', '.join(sorted(_COMMANDS)))
    args = parser.parse_args(argv)
    try:
        root = Path(args.root).expanduser().resolve()
        result = asyncio.run(execute(root, args.command, json.load(sys.stdin)))
    except (SQLAlchemyError, PostgresError) as error:
        response = {'ok': False, 'error': 'Ошибка PostgreSQL', 'code': type(error).__name__}
    except (ValueError, TypeError, KeyError, OSError, OverflowError, platform_pg_migrate.SchemaError) as error:
        response = {'ok': False, 'error': str(error), 'code': type(error).__name__}
    else:
        print(json.dumps({'ok': True, **result}, ensure_ascii=False))
        return 0
    print(json.dumps(response, ensure_ascii=False))
    return 1


if __name__ == '__main__':
    sys.exit(main())
