"""Stage-three confirmed bindings and immutable link periods."""
import asyncio
import base64
import datetime as dt
import hashlib
import json
from uuid import UUID

from sqlalchemy import text
from starlette.datastructures import QueryParams

import platform_pg_chats as chats
import platform_pg_telegram as telegram
import platform_pg_telegram_archive as archive
import platform_pg_telegram_roles as roles


def _uuid(value):
    try:
        return isinstance(value, str) and str(UUID(value)) == value
    except (TypeError, ValueError):
        return False


def valid_binding(payload):
    expected = {'action', 'binding_id', 'expected_revision', 'internal_chat_id', 'expected_chat_revision',
                'source', 'source_action', 'recipient', 'reason'}
    if set(payload) != expected or not _uuid(payload['binding_id']) or not roles._revision(payload['expected_revision']) or not roles._reason(payload['reason']):
        return False
    if type(payload['source']) is not bool or type(payload['recipient']) is not bool or payload['source_action'] not in ('set', 'preserve'):
        return False
    if payload['action'] == 'unbind':
        return (payload['internal_chat_id'] is None and payload['expected_chat_revision'] is None
                and not payload['source'] and not payload['recipient'] and payload['source_action'] == 'preserve')
    return (payload['action'] in ('bind', 'set_roles') and roles.valid_id(payload['internal_chat_id'])
            and roles._revision(payload['expected_chat_revision']) and (payload['source'] or payload['recipient']))


def _scan(items, bot_id):
    rows, unavailable = [], set()
    for item in items:
        if item['access'] != 'available':
            unavailable.add(item['archive_namespace'])
            continue
        try:
            cursor = None
            collected = []
            while True:
                data = {'scope': 'all', 'limit': '100'}
                if cursor:
                    data['cursor'] = cursor
                page = archive.candidates([item], bot_id, QueryParams(data))
                collected.extend(page['items'])
                cursor = page['next_cursor']
                if not cursor:
                    break
            rows.extend(collected)
        except (archive.ArchiveError, OSError, ValueError, TypeError):
            unavailable.add(item['archive_namespace'])
    return rows, unavailable


async def _snapshots(session):
    records = (await session.execute(text('''SELECT b.*,c.name,c.source,c.recipient FROM telegram_bindings b
        LEFT JOIN chats c ON c.id=b.internal_chat_id'''))).mappings().all()
    links = (await session.execute(text('''SELECT binding_id,internal_chat_id,linked_at,unlinked_at,reason
        FROM telegram_binding_links ORDER BY linked_at,id'''))).mappings().all()
    grouped = {}
    for link in links:
        if link['unlinked_at'] is not None:
            grouped.setdefault(str(link['binding_id']), []).append({'internal_chat_id': link['internal_chat_id'],
                'linked_at': link['linked_at'].isoformat(), 'unlinked_at': link['unlinked_at'].isoformat(),
                'reason': link['reason'], 'current': False})
    return records, grouped


def _dto(row, history, candidate=None, unavailable=False):
    if (row['internal_chat_id'] is not None and not roles.valid_id(row['internal_chat_id'])) or any(not roles.valid_id(link['internal_chat_id']) for link in history):
        raise telegram.TelegramError(503, 'storage_unavailable')
    link = None if row['internal_chat_id'] is None else {
        'internal_chat_id': row['internal_chat_id'], 'linked_at': row['linked_at'].isoformat(),
        'unlinked_at': None, 'current': True}
    current_state = ('conflict' if candidate and candidate['state'] == 'conflict' else 'unavailable' if unavailable
                     else 'bound' if link else 'unbound')
    return {'binding_id': str(row['binding_id']), 'current_link': link, 'historical_links': history,
            'lifecycle': row['lifecycle'], 'bot_id': row['bot_id'], 'telegram_chat_id': row['telegram_chat_id'],
            'telegram_title': candidate['telegram_title'] if candidate else row['telegram_title'],
            'internal_chat_id': row['internal_chat_id'], 'internal_name': row['name'],
            'chat_type': candidate['chat_type'] if candidate else row['chat_type'],
            'recipient': bool(row['recipient']) if link else False, 'source': bool(row['source']) if link else False,
            'revision': str(row['revision']), 'provenance': row['provenance'], 'state': current_state,
            'send_capability': 'unknown', 'last_seen_at': candidate['last_seen_at'] if candidate else
                row['last_seen_at'].isoformat() if row['last_seen_at'] else None}


def _parse_query(query):
    allowed = {'q', 'state', 'internal_chat_id', 'scope', 'archive_namespace', 'limit', 'cursor'}
    if set(query) - allowed or any(len(query.getlist(k)) != 1 for k in query):
        raise telegram.TelegramError(422, 'invalid_request')
    q, state, scope = query.get('q', ''), query.get('state'), query.get('scope', 'active')
    namespace, internal, limit = query.get('archive_namespace'), query.get('internal_chat_id'), query.get('limit', '50')
    if (len(q) > 500 or state not in (None, 'unbound', 'bound', 'unavailable', 'conflict') or scope not in ('active', 'history', 'all')
            or (namespace is not None and not _uuid(namespace)) or not limit.isascii() or not limit.isdigit() or not 1 <= int(limit) <= 100):
        raise telegram.TelegramError(422, 'invalid_request')
    if internal is not None and (not internal.isascii() or not internal.isdigit() or not roles.valid_id(int(internal))):
        raise telegram.TelegramError(422, 'invalid_request')
    return {'q': q, 'state': state, 'scope': scope, 'archive_namespace': namespace, 'internal_chat_id': internal, 'limit': int(limit)}


async def list_bindings(session_factory, query):
    filters = _parse_query(query)
    async with session_factory() as session:
        await session.execute(text('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY'))
        await chats.pin_schema(session)
        bot_id = (await session.execute(text('SELECT bot_id FROM telegram_bot_settings'))).scalar_one()
        records, histories = await _snapshots(session)
    try:
        items = await asyncio.to_thread(archive.registry)
        candidates, unavailable = await asyncio.to_thread(_scan, items, bot_id)
    except (archive.ArchiveError, OSError, ValueError, TypeError):
        if not records:
            raise telegram.TelegramError(503, 'archive_unavailable') from None
        items, candidates, unavailable = [], [], set()
    by_id = {item['binding_id']: item for item in candidates}
    known = {item['archive_namespace'] for item in items}
    rows = []
    for row in records:
        key = str(row['binding_id'])
        namespace = str(row['archive_namespace'])
        candidate = by_id.pop(key, None)
        absent = (namespace in unavailable or namespace not in known or candidate is None or row['bot_id'] != bot_id
                  or not candidate['provenance'] or candidate['provenance']['identity'] != 'confirmed'
                  or candidate['provenance']['observer_bot_id'] != row['bot_id'])
        rows.append(_dto(row, histories.get(key, []), candidate, unavailable=absent))
    rows.extend(by_id.values())
    if not rows and (not items or unavailable):
        raise telegram.TelegramError(503, 'archive_unavailable')
    output = []
    for row in rows:
        namespace = row['provenance']['archive_namespace'] if row['provenance'] else None
        if filters['scope'] != 'all' and row['lifecycle'] != ('active' if filters['scope'] == 'active' else 'historical'):
            continue
        if filters['archive_namespace'] is not None and namespace != filters['archive_namespace']:
            continue
        if filters['state'] is not None and row['state'] != filters['state']:
            continue
        if filters['q'] and filters['q'].casefold() not in (row['telegram_title'] or '').casefold() and filters['q'].casefold() not in (row['internal_name'] or '').casefold():
            continue
        if filters['internal_chat_id'] is not None:
            identifier = int(filters['internal_chat_id'])
            if row['internal_chat_id'] != identifier and not any(link['internal_chat_id'] == identifier for link in row['historical_links']):
                continue
        output.append(row)
    output.sort(key=lambda item: (item['telegram_title'] or '', item['telegram_chat_id'], item['binding_id']))
    digest = hashlib.sha256(roles._canonical(output)).hexdigest()
    offset = 0
    if query.get('cursor') is not None:
        try:
            cursor = query['cursor']
            saved = archive.decode_cursor(cursor)
            if not isinstance(saved, dict) or set(saved) != {'filters', 'digest', 'offset'} or saved['filters'] != filters or saved['digest'] != digest or type(saved['offset']) is not int or not 0 <= saved['offset'] <= len(output):
                raise ValueError()
            offset = saved['offset']
        except (ValueError, TypeError, UnicodeError):
            raise telegram.TelegramError(422, 'invalid_cursor') from None
    end = min(offset + filters['limit'], len(output))
    cursor = base64.urlsafe_b64encode(roles._canonical({'filters': filters, 'digest': digest, 'offset': end})).decode().rstrip('=') if end < len(output) else None
    return {'items': output[offset:end], 'next_cursor': cursor}


async def candidate_for_bind(session, binding_id):
    bot_id = (await session.execute(text('SELECT bot_id FROM telegram_bot_settings'))).scalar_one()
    try:
        items = await asyncio.to_thread(archive.registry)
        found, unavailable = await asyncio.to_thread(_scan, items, bot_id)
    except (archive.ArchiveError, OSError, ValueError, TypeError):
        raise telegram.TelegramError(503, 'archive_unavailable') from None
    result = next((item for item in found if item['binding_id'] == binding_id), None)
    if result is None and (not items or unavailable):
        raise telegram.TelegramError(503, 'archive_unavailable')
    return result


async def update_binding(session, payload, actor_id, candidate):
    binding_id = payload['binding_id']
    # The binding advisory lock serializes first binds as well as updates.
    await session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended('telegram.binding:' || :id, 0))"), {'id': binding_id})
    # Match /bot: settings precedes chat locks and the FK locks taken by audit.
    bot_id = (await session.execute(text('SELECT bot_id FROM telegram_bot_settings FOR UPDATE'))).scalar_one()
    current_role = None
    if payload['action'] != 'unbind':
        current_role = await roles._role(session, payload['internal_chat_id'], lock=True)
        if current_role['revision'] != payload['expected_chat_revision']:
            raise telegram.TelegramError(409, 'revision_conflict')
    row = (await session.execute(text('SELECT * FROM telegram_bindings WHERE binding_id=CAST(:id AS uuid) FOR UPDATE'),
                                 {'id': binding_id})).mappings().first()
    if row is None:
        if payload['action'] != 'bind' or candidate is None:
            raise telegram.TelegramError(404, 'not_found')
        if candidate['revision'] != payload['expected_revision']:
            raise telegram.TelegramError(409, 'revision_conflict')
        provenance = candidate['provenance']
        if (candidate['state'] != 'unbound' or candidate['lifecycle'] != 'active' or not provenance
                or provenance['identity'] != 'confirmed' or provenance['observer_bot_id'] != bot_id
                or candidate['bot_id'] != bot_id):
            raise telegram.TelegramError(409, 'binding_conflict')
        duplicate = await session.scalar(text("""SELECT EXISTS (SELECT 1 FROM telegram_bindings WHERE lifecycle='active'
            AND bot_id=:bot AND (telegram_chat_id=:external OR internal_chat_id=:internal))"""),
            {'bot': bot_id, 'external': candidate['telegram_chat_id'], 'internal': payload['internal_chat_id']})
        if duplicate:
            raise telegram.TelegramError(409, 'binding_conflict')
        role_payload = {'source': payload['source'], 'source_action': payload['source_action'],
                        'recipient': payload['recipient'], 'expected_revision': payload['expected_chat_revision'], 'reason': payload['reason']}
        await roles.update_roles(session, payload['internal_chat_id'], role_payload, actor_id, current=current_role)
        await session.execute(text("""INSERT INTO telegram_bindings
            (binding_id,archive_namespace,telegram_chat_id,bot_id,lifecycle,internal_chat_id,linked_at,telegram_title,chat_type,provenance,last_seen_at)
            VALUES (CAST(:id AS uuid),CAST(:namespace AS uuid),:external,:bot,'active',:internal,now(),:title,:type,CAST(:provenance AS jsonb),CAST(:seen AS timestamptz))"""),
            {'id': binding_id, 'namespace': provenance['archive_namespace'], 'external': candidate['telegram_chat_id'],
             'bot': bot_id, 'internal': payload['internal_chat_id'], 'title': candidate['telegram_title'],
             'type': candidate['chat_type'], 'provenance': json.dumps(provenance),
             'seen': dt.datetime.fromisoformat(candidate['last_seen_at'].replace('Z', '+00:00')) if candidate['last_seen_at'] else None})
        await session.execute(text('''INSERT INTO telegram_binding_links(binding_id,internal_chat_id,linked_at,reason)
            SELECT binding_id,internal_chat_id,linked_at,:reason FROM telegram_bindings WHERE binding_id=CAST(:id AS uuid)'''),
            {'id': binding_id, 'reason': payload['reason']})
    else:
        if str(row['revision']) != payload['expected_revision']:
            raise telegram.TelegramError(409, 'revision_conflict')
        if row['lifecycle'] != 'active' or row['bot_id'] != bot_id:
            raise telegram.TelegramError(409, 'bot_mismatch')
        if payload['action'] == 'unbind':
            if row['internal_chat_id'] is None:
                raise telegram.TelegramError(409, 'binding_conflict')
            await session.execute(text("UPDATE telegram_binding_links SET unlinked_at=now(),reason=:reason WHERE binding_id=CAST(:id AS uuid) AND unlinked_at IS NULL"), {'id': binding_id, 'reason': payload['reason']})
            await session.execute(text("UPDATE telegram_bindings SET internal_chat_id=NULL,linked_at=NULL,revision=gen_random_uuid() WHERE binding_id=CAST(:id AS uuid)"), {'id': binding_id})
        else:
            if payload['action'] == 'bind' and row['internal_chat_id'] is not None:
                raise telegram.TelegramError(409, 'binding_conflict')
            if payload['action'] == 'set_roles' and row['internal_chat_id'] != payload['internal_chat_id']:
                raise telegram.TelegramError(409, 'binding_conflict')
            if payload['action'] == 'bind':
                if candidate is None or candidate['state'] != 'unbound' or not candidate['provenance'] or candidate['provenance']['identity'] != 'confirmed' or candidate['provenance']['observer_bot_id'] != bot_id:
                    raise telegram.TelegramError(409, 'binding_conflict')
                duplicate = await session.scalar(text("""SELECT EXISTS (SELECT 1 FROM telegram_bindings WHERE lifecycle='active'
                    AND bot_id=:bot AND internal_chat_id=:internal AND binding_id<>CAST(:id AS uuid))"""),
                    {'bot': bot_id, 'internal': payload['internal_chat_id'], 'id': binding_id})
                if duplicate:
                    raise telegram.TelegramError(409, 'binding_conflict')
            role_payload = {'source': payload['source'], 'source_action': payload['source_action'],
                            'recipient': payload['recipient'], 'expected_revision': payload['expected_chat_revision'], 'reason': payload['reason']}
            await roles.update_roles(session, payload['internal_chat_id'], role_payload, actor_id, current=current_role)
            if payload['action'] == 'bind':
                await session.execute(text("UPDATE telegram_bindings SET internal_chat_id=:internal,linked_at=now(),revision=gen_random_uuid() WHERE binding_id=CAST(:id AS uuid)"), {'id': binding_id, 'internal': payload['internal_chat_id']})
                await session.execute(text('''INSERT INTO telegram_binding_links(binding_id,internal_chat_id,linked_at,reason)
                    SELECT binding_id,internal_chat_id,linked_at,:reason FROM telegram_bindings WHERE binding_id=CAST(:id AS uuid)'''), {'id': binding_id, 'reason': payload['reason']})
            else:
                await session.execute(text('UPDATE telegram_bindings SET revision=gen_random_uuid() WHERE binding_id=CAST(:id AS uuid)'), {'id': binding_id})
    await roles.audit(session, payload['internal_chat_id'] or row['internal_chat_id'], 'telegram_binding',
                      {'binding_id': binding_id, 'action': payload['action'], 'reason': payload['reason'], 'actor_id': actor_id})
    records, histories = await _snapshots(session)
    final = next(record for record in records if str(record['binding_id']) == binding_id)
    return {'binding': _dto(final, histories.get(binding_id, []), candidate)}
