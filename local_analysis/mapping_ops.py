"""Durable, idempotent server chat-mapping operations."""
import asyncio
import hashlib
import json
from uuid import uuid4
from fastapi.responses import JSONResponse
from .store import Fault
from .submission import DefiniteRejection, UnknownReply


# Server commands for sources (source-mapping-set, source-event-register) accept only Telegram chats.
SUPPORTED_PLATFORM = 'telegram'


def _error(code):
    return {'code': code, 'request_id': str(uuid4()), 'fields': None}


def _digest(store, method, path, body):
    return hashlib.sha256(store.encode({'method': method, 'path': path, 'query': [],
        'body': {'present': True, 'value': body}}).encode()).hexdigest()


async def update(request, store, archive, target_client, body_parser, action):
    body = await body_parser(request)
    if not isinstance(body, dict) or set(body) != {'archive_chat_id', 'target_chat_id', 'expected_revision', 'reason'}:
        raise Fault(422, 'invalid_input')
    key = request.headers.get('idempotency-key')
    if not isinstance(key, str) or not 0 < len(key) <= 200:
        raise Fault(400, 'invalid_input')
    if (type(body['target_chat_id']) is not int or body['target_chat_id'] <= 0 or
            not isinstance(body['reason'], str) or not body['reason'].strip() or len(body['reason']) > 4096):
        raise Fault(422, 'invalid_input')
    digest = _digest(store, request.method, request.url.path, body)
    with store.transaction() as db:
        db.execute('''CREATE TABLE IF NOT EXISTS mapping_operations (
            key TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, context TEXT NOT NULL, state TEXT NOT NULL)''')
        existing = db.execute('SELECT * FROM operations WHERE key=?', (key,)).fetchone()
        pending = db.execute('SELECT * FROM mapping_operations WHERE key=?', (key,)).fetchone()
        if existing:
            if existing['fingerprint'] != digest:
                raise Fault(409, 'idempotency_conflict')
            if not pending or pending['state'] not in ('pending', 'sending'):
                return JSONResponse(json.loads(existing['response']), status_code=existing['status'])
            context = json.loads(pending['context'])
            if context['instance_ref'] != target_client.agent.instance_ref:
                raise Fault(409, 'snapshot_changed')
        else:
            if db.execute("SELECT 1 FROM metadata WHERE key='restore_barrier'").fetchone():
                raise Fault(409, 'snapshot_changed')
            index = archive.index()
            versions = [v for v in index.values() if v['chat_id'] == body['archive_chat_id']]
            if not versions:
                raise Fault(404, 'not_found')
            telegram = versions[0]['telegram_chat_id']
            previous = db.execute('SELECT data,scope FROM mappings WHERE chat_id=?', (body['archive_chat_id'],)).fetchone()
            if previous:
                old = json.loads(previous['data'])
                if not isinstance(body['expected_revision'], str) or old['revision'] != body['expected_revision']:
                    raise Fault(409, 'stale_revision')
                expected = {'data': previous['data'], 'scope': previous['scope']}
            else:
                if body['expected_revision'] is not None:
                    raise Fault(409, 'stale_revision')
                expected = None
            busy = db.execute("SELECT context FROM mapping_operations WHERE state IN ('pending','sending')").fetchall()
            if any(json.loads(row['context'])['archive_chat_id'] == body['archive_chat_id'] for row in busy):
                raise Fault(409, 'blocked')
            context = {'archive_chat_id': body['archive_chat_id'], 'telegram_chat_id': telegram,
                       'instance_ref': target_client.agent.instance_ref, 'expected': expected,
                       'body': body, 'namespace': str(archive.namespace)}
            db.execute('INSERT INTO mapping_operations VALUES (?,?,?,?)', (key, digest, store.encode(context), 'pending'))
            db.execute('INSERT INTO operations VALUES (?,?,?,?)', (key, digest, 409, store.encode(_error('blocked'))))
        # Restored state may contain a pending mapping whose remote outcome is unknown.
        # New writes must wait for the restore barrier, including retrying a pending key.
        if db.execute("SELECT 1 FROM metadata WHERE key='restore_barrier'").fetchone():
            raise Fault(409, 'snapshot_changed')
    try:
        target = await asyncio.to_thread(target_client.chat, body['target_chat_id'])
    except DefiniteRejection as exc:
        if exc.code == 'not_found':
            # This is a definitive read-only preflight result. No server write
            # was attempted, so a different operation can proceed for the chat.
            with store.transaction() as db:
                pending = db.execute('SELECT state FROM mapping_operations WHERE key=?', (key,)).fetchone()
                existing = db.execute('SELECT status,response FROM operations WHERE key=?', (key,)).fetchone()
                if pending['state'] == 'sending':
                    raise Fault(503, 'server_unavailable')
                if pending['state'] != 'pending':
                    return JSONResponse(json.loads(existing['response']), status_code=existing['status'])
                error = _error('not_found')
                db.execute("UPDATE mapping_operations SET state='rejected' WHERE key=?", (key,))
                db.execute('UPDATE operations SET status=404,response=? WHERE key=?', (store.encode(error), key))
            return JSONResponse(error, status_code=404)
        raise Fault(503, 'server_unavailable') from None
    except (UnknownReply, OSError, ValueError):
        raise Fault(503, 'server_unavailable') from None
    if target.get('platform') != SUPPORTED_PLATFORM:
        # The server registers sources only for Telegram chats. Refusing here, before any write, is
        # definite and leaves nothing half-sent; an unknown outcome would block this chat for good.
        with store.transaction() as db:
            pending = db.execute('SELECT state FROM mapping_operations WHERE key=?', (key,)).fetchone()
            existing = db.execute('SELECT status,response FROM operations WHERE key=?', (key,)).fetchone()
            if pending['state'] == 'sending':
                raise Fault(503, 'server_unavailable')
            if pending['state'] != 'pending':
                return JSONResponse(json.loads(existing['response']), status_code=existing['status'])
            error = _error('target_platform_unsupported')
            db.execute("UPDATE mapping_operations SET state='rejected' WHERE key=?", (key,))
            db.execute('UPDATE operations SET status=422,response=? WHERE key=?', (store.encode(error), key))
        return JSONResponse(error, status_code=422)
    with store.transaction() as db:
        pending = db.execute('SELECT state FROM mapping_operations WHERE key=?', (key,)).fetchone()
        existing = db.execute('SELECT status,response FROM operations WHERE key=?', (key,)).fetchone()
        if pending['state'] not in ('pending', 'sending'):
            return JSONResponse(json.loads(existing['response']), status_code=existing['status'])
        if db.execute("SELECT 1 FROM metadata WHERE key='restore_barrier'").fetchone():
            raise Fault(409, 'snapshot_changed')
        db.execute("UPDATE mapping_operations SET state='sending' WHERE key=?", (key,))
    try:
        revision = await asyncio.to_thread(target_client.set_mapping, context['namespace'],
            context['telegram_chat_id'], body['target_chat_id'], body['expected_revision'], body['reason'], key)
        target['revision'] = revision
    except DefiniteRejection:
        # A server-side conflict may describe a later update following a
        # previously committed attempt whose response was lost. Preserve the
        # dispatch marker until that original operation is reconciled.
        raise Fault(503, 'server_unavailable') from None
    except (UnknownReply, OSError, ValueError):
        raise Fault(503, 'server_unavailable') from None
    with store.transaction() as db:
        existing = db.execute('SELECT * FROM operations WHERE key=?', (key,)).fetchone()
        pending = db.execute('SELECT * FROM mapping_operations WHERE key=?', (key,)).fetchone()
        if pending['state'] not in ('pending', 'sending'):
            return JSONResponse(json.loads(existing['response']), status_code=existing['status'])
        current = db.execute('SELECT data,scope FROM mappings WHERE chat_id=?', (body['archive_chat_id'],)).fetchone()
        actual = {'data': current['data'], 'scope': current['scope']} if current else None
        try:
            if (db.execute("SELECT 1 FROM metadata WHERE key='restore_barrier'").fetchone()
                    or actual != context['expected'] or target.get('instance_ref') != context['instance_ref']):
                raise Fault(409, 'snapshot_changed')
            versions = [v for v in archive.index().values() if v['chat_id'] == context['archive_chat_id']]
            if not versions or versions[0]['telegram_chat_id'] != context['telegram_chat_id']:
                raise Fault(409, 'snapshot_changed')
            status, result = action(db, body, target_override=target)
        except Fault as exc:
            status, result = exc.status, _error(exc.code)
        db.execute("UPDATE mapping_operations SET state=? WHERE key=?", ('confirmed' if status == 200 else 'conflict', key))
        db.execute('UPDATE operations SET status=?,response=? WHERE key=?', (status, store.encode(result), key))
    return JSONResponse(result, status_code=status)
