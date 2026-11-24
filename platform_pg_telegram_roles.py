"""Stage-three shared chat roles and atomic Telegram command identity."""
import base64
import hashlib
import hmac
import json
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

import platform_pg_chats as chats
import platform_pg_telegram as telegram
import platform_pg_telegram_archive as archive
import trading


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')


def _revision(value):
    return isinstance(value, str) and 0 < len(value) <= 200 and not any(0xD800 <= ord(c) <= 0xDFFF for c in value)


def _reason(value):
    return isinstance(value, str) and 1 <= len(value) <= 500 and bool(value.strip()) and not any(0xD800 <= ord(c) <= 0xDFFF for c in value)


def valid_roles(payload):
    return (set(payload) == {'source', 'source_action', 'recipient', 'expected_revision', 'reason'}
            and type(payload['source']) is bool and type(payload['recipient']) is bool
            and payload['source_action'] in ('set', 'preserve')
            and _revision(payload['expected_revision']) and _reason(payload['reason']))


def valid_id(value):
    return type(value) is int and 0 < value <= 2**53 - 1


async def _role(session, chat_id, *, lock=False):
    if not valid_id(chat_id):
        raise telegram.TelegramError(422, 'invalid_request')
    row = (await session.execute(text('SELECT id,name,source,source_basis,recipient,roles_revision FROM chats WHERE id=:id' + (' FOR UPDATE' if lock else '')),
                                 {'id': chat_id})).mappings().first()
    if row is None:
        raise telegram.TelegramError(404, 'not_found')
    return {'internal_chat_id': row['id'], 'name': row['name'], 'source': row['source'],
            'source_basis': row['source_basis'], 'recipient': bool(row['recipient']), 'revision': str(row['roles_revision'])}


async def get_roles(session_factory, chat_id):
    async with session_factory() as session:
        await chats.pin_schema(session)
        return await _role(session, chat_id)


async def update_roles(session, chat_id, payload, actor_id, *, current=None):
    current = current or await _role(session, chat_id, lock=True)
    if current['revision'] != payload['expected_revision']:
        raise telegram.TelegramError(409, 'revision_conflict')
    if payload['source_action'] == 'preserve' and current['source'] != payload['source']:
        raise telegram.TelegramError(409, 'revision_conflict')
    if payload['source_action'] == 'set' or current['recipient'] != payload['recipient']:
        source = payload['source'] if payload['source_action'] == 'set' else current['source']
        basis = 'user' if payload['source_action'] == 'set' else current['source_basis']
        await session.execute(text('UPDATE chats SET source=:source,source_basis=:basis,recipient=:recipient WHERE id=:id'),
                              {'source': source, 'basis': basis, 'recipient': int(payload['recipient']), 'id': chat_id})
        await audit(session, chat_id, 'roles', {'source': source, 'source_basis': basis,
                    'recipient': payload['recipient'], 'reason': payload['reason'], 'actor_id': actor_id})
    return await _role(session, chat_id)


async def audit(session, chat_id, action, data):
    await session.execute(text('INSERT INTO telegram_role_history(chat_id,action,data) VALUES (:chat_id,:action,CAST(:data AS jsonb))'),
                          {'chat_id': chat_id, 'action': action, 'data': json.dumps(data)})


async def execute(session_factory, key, command_key, route, payload, action, *, success_status=200, on_rollback=None):
    """Reserve, mutate and persist the safe result in one database transaction.

    Rollback cleanup is only safe before commit starts. A commit exception may
    mean the server committed but its acknowledgement was lost.
    """
    mac = telegram.body_mac(key, route, payload)
    commit_started = False
    try:
        async with session_factory.begin() as session:
            await chats.pin_schema(session)
            check = (await session.execute(text('SELECT verifier FROM telegram_bot_settings'))).scalar_one()
            if check is None or not hmac.compare_digest(check, telegram.verifier(key)):
                raise telegram.TelegramError(503, 'storage_unavailable')
            await session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended('trading.telegram.bot:' || :key, 0))"), {'key': command_key})
            row = (await session.execute(text('SELECT * FROM telegram_commands WHERE key=CAST(:key AS uuid) FOR UPDATE'),
                                         {'key': command_key})).mappings().first()
            if row:
                if row['route'] != route or not hmac.compare_digest(row['body_mac'], mac):
                    raise telegram.TelegramError(409, 'idempotency_conflict')
                if row['status'] != 'terminal':
                    raise telegram.TelegramError(409, 'operation_blocked')
                commit_started = True
                return row['http_status'], row['result']
            try:
                async with session.begin_nested():
                    result = (success_status, await action(session))
            except telegram.TelegramError as exc:
                result = (exc.status, {'code': exc.code})
            except IntegrityError as exc:
                constraint = getattr(getattr(exc.orig, '__cause__', None), 'constraint_name', None)
                if constraint not in ('telegram_active_external', 'telegram_active_internal', 'telegram_bindings_pkey', 'telegram_one_current_link'):
                    raise
                result = (409, {'code': 'binding_conflict'})
            if result[0] >= 400 and on_rollback is not None:
                await on_rollback()
            await session.execute(text("""INSERT INTO telegram_commands
                (key,route,body_mac,owner,generation,status,http_status,result)
                VALUES (CAST(:key AS uuid),:route,:mac,CAST(:owner AS uuid),1,'terminal',:status,CAST(:result AS jsonb))"""),
                {'key': command_key, 'route': route, 'mac': mac, 'owner': str(uuid4()),
                 'status': result[0], 'result': json.dumps(result[1], ensure_ascii=False)})
            commit_started = True
            return result
    except BaseException:
        if not commit_started and on_rollback is not None:
            try:
                await on_rollback()
            except Exception:
                # The original transaction failure remains authoritative; a
                # failed cleanup must not imply that the file was removed.
                pass
        raise


async def sources(session_factory, query):
    allowed = {'q', 'include_hidden', 'limit', 'cursor'}
    if set(query) - allowed or any(len(query.getlist(k)) != 1 for k in query):
        raise telegram.TelegramError(422, 'invalid_request')
    q, hidden, limit = query.get('q', ''), query.get('include_hidden', 'false'), query.get('limit', '50')
    if hidden not in ('true', 'false') or not limit.isascii() or not limit.isdigit() or not 1 <= int(limit) <= 100 or len(q) > 500:
        raise telegram.TelegramError(422, 'invalid_request')
    async with session_factory() as session:
        await chats.pin_schema(session)
        rows = (await session.execute(text("""SELECT c.id,c.name,c.source,c.source_basis,c.recipient,c.roles_revision,v.data
            FROM chats c LEFT JOIN LATERAL (
              SELECT data FROM history WHERE entity='chat' AND entity_id=c.id AND action='visibility' ORDER BY id DESC LIMIT 1
            ) v ON true WHERE c.source=TRUE ORDER BY c.name COLLATE "C",c.id"""))).mappings().all()
    items = []
    for row in rows:
        if not valid_id(row['id']):
            raise telegram.TelegramError(503, 'storage_unavailable')
        is_hidden = bool(json.loads(row['data'] or '{}').get('hidden'))
        if (hidden == 'true' or not is_hidden) and (not q or q.casefold() in row['name'].casefold()):
            items.append({'internal_chat_id': row['id'], 'name': row['name'], 'source': row['source'],
                          'source_basis': row['source_basis'], 'hidden': is_hidden,
                          'recipient': bool(row['recipient']), 'revision': str(row['roles_revision'])})
    filters = {'q': q, 'include_hidden': hidden, 'limit': int(limit)}
    digest = hashlib.sha256(_canonical(items)).hexdigest()
    offset = 0
    if query.get('cursor') is not None:
        try:
            token = archive.decode_cursor(query['cursor'])
            if not isinstance(token, dict) or set(token) != {'filters', 'digest', 'offset'} or token['filters'] != filters or token['digest'] != digest or type(token['offset']) is not int or not 0 <= token['offset'] <= len(items):
                raise ValueError()
            offset = token['offset']
        except (ValueError, TypeError, UnicodeError):
            raise telegram.TelegramError(422, 'invalid_cursor') from None
    end = min(offset + int(limit), len(items))
    cursor = base64.urlsafe_b64encode(_canonical({'filters': filters, 'digest': digest, 'offset': end})).decode().rstrip('=') if end < len(items) else None
    return {'items': items[offset:end], 'next_cursor': cursor}
