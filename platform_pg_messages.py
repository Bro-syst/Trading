"""Source message queries for the isolated PostgreSQL platform."""
from datetime import date
import json
import re
from pathlib import Path

from sqlalchemy import text
from starlette.concurrency import run_in_threadpool

import agent_api
import file_service
import trading


async def _message(session, identifier, *, lock=False):
    trading.require(type(identifier) is int and -(2**63) <= identifier < 2**63, 'message id required')
    statement = 'SELECT * FROM messages WHERE id=:id'
    if lock:
        statement += ' FOR UPDATE'
    message = (await session.execute(text(statement), {'id': identifier})).mappings().one_or_none()
    trading.require(message is not None, 'message not found')
    await _require_legacy_message(session, identifier)
    return message


async def _require_legacy_message(session, identifier):
    version = await session.scalar(text('SELECT version FROM platform_schema_version'))
    if version >= 20:
        if await session.scalar(text("SELECT current_setting('trading.wa_position_write', true)")) == 'on':
            return
        is_whatsapp = await session.scalar(text("SELECT EXISTS(SELECT 1 FROM s1_source_event WHERE message_id=:id AND platform='whatsapp')"),
                                           {'id': identifier})
        trading.require(not is_whatsapp, 'message not found')


async def legacy_message_filter(session, message_expression):
    """SQL predicate excluding WA source messages from legacy projections."""
    trading.require(re.fullmatch(r'[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*', message_expression) is not None,
                    'invalid message expression')
    version = await session.scalar(text('SELECT version FROM platform_schema_version'))
    if version < 20:
        return ''
    return (" AND NOT EXISTS (SELECT 1 FROM s1_source_event wa_legacy_filter "
            "WHERE wa_legacy_filter.platform='whatsapp' AND wa_legacy_filter.message_id=" + message_expression + ')')


async def legacy_term_filter(session, term_expression):
    """Hide all v4 positions, including those with a Telegram primary source."""
    trading.require(re.fullmatch(r'[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*', term_expression) is not None,
                    'invalid term expression')
    version = await session.scalar(text('SELECT version FROM platform_schema_version'))
    if version < 20:
        return ''
    return (" AND NOT EXISTS (SELECT 1 FROM s1_position wa_legacy_position "
            "WHERE wa_legacy_position.contract_version=4 AND wa_legacy_position.term_id=" + term_expression + ')')


async def legacy_history_filter(session, history_expression):
    trading.require(re.fullmatch(r'[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*', history_expression) is not None,
                    'invalid history expression')
    version = await session.scalar(text('SELECT version FROM platform_schema_version'))
    if version < 20:
        return ''
    return (" AND NOT EXISTS (SELECT 1 FROM s1_wa_history_provenance wa_legacy_history "
            "WHERE wa_legacy_history.history_id=" + history_expression + ')')


async def require_legacy_terms_and_documents(session, term_ids, document_ids):
    """Fail closed if a legacy block references WA-derived business data."""
    version = await session.scalar(text('SELECT version FROM platform_schema_version'))
    if version < 20:
        return
    if await session.scalar(text("SELECT current_setting('trading.wa_position_write', true)")) == 'on':
        return
    hidden = await session.scalar(text("""SELECT EXISTS (
        SELECT 1 FROM s1_source_event e WHERE e.platform='whatsapp' AND (
            EXISTS(SELECT 1 FROM offers o JOIN terms t ON t.offer_id=o.id
                   WHERE o.message_id=e.message_id AND t.id=ANY(:terms))
            OR EXISTS(SELECT 1 FROM documents d WHERE d.message_id=e.message_id AND d.id=ANY(:documents))
        )) OR EXISTS (SELECT 1 FROM s1_position p WHERE p.contract_version=4 AND p.term_id=ANY(:terms))"""),
        {'terms': term_ids, 'documents': document_ids})
    trading.require(not hidden, 'Данные недоступны в этой версии API')


async def message_show(session, root, payload):
    trading.require(set(payload) == {'message_id'}, 'message id required')
    message = await _message(session, payload['message_id'])
    return await run_in_threadpool(agent_api.message_show, root, message)


async def browser_message_show(session, root, identifier):
    trading.require(-(2**63) <= identifier < 2**63, f'messages {identifier} not found')
    await _require_legacy_message(session, identifier)
    message = (await session.execute(text("""
        SELECT m.id, m.text, m.date, m.time, m.author, m.path, m.sha256, c.name AS chat,
               (SELECT data FROM history
                WHERE entity='chat' AND entity_id=c.id AND action='platform'
                ORDER BY id DESC LIMIT 1) AS platform_event
        FROM messages m JOIN chats c ON c.id=m.chat_id
        WHERE m.id=:id
    """), {'id': identifier})).mappings().one_or_none()
    trading.require(message is not None, f'messages {identifier} not found')
    intact = await run_in_threadpool(agent_api.message_source_intact, root, message)
    trading.require(intact, 'Исходник отсутствует или изменён')
    event = message['platform_event']
    return {**{field: message[field] for field in ('id', 'text', 'date', 'time', 'author', 'chat')},
            'platform': json.loads(event).get('platform') if event is not None else None}


async def source_read(session, root, payload):
    trading.require(set(payload) == {'message_id'}, 'message id required')
    message = await _message(session, payload['message_id'])
    return await run_in_threadpool(agent_api.source_read, root, message)


def _save_source(root, message_date, chat, suffix, data, saved):
    path = trading.save_file(root, f'дни/{message_date}/входящие/chat-{chat}', suffix, data)
    saved.append(path)
    return path


async def ingest_attachment(session, root, payload, saved):
    trading.require(set(payload) == {'message_id', 'name', 'data'}, 'invalid attachment')
    message = await _message(session, payload['message_id'], lock=True)
    message_id = message['id']

    def save():
        name, data = agent_api.decode_source_attachment(message, payload)
        path = _save_source(root, message['date'], message['chat_id'], Path(name).suffix, data, saved)
        return name, path, trading.sha(data)

    name, path, digest = await file_service.wait_file_worker(run_in_threadpool(save))
    await session.execute(text("""
        UPDATE messages SET source_file=:name, source_copy_path=:path, source_copy_sha256=:digest
        WHERE id=:id
    """), {'id': message_id, 'name': name, 'path': path, 'digest': digest})
    await _history(session, message_id, 'source_attachment', {
        'name': name, 'path': path, 'sha256': digest, 'source': 'API агента',
    })
    return {'message_id': message_id, 'name': name, 'sha256': digest}


def _text_field(value):
    if isinstance(value, bool):
        return str(int(value))
    trading.require(value is None or isinstance(value, (str, int, float)), 'invalid message metadata')
    return value if value is None or isinstance(value, str) else str(value)


async def ingest(session, root, payload, saved, *, local_source_file=False):
    if not local_source_file:
        trading.require('source_file' not in payload, 'source_file is not accepted by the agent API')
    chat = payload.get('chat_id')
    trading.require(type(chat) is int and -(2**63) <= chat < 2**63, 'chats id required')
    existing_chat = await session.scalar(text('SELECT id FROM chats WHERE id=:id FOR UPDATE'), {'id': chat})
    trading.require(existing_chat is not None, f'chats {chat} not found' if local_source_file else 'chat not found')
    message_date = payload.get('date', date.today().isoformat())
    trading.valid_date(message_date)
    original = payload.get('text')
    trading.require(isinstance(original, str) and original, 'text required')
    source_id = payload.get('source_id')
    trading.require(source_id is None or isinstance(source_id, str) and source_id, 'invalid source_id')
    trading.require(source_id is None or '\0' not in source_id, 'invalid source_id')
    data = original.encode()
    digest = trading.sha(data)
    version = 1
    if source_id is not None:
        schema_version = await session.scalar(text('SELECT version FROM platform_schema_version'))
        if schema_version >= 20:
            wa_source = await session.scalar(text("""SELECT EXISTS(SELECT 1 FROM messages m
                JOIN s1_source_event e ON e.message_id=m.id AND e.platform='whatsapp'
                WHERE m.chat_id=:chat AND m.source_id=:source)"""), {'chat': chat, 'source': source_id})
            trading.require(not wa_source, 'source unavailable')
        previous = (await session.execute(text("""
            SELECT id, version, sha256 FROM messages
            WHERE chat_id=:chat AND source_id=:source ORDER BY version DESC LIMIT 1
        """), {'chat': chat, 'source': source_id})).mappings().one_or_none()
        if previous is not None:
            await _require_legacy_message(session, previous['id'])
            if previous['sha256'] == digest:
                return {'message_id': previous['id'], 'duplicate': True}
            version = previous['version'] + 1
    else:
        predicate = await legacy_message_filter(session, 'm.id')
        duplicate = await session.scalar(text("""
            SELECT EXISTS (SELECT 1 FROM messages m WHERE chat_id=:chat AND sha256=:digest {predicate})
        """.replace('{predicate}', predicate)), {'chat': chat, 'digest': digest})
    heading = payload.get('source_heading')
    source_file = payload.get('source_file')
    trading.require(source_file is None or isinstance(source_file, str) and source_file, 'invalid source_file')
    trading.require(heading is None or isinstance(heading, str), 'invalid source_heading')
    author = _text_field(payload.get('author'))
    time = _text_field(payload.get('time'))
    trading.require(not any('\0' in value for value in (original, author, time, heading) if value is not None),
                    'message contains unsupported null characters')

    reply = payload.get('reply_block_id')
    if reply is not None:
        import platform_pg_blocks
        trading.require(type(reply) is int and -(2**63) <= reply < 2**63,
                        'blocks id required' if local_source_file else 'block id required')
        await platform_pg_blocks.require_legacy_block(session, reply)
        block_chat = await session.scalar(text('SELECT chat_id FROM blocks WHERE id=:id'), {'id': reply})
        trading.require(block_chat is not None, f'blocks {reply} not found' if local_source_file else 'block not found')
        trading.require(block_chat == chat, 'reply block belongs to another chat')

    def save():
        source_path = source_data = None
        if source_file is not None:
            source_path = Path(source_file).expanduser()
            source_path = (source_path if source_path.is_absolute() else root / source_path).resolve()
            trading.require(source_path.is_file(), 'source_file not found')
            source_data = source_path.read_bytes()
        path = _save_source(root, message_date, chat, '.txt', data, saved)
        if source_data is None:
            return path, None, None
        copy = _save_source(root, message_date, chat, source_path.suffix, source_data, saved)
        return path, copy, trading.sha(source_data)

    path, source_copy, source_hash = await file_service.wait_file_worker(run_in_threadpool(save))
    message_id = await session.scalar(text("""
        INSERT INTO messages(chat_id, date, time, author, source_id, version, text, path, sha256,
                             source_file, source_heading, source_copy_path, source_copy_sha256,
                             reply_block_id, registered_at)
        VALUES (:chat,:date,:time,:author,:source_id,:version,:text,:path,:digest,
                :file,:heading,:copy,:hash,:reply,:now)
        RETURNING id
    """), {'chat': chat, 'date': message_date, 'time': time, 'author': author, 'source_id': source_id,
           'version': version, 'text': original, 'path': path, 'digest': digest, 'heading': heading,
           'file': source_file, 'copy': source_copy, 'hash': source_hash, 'reply': reply, 'now': trading.now()})
    await _history(session, message_id, 'ingest', {'path': path, 'version': version})
    warnings = ['possible_duplicate'] if source_id is None and duplicate else []
    return {'message_id': message_id, 'path': path, 'source_copy_path': source_copy, 'source_file': source_file,
            'source_heading': heading, 'version': version, 'warnings': warnings}


async def _history(session, message_id, action, data):
    await session.execute(text("""
        INSERT INTO history(entity, entity_id, action, data, at)
        VALUES ('message', :id, :action, :data, :now)
    """), {'id': message_id, 'action': action, 'data': trading.canonical(data), 'now': trading.now()})


async def field_provenance(session, term):
    candidates = trading.provenance_candidates(term)
    predicate = await legacy_message_filter(session, 'm.id') if candidates else ''
    messages = {
        row['id']: row for row in (await session.execute(text("""
            SELECT m.id,m.path,m.chat_id,m.date,m.text FROM messages m WHERE m.id=ANY(CAST(:ids AS bigint[])) {predicate}
        """.replace('{predicate}', predicate)), {'ids': [item['message_id'] for item in candidates.values()
                       if -(2**63) <= item['message_id'] < 2**63]})).mappings()
    } if candidates else {}
    return trading.provenance_projection(candidates, messages)
