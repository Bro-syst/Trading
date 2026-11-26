"""WhatsApp mapping operations for a future versioned API.

Call only inside the shared write gateway and an atomic v2 idempotency
transaction. This module is not registered with the current API or migration.
"""
from sqlalchemy import text

import agent_api
import platform_pg_chats
import platform_pg_sources_v1 as legacy
import trading as t


class InstanceMismatch(ValueError):
    pass


class ChatPlatformConflict(ValueError):
    pass


async def _source(session, payload, *, write):
    keys = {'schema_version', 'instance_ref', 'source'}
    if write:
        keys |= {'idempotency_key', 'chat_id', 'expected_revision', 'reason'}
    t.require(isinstance(payload, dict) and set(payload) == keys, 'invalid mapping request')
    t.require(type(payload['schema_version']) is int and payload['schema_version'] == 2, 'invalid version')
    instance = legacy._uuid(payload['instance_ref'])
    actual = await session.scalar(text('SELECT instance_ref FROM platform_instance WHERE singleton'))
    if actual != instance:
        raise InstanceMismatch('instance mismatch')
    source = payload['source']
    legacy._object(source, ('platform', 'archive_namespace', 'session_id', 'source_chat_id'))
    t.require(source['platform'] == 'whatsapp', 'invalid platform')
    namespace = legacy._uuid(source['archive_namespace'])
    for name in ('session_id', 'source_chat_id'):
        value = legacy._string(source[name])
        t.require(len(value) <= 512, 'invalid source identifier')
    return source, {'ns': namespace, 'session': source['session_id'], 'source_chat': source['source_chat_id']}


def _response(command, payload, source, chat_id, revision):
    return {'command': command, 'payload': {'schema_version': 2, 'instance_ref': payload['instance_ref'],
            'result': {'source': source, 'mapping': {'chat_id': chat_id, 'revision': str(revision)}}}}


async def mapping_set(session, payload, *, actor_ref):
    source, args = await _source(session, payload, write=True)
    key = legacy._uuid(payload['idempotency_key'])
    t.require(key.version == 4 and str(key) == payload['idempotency_key'], 'invalid idempotency key')
    chat_id, expected, reason = payload['chat_id'], payload['expected_revision'], payload['reason']
    t.require(type(chat_id) is int and 0 < chat_id < 2**63, 'invalid chat')
    t.require(expected is None or isinstance(expected, str) and 0 < len(expected) <= 512 and '\0' not in expected, 'invalid revision')
    t.require(isinstance(reason, str) and reason.strip() and len(reason) <= 512 and '\0' not in reason, 'invalid reason')
    t.require(isinstance(actor_ref, str) and actor_ref.strip() and '\0' not in actor_ref, 'invalid actor')
    found = (await session.execute(text('''SELECT chat_id,revision FROM s1_wa_mapping
        WHERE archive_namespace=:ns AND session_id=:session AND source_chat_id=:source_chat FOR UPDATE'''), args)).mappings().one_or_none()
    if (found is None and expected is not None or found is not None and expected != str(found['revision'])):
        raise agent_api.Conflict('mapping conflict')
    chat = await session.scalar(text('SELECT id FROM chats WHERE id=:id FOR UPDATE'), {'id': chat_id})
    if chat is None or await platform_pg_chats._platform(session, chat_id) != 'whatsapp':
        raise ChatPlatformConflict('whatsapp chat required')
    revision = found['revision'] + 1 if found else 1
    args.update({'chat_id': chat_id, 'revision': revision, 'reason': reason, 'actor': actor_ref})
    await session.execute(text('''INSERT INTO s1_wa_mapping(archive_namespace,session_id,source_chat_id,chat_id,revision)
        VALUES (:ns,:session,:source_chat,:chat_id,:revision)
        ON CONFLICT (archive_namespace,session_id,source_chat_id)
        DO UPDATE SET chat_id=excluded.chat_id, revision=excluded.revision'''), args)
    await session.execute(text('''INSERT INTO s1_wa_mapping_history
        (archive_namespace,session_id,source_chat_id,chat_id,revision,reason,actor_ref)
        VALUES (:ns,:session,:source_chat,:chat_id,:revision,:reason,:actor)'''), args)
    return _response('wa-source-mapping-set-v2', payload, source, chat_id, revision)


async def mapping_get(session, payload):
    source, args = await _source(session, payload, write=False)
    found = (await session.execute(text('''SELECT chat_id,revision FROM s1_wa_mapping
        WHERE archive_namespace=:ns AND session_id=:session AND source_chat_id=:source_chat'''), args)).mappings().one_or_none()
    if found is None:
        raise LookupError('mapping not found')
    return _response('wa-source-mapping-get-v2', payload, source, found['chat_id'], found['revision'])
