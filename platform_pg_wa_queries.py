"""Authenticated cursor pages for the experimental WhatsApp source API."""
import base64
import hashlib
import hmac
import json
import os
from uuid import UUID

from sqlalchemy import text

import platform_pg_sources_v1 as legacy
import platform_pg_wa_mapping as mapping
import trading as t


def _secret():
    key = os.environ.get('AGENT_API_KEY', '').encode('utf-8')
    t.require(bool(key), 'cursor key unavailable')
    return key


def _encode(instance, command, scope, limit, last):
    scope_hash = hashlib.sha256(json.dumps(scope, ensure_ascii=False, separators=(',', ':')).encode('utf-8')).hexdigest()
    body = json.dumps([str(instance), command, scope_hash, limit, str(last)], ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    tag = hmac.new(_secret(), body, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(body + tag).decode('ascii').rstrip('=')


def _decode(cursor, instance, command, scope, limit):
    if cursor is None:
        return UUID(int=0)
    t.require(isinstance(cursor, str) and 1 <= len(cursor) <= 512, 'invalid cursor')
    try:
        raw = base64.b64decode(cursor + '=' * (-len(cursor) % 4), altchars=b'-_', validate=True)
        t.require(len(raw) > 32, 'invalid cursor')
        body, tag = raw[:-32], raw[-32:]
        t.require(hmac.compare_digest(tag, hmac.new(_secret(), body, hashlib.sha256).digest()), 'invalid cursor')
        parsed = json.loads(body.decode('utf-8'))
        t.require(isinstance(parsed, list) and len(parsed) == 5, 'invalid cursor')
        if parsed[0] != str(instance):
            raise mapping.InstanceMismatch('instance mismatch')
        scope_hash = hashlib.sha256(json.dumps(scope, ensure_ascii=False, separators=(',', ':')).encode('utf-8')).hexdigest()
        t.require(parsed[1:4] == [command, scope_hash, limit], 'invalid cursor')
        return legacy._uuid(parsed[4])
    except mapping.InstanceMismatch:
        raise
    except (ValueError, TypeError, UnicodeError, IndexError):
        raise ValueError('invalid cursor') from None


async def pages(session, request):
    command, payload = request['command'], request['payload']
    expected = {'schema_version', 'instance_ref', 'cursor', 'limit'}
    expected.add('source' if command == 'wa-source-find-v2' else 'observation_id')
    t.require(command in ('wa-source-find-v2', 'wa-source-history-v2') and set(payload) == expected, 'invalid request')
    t.require(type(payload['schema_version']) is int and payload['schema_version'] == 2
              and type(payload['limit']) is int and 1 <= payload['limit'] <= 100, 'invalid request')
    instance = legacy._uuid(payload['instance_ref'])
    if await session.scalar(text('SELECT instance_ref FROM platform_instance WHERE singleton')) != instance:
        raise mapping.InstanceMismatch('instance mismatch')
    limit = payload['limit']
    if command == 'wa-source-find-v2':
        source = payload['source']
        legacy._object(source, ('platform', 'archive_namespace', 'session_id', 'source_chat_id'))
        t.require(source['platform'] == 'whatsapp', 'invalid source')
        for name in ('session_id', 'source_chat_id'):
            t.require(isinstance(source[name], str) and 0 < len(source[name]) <= 512 and '\0' not in source[name], 'invalid source')
        namespace = legacy._uuid(source['archive_namespace'])
        scope = [str(namespace), source['session_id'], source['source_chat_id']]
        after = _decode(payload['cursor'], instance, command, scope, limit)
        ids = (await session.execute(text('''SELECT id FROM s1_source_observation WHERE platform='whatsapp'
            AND archive_namespace=:ns AND wa_session_id=:session AND wa_chat_id=:chat AND id>:after ORDER BY id LIMIT :count'''),
            {'ns': namespace, 'session': source['session_id'], 'chat': source['source_chat_id'], 'after': after, 'count': limit+1})).scalars().all()
        more, visible = len(ids) > limit, ids[:limit]
        result = {'observation_ids': [str(item) for item in visible],
                  'next_cursor': _encode(instance, command, scope, limit, visible[-1]) if more else None}
    else:
        observation = legacy._uuid(payload['observation_id'])
        scope = str(observation)
        after = _decode(payload['cursor'], instance, command, scope, limit)
        if not await session.scalar(text("SELECT 1 FROM s1_source_observation WHERE id=:id AND platform='whatsapp'"), {'id': observation}):
            raise LookupError('observation not found')
        ids = (await session.execute(text('''SELECT event_id FROM (
            SELECT event_id FROM s1_source_event WHERE observation_id=:id AND platform='whatsapp'
            UNION ALL SELECT event_id FROM s1_wa_revocation WHERE observation_id=:id
            ) facts WHERE event_id>:after ORDER BY event_id LIMIT :count'''),
            {'id': observation, 'after': after, 'count': limit+1})).scalars().all()
        state = (await session.execute(text('''SELECT
            EXISTS(SELECT 1 FROM s1_source_event WHERE observation_id=:id AND current_state='uncertain') AS uncertain,
            EXISTS(SELECT 1 FROM s1_source_event WHERE observation_id=:id AND current_state='yes') AS current,
            EXISTS(SELECT 1 FROM s1_wa_revocation WHERE observation_id=:id) AS deleted'''), {'id': observation})).mappings().one()
        current = 'uncertain' if state['uncertain'] else 'deleted' if state['deleted'] else 'current' if state['current'] else 'uncertain'
        more, visible = len(ids) > limit, ids[:limit]
        result = {'observation_id': str(observation), 'event_ids': [str(item) for item in visible], 'current_state': current,
                  'next_cursor': _encode(instance, command, scope, limit, visible[-1]) if more else None}
    return {'command': command, 'payload': {'schema_version': 2, 'instance_ref': payload['instance_ref'], 'result': result}}
