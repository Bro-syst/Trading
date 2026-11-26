"""Transactional, immutable Telegram source registrations on PostgreSQL."""
from datetime import datetime
import hashlib
import json
import re
from uuid import UUID, uuid4

from sqlalchemy import text

import agent_api
import platform_pg_chats
import trading as t

QUERY_COMMANDS = frozenset({'source-mapping-list', 'source-event-find'})
WRITE_COMMANDS = frozenset({'source-mapping-set', 'source-event-register', 'source-order-decide'})


class FileNotReady(ValueError):
    pass


class AmbiguousLink(ValueError):
    pass


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def _uuid(value):
    t.require(isinstance(value, str), 'invalid UUID')
    try:
        parsed = UUID(value)
        t.require(parsed.variant == 'specified in RFC 4122' and parsed.version in range(1, 9), 'invalid UUID')
        t.require(str(parsed) == value.lower(), 'invalid UUID')
    except (ValueError, AttributeError):
        raise ValueError('invalid UUID') from None
    return parsed


def _string(value):
    t.require(isinstance(value, str) and bool(value) and '\0' not in value, 'invalid string')
    return value


def _stamp(value):
    t.require(isinstance(value, str), 'invalid timestamp')
    try:
        result = datetime.fromisoformat(value.replace('Z', '+00:00'))
        t.require(result.tzinfo is not None and result.utcoffset() is not None, 'offset required')
        return result
    except ValueError:
        raise ValueError('invalid timestamp') from None


def _object(value, keys):
    t.require(isinstance(value, dict) and set(value) == set(keys), 'invalid object')


def _relation(rel):
    _object(rel, ('replies', 'album_id', 'forward', 'channel_post'))
    t.require(type(rel['channel_post']) is bool and isinstance(rel['replies'], list) and len(rel['replies']) <= 2, 'invalid relations')
    if rel['album_id'] is not None: _string(rel['album_id'])
    for reply in rel['replies']:
        _object(reply, ('kind', 'telegram_chat_id', 'message_id'))
        t.require(reply['kind'] in ('reply', 'external_reply'), 'invalid reply')
        for key in ('telegram_chat_id', 'message_id'):
            if reply[key] is not None: _string(reply[key])
    forward = rel['forward']
    if forward is not None:
        _object(forward, ('origin_type', 'telegram_chat_id', 'message_id', 'automatic'))
        t.require(forward['origin_type'] in ('user', 'hidden_user', 'chat', 'channel', 'unknown') and type(forward['automatic']) is bool, 'invalid forward')
        for key in ('telegram_chat_id', 'message_id'):
            if forward[key] is not None: _string(forward[key])


def _typed_relations(message, channel_post):
    def identifier(value):
        return str(value) if type(value) is int else None
    replies = []
    reply = message.get('reply_to_message')
    if isinstance(reply, dict):
        chat = reply.get('chat')
        reply_chat = identifier(chat.get('id')) if isinstance(chat, dict) else identifier(message['chat'].get('id'))
        replies.append({'kind': 'reply', 'telegram_chat_id': reply_chat, 'message_id': identifier(reply.get('message_id'))})
    external = message.get('external_reply')
    if isinstance(external, dict):
        chat = external.get('chat')
        replies.append({'kind': 'external_reply', 'telegram_chat_id': identifier(chat.get('id')) if isinstance(chat, dict) else None,
                        'message_id': identifier(external.get('message_id'))})
    origin = message.get('forward_origin')
    forward = None
    if isinstance(origin, dict):
        chat = origin.get('chat')
        origin_type = origin.get('type') if origin.get('type') in ('user', 'hidden_user', 'chat', 'channel') else 'unknown'
        forward = {'origin_type': origin_type, 'telegram_chat_id': identifier(chat.get('id')) if isinstance(chat, dict) else None,
                   'message_id': identifier(origin.get('message_id')), 'automatic': message.get('is_automatic_forward') is True}
    return {'replies': replies, 'album_id': message.get('media_group_id'), 'forward': forward, 'channel_post': channel_post}


def validate_event(payload):
    _object(payload, ('schema_version', 'observation', 'mapping', 'event'))
    t.require(type(payload['schema_version']) is int and payload['schema_version'] == 1, 'invalid version')
    obs, mapping, event = payload['observation'], payload['mapping'], payload['event']
    _object(obs, ('archive_namespace', 'telegram_chat_id', 'message_id'))
    _uuid(obs['archive_namespace']); _string(obs['telegram_chat_id']); _string(obs['message_id'])
    _object(mapping, ('chat_id', 'revision'))
    t.require(type(mapping['chat_id']) is int and 0 < mapping['chat_id'] < 2**63, 'invalid chat')
    _string(mapping['revision'])
    _object(event, ('update_id', 'raw_event', 'raw_sha256', 'relations', 'kind', 'sent_at', 'edited_at', 'received_at', 'author', 'text', 'attachments'))
    _string(event['update_id']); t.require(isinstance(event['raw_event'], dict), 'invalid raw')
    t.require(isinstance(event['raw_sha256'], str) and re.fullmatch('[0-9a-f]{64}', event['raw_sha256']), 'invalid raw hash')
    raw = canonical(event['raw_event']).encode('utf-8')
    t.require(hashlib.sha256(raw).hexdigest() == event['raw_sha256'], 'raw hash mismatch')
    _relation(event['relations'])
    t.require(event['kind'] in ('message', 'edit'), 'invalid kind')
    raw_update = event['raw_event']
    t.require(type(raw_update.get('update_id')) is int and str(raw_update['update_id']) == event['update_id'], 'update mismatch')
    key = ('edited_' if event['kind'] == 'edit' else '') + ('channel_post' if event['relations']['channel_post'] else 'message')
    message = raw_update.get(key)
    t.require(isinstance(message, dict) and type(message.get('message_id')) is int
              and str(message['message_id']) == obs['message_id'] and isinstance(message.get('chat'), dict)
              and type(message['chat'].get('id')) is int and str(message['chat']['id']) == obs['telegram_chat_id'], 'observation mismatch')
    t.require(event['relations'] == _typed_relations(message, event['relations']['channel_post']), 'relations mismatch')
    observed_text = message.get('text') if 'text' in message else message.get('caption')
    t.require(observed_text == event['text'], 'message text mismatch')
    sent = _stamp(event['sent_at']); _stamp(event['received_at'])
    edited = _stamp(event['edited_at']) if event['edited_at'] is not None else None
    t.require(type(message.get('date')) is int and sent.timestamp() == message['date'], 'sent timestamp mismatch')
    if event['kind'] == 'edit':
        if edited is not None:
            t.require(type(message.get('edit_date')) is int and edited.timestamp() == message['edit_date'], 'edit timestamp mismatch')
    else:
        t.require(edited is None, 'unexpected edit timestamp')
    for key in ('author', 'text'):
        t.require(event[key] is None or isinstance(event[key], str) and '\0' not in event[key], 'invalid text')
    attachments = event['attachments']
    t.require(isinstance(attachments, list) and len(attachments) <= 20, 'invalid attachments')
    versions = set()
    for item in attachments:
        _object(item, ('attachment_id', 'attachment_version_id', 'name', 'mime', 'size', 'sha256'))
        _uuid(item['attachment_id']); version = _uuid(item['attachment_version_id'])
        t.require(version not in versions, 'duplicate attachment version'); versions.add(version)
        t.require(isinstance(item['name'], str) and '\0' not in item['name'], 'invalid filename')
        t.require(item['mime'] is None or isinstance(item['mime'], str) and '\0' not in item['mime'], 'invalid mime')
        t.require(item['size'] is None or type(item['size']) is int and 0 <= item['size'] < 2**63, 'invalid size')
        t.require(item['sha256'] is None or isinstance(item['sha256'], str) and re.fullmatch('[0-9a-f]{64}', item['sha256']), 'invalid hash')
    return sent, edited


async def _lock(session, key):
    await session.execute(text('SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))'), {'key': key})


def _mapping_key(namespace, chat):
    return 's1:mapping:' + canonical([namespace.lower(), chat])


async def mapping_set(session, data):
    _object(data, ('schema_version', 'archive_namespace', 'telegram_chat_id', 'chat_id', 'expected_revision', 'reason'))
    t.require(type(data['schema_version']) is int and data['schema_version'] == 1, 'invalid version')
    namespace = _uuid(data['archive_namespace']); chat = _string(data['telegram_chat_id']); reason = _string(data['reason'])
    t.require(reason.strip() and type(data['chat_id']) is int and 0 < data['chat_id'] < 2**63, 'invalid mapping')
    t.require(data['expected_revision'] is None or isinstance(data['expected_revision'], str) and data['expected_revision'], 'invalid revision')
    await _lock(session, _mapping_key(str(namespace), chat))
    found = (await session.execute(text('SELECT chat_id,revision FROM s1_source_mapping WHERE archive_namespace=:ns AND telegram_chat_id=:chat FOR UPDATE'), {'ns': namespace, 'chat': chat})).mappings().one_or_none()
    if (found is None and data['expected_revision'] is not None or found is not None and data['expected_revision'] != str(found['revision'])):
        raise agent_api.Conflict('stale entity')
    exists = await session.scalar(text('SELECT id FROM chats WHERE id=:id FOR UPDATE'), {'id': data['chat_id']})
    t.require(exists is not None and await platform_pg_chats._platform(session, data['chat_id']) == 'telegram', 'telegram chat required')
    revision = found['revision'] + 1 if found else 1
    await session.execute(text('''INSERT INTO s1_source_mapping(archive_namespace,telegram_chat_id,chat_id,revision)
        VALUES (:ns,:chat,:id,:revision) ON CONFLICT (archive_namespace,telegram_chat_id)
        DO UPDATE SET chat_id=excluded.chat_id,revision=excluded.revision'''),
        {'ns': namespace, 'chat': chat, 'id': data['chat_id'], 'revision': revision})
    await session.execute(text('INSERT INTO s1_source_mapping_history(archive_namespace,telegram_chat_id,chat_id,revision,reason) VALUES (:ns,:chat,:id,:revision,:reason)'),
        {'ns': namespace, 'chat': chat, 'id': data['chat_id'], 'revision': revision, 'reason': reason})
    return {'schema_version': 1, 'chat_id': data['chat_id'], 'revision': str(revision)}


async def mapping_list(session, data):
    _object(data, ('schema_version', 'archive_namespace', 'telegram_chat_id'))
    t.require(type(data['schema_version']) is int and data['schema_version'] == 1, 'invalid version')
    ns, chat = _uuid(data['archive_namespace']), _string(data['telegram_chat_id'])
    rows = (await session.execute(text('SELECT chat_id,revision FROM s1_source_mapping_history WHERE archive_namespace=:ns AND telegram_chat_id=:chat ORDER BY revision'), {'ns': ns, 'chat': chat})).mappings().all()
    return {'schema_version': 1, 'items': [{'chat_id': r['chat_id'], 'revision': str(r['revision']), 'active': i == len(rows)-1} for i, r in enumerate(rows)]}


async def event_find(session, data):
    _object(data, ('schema_version', 'archive_namespace', 'update_id'))
    t.require(type(data['schema_version']) is int and data['schema_version'] == 1, 'invalid version')
    row = (await session.execute(text('SELECT event_id,source_version_id,observation_id,original_request,original_result,registration_fingerprint FROM s1_source_event WHERE archive_namespace=:ns AND update_id=:update'),
        {'ns': _uuid(data['archive_namespace']), 'update': _string(data['update_id'])})).mappings().one_or_none()
    if row is None: return {'schema_version': 1, 'found': False}
    request = json.loads(row['original_request'])
    t.require(hashlib.sha256(canonical(request).encode('utf-8')).hexdigest() == row['registration_fingerprint'], 'corrupt registration')
    t.require(request.get('command') == 'source-event-register', 'corrupt registration')
    validate_event(request['payload'])
    t.require(_uuid(request['payload']['observation']['archive_namespace']) == _uuid(data['archive_namespace'])
              and request['payload']['event']['update_id'] == data['update_id'], 'corrupt registration')
    result = json.loads(row['original_result'])
    t.require(_uuid(result['observation_id']) == row['observation_id'] and _uuid(result['event_id']) == row['event_id']
              and _uuid(result['source_version_id']) == row['source_version_id'], 'corrupt registration')
    return {'schema_version': 1, 'found': True, 'original_request': request,
            'registration_fingerprint': row['registration_fingerprint'], 'fingerprint_profile': 'operation-json-v1',
            'raw_profile': 'telegram-event-json-v1', 'original_result': result}


def validate_order_decision(data):
    _object(data, ('schema_version', 'observation_id', 'expected_revision', 'chosen_version_id', 'reason'))
    t.require(type(data['schema_version']) is int and data['schema_version'] == 1, 'invalid version')
    observation, chosen = _uuid(data['observation_id']), _uuid(data['chosen_version_id'])
    revision, reason = _string(data['expected_revision']), _string(data['reason'])
    t.require(bool(reason.strip()) and len(reason) <= 500, 'invalid reason')
    return observation, chosen, revision, reason.strip()


async def _bump_observation_state(session, *, observation=None, source=None):
    """Advance v20 state only on actual observation changes."""
    t.require((observation is None) != (source is None), 'exactly one source identity required')
    version = await session.scalar(text('SELECT version FROM platform_schema_version'))
    if version >= 20:
        if source is not None:
            observation = await session.scalar(text('SELECT observation_id FROM s1_source_event WHERE source_version_id=:source'),
                                               {'source': source})
            t.require(observation is not None, 'source missing')
        await session.execute(text('UPDATE s1_source_observation SET state_revision=state_revision+1 WHERE id=:id'),
                              {'id': observation})


async def require_telegram_sources(session, identifiers):
    """Reject WhatsApp source IDs in legacy position commands on v20."""
    if not identifiers:
        return
    version = await session.scalar(text('SELECT version FROM platform_schema_version'))
    if version >= 20:
        found = (await session.execute(text('''SELECT source_version_id FROM s1_source_event
            WHERE source_version_id=ANY(:ids) AND platform='telegram' '''), {'ids': identifiers})).scalars().all()
        t.require(set(found) == set(identifiers), 'source missing')


async def order_decide(session, data):
    observation, chosen, expected, reason = validate_order_decision(data)
    version = await session.scalar(text('SELECT version FROM platform_schema_version'))
    platform_filter = " AND platform='telegram'" if version >= 20 else ''
    identity = (await session.execute(text('SELECT archive_namespace,telegram_chat_id,telegram_message_id FROM s1_source_observation WHERE id=:id' + platform_filter),
                                      {'id': observation})).mappings().one_or_none()
    t.require(identity is not None, 'observation not found')
    await _lock(session, _mapping_key(str(identity['archive_namespace']), identity['telegram_chat_id']))
    await _lock(session, 's1:observation:' + canonical([str(identity['archive_namespace']), identity['telegram_chat_id'], identity['telegram_message_id']]))
    await session.execute(text('SELECT id FROM s1_source_observation WHERE id=:id FOR UPDATE'), {'id': observation})
    rows = (await session.execute(text('SELECT source_version_id,revision,current_state FROM s1_source_event WHERE observation_id=:id ORDER BY revision FOR UPDATE'),
                                  {'id': observation})).mappings().all()
    if not rows or str(max(r['revision'] for r in rows)) != expected or not all(r['current_state'] == 'uncertain' for r in rows):
        raise agent_api.Conflict('stale entity')
    t.require(any(r['source_version_id'] == chosen for r in rows), 'source version not in observation')
    await session.execute(text("UPDATE s1_source_event SET current_state=CASE WHEN source_version_id=:chosen THEN 'yes' ELSE 'no' END WHERE observation_id=:id"),
                          {'chosen': chosen, 'id': observation})
    await session.execute(text('INSERT INTO s1_source_order_history(observation_id,source_version_id,event_revision,reason) VALUES (:id,:chosen,:revision,:reason)'),
                          {'id': observation, 'chosen': chosen, 'revision': int(expected), 'reason': reason})
    await _bump_observation_state(session, observation=observation)
    return {'schema_version': 1, 'observation_id': str(observation), 'chosen_version_id': str(chosen), 'revision': expected}


async def event_register(session, root, data, saved):
    sent, edited = validate_event(data)
    obs, mapping, event = data['observation'], data['mapping'], data['event']
    namespace = _uuid(obs['archive_namespace'])
    request = {'command': 'source-event-register', 'payload': data}
    original = canonical(request)
    digest = hashlib.sha256(original.encode('utf-8')).hexdigest()
    await _lock(session, _mapping_key(str(namespace), obs['telegram_chat_id']))
    await _lock(session, 's1:event:' + canonical([str(namespace), event['update_id']]))
    prior = (await session.execute(text('SELECT registration_fingerprint,original_result FROM s1_source_event WHERE archive_namespace=:ns AND update_id=:update'),
        {'ns': namespace, 'update': event['update_id']})).mappings().one_or_none()
    if prior is not None:
        if prior['registration_fingerprint'] != digest: raise agent_api.Conflict('idempotency key reused')
        return json.loads(prior['original_result'])
    current_mapping = (await session.execute(text('SELECT chat_id,revision FROM s1_source_mapping WHERE archive_namespace=:ns AND telegram_chat_id=:chat FOR UPDATE'),
        {'ns': namespace, 'chat': obs['telegram_chat_id']})).mappings().one_or_none()
    if (current_mapping is None or current_mapping['chat_id'] != mapping['chat_id']
            or str(current_mapping['revision']) != mapping['revision']):
        raise agent_api.Conflict('stale entity')
    t.require(await platform_pg_chats._platform(session, mapping['chat_id']) == 'telegram', 'telegram chat required')
    await _lock(session, 's1:observation:' + canonical([str(namespace), obs['telegram_chat_id'], obs['message_id']]))
    observation = (await session.execute(text('''SELECT id FROM s1_source_observation WHERE archive_namespace=:ns
        AND telegram_chat_id=:chat AND telegram_message_id=:msg FOR UPDATE'''),
        {'ns': namespace, 'chat': obs['telegram_chat_id'], 'msg': obs['message_id']})).scalar_one_or_none()
    if observation is None:
        observation = uuid4()
        await session.execute(text('INSERT INTO s1_source_observation(id,archive_namespace,telegram_chat_id,telegram_message_id) VALUES (:id,:ns,:chat,:msg)'),
            {'id': observation, 'ns': namespace, 'chat': obs['telegram_chat_id'], 'msg': obs['message_id']})
    old = (await session.execute(text('SELECT revision,sort_time FROM s1_source_event WHERE observation_id=:id ORDER BY revision FOR UPDATE'), {'id': observation})).mappings().all()
    revision = max((r['revision'] for r in old), default=0) + 1
    for version in sorted(item['attachment_version_id'].lower() for item in event['attachments']):
        await _lock(session, 's1:attachment:' + version)
        if await session.scalar(text('SELECT 1 FROM s1_source_attachment WHERE attachment_version_id=:id'), {'id': _uuid(version)}):
            raise agent_api.Conflict('idempotency key reused')
    sort_time = sent if event['kind'] == 'message' else edited
    # Without a reliable edit time or with equal timestamps, do not invent an order.
    times = [r['sort_time'] for r in old] + [sort_time]
    uncertain = any(x is None for x in times) or len(set(times)) != len(times)
    if uncertain:
        state = 'uncertain'
        await session.execute(text("UPDATE s1_source_event SET current_state='uncertain' WHERE observation_id=:id"), {'id': observation})
    else:
        newest = max(times)
        state = 'yes' if sort_time == newest else 'no'
        await session.execute(text("UPDATE s1_source_event SET current_state=CASE WHEN sort_time=:newest THEN 'yes' ELSE 'no' END WHERE observation_id=:id"), {'id': observation, 'newest': newest})
    original_text = event['text'] if event['text'] is not None else ''
    encoded = original_text.encode('utf-8')
    path = t.save_file(root, f"дни/{sent.date().isoformat()}/входящие/chat-{mapping['chat_id']}", '.txt', encoded)
    saved.append(path)
    # Every registered version is a real legacy message; the nullable original is retained in the immutable event.
    source_id = 's1:' + str(observation)
    message_id = await session.scalar(text('''INSERT INTO messages(chat_id,date,time,author,source_id,version,text,path,sha256,registered_at)
        VALUES (:chat,:date,:time,:author,:source,:version,:content,:path,:digest,:now) RETURNING id'''),
        {'chat': mapping['chat_id'], 'date': sent.date().isoformat(), 'time': sent.timetz().isoformat(), 'author': event['author'],
         'source': source_id, 'version': revision, 'content': original_text, 'path': path,
         'digest': hashlib.sha256(encoded).hexdigest(), 'now': t.now()})
    event_id, source_version = uuid4(), uuid4()
    result = {'schema_version': 1, 'observation_id': str(observation), 'event_id': str(event_id),
              'source_version_id': str(source_version), 'current': state, 'revision': str(revision)}
    await session.execute(text('''INSERT INTO s1_source_event(event_id,source_version_id,observation_id,message_id,archive_namespace,
        update_id,revision,current_state,sort_time,original_request,original_result,registration_fingerprint)
        VALUES (:event,:source,:observation,:message,:ns,:update,:revision,:state,:sort,:request,:result,:fingerprint)'''),
        {'event': event_id, 'source': source_version, 'observation': observation, 'message': message_id, 'ns': namespace,
         'update': event['update_id'], 'revision': revision, 'state': state, 'sort': sort_time,
         'request': original, 'result': canonical(result), 'fingerprint': digest})
    for item in event['attachments']:
        await session.execute(text('''INSERT INTO s1_source_attachment(attachment_version_id,attachment_id,source_version_id,
            name,mime,declared_size,declared_sha256) VALUES (:version,:id,:source,:name,:mime,:size,:sha)'''),
            {'version': _uuid(item['attachment_version_id']), 'id': _uuid(item['attachment_id']), 'source': source_version,
             'name': item['name'], 'mime': item['mime'], 'size': item['size'], 'sha': item['sha256']})
    await _bump_observation_state(session, observation=observation)
    return result


def _file_payload(data, keys):
    _object(data, keys)
    t.require(type(data['schema_version']) is int and data['schema_version'] == 1, 'invalid version')


async def _attachment(session, source, attachment, *, lock=False):
    version = await session.scalar(text('SELECT version FROM platform_schema_version'))
    query = '''SELECT a.*,b.blob_id,b.path,b.sha256,b.size FROM s1_source_attachment a
        LEFT JOIN s1_source_blob b ON b.attachment_version_id=a.attachment_version_id
        WHERE a.source_version_id=:source AND a.attachment_version_id=:attachment'''
    if version >= 20:
        query += " AND EXISTS (SELECT 1 FROM s1_source_event e WHERE e.source_version_id=a.source_version_id AND e.platform='telegram')"
    if lock: query += ' FOR UPDATE OF a'
    return (await session.execute(text(query), {'source': source, 'attachment': attachment})).mappings().one_or_none()


def _bytes(root, row):
    path = t.safe(root, row['path'])
    t.require(path.is_file() and path.stat().st_size == row['size'] and row['size'] <= 20 * 1024 * 1024, 'file unavailable')
    with path.open('rb') as stream: data = stream.read(row['size'] + 1)
    t.require(len(data) == row['size'] and hashlib.sha256(data).hexdigest() == row['sha256'], 'file unavailable')
    return data


async def file_stage(session, root, data, saved):
    import base64
    import binascii
    _file_payload(data, ('schema_version','attachment_version_id','source_version_id','name','size','sha256','data'))
    source, attachment = _uuid(data['source_version_id']), _uuid(data['attachment_version_id'])
    t.require(isinstance(data['name'], str) and type(data['size']) is int and 1 <= data['size'] <= 20*1024*1024, 'invalid file')
    t.require(isinstance(data['sha256'], str) and re.fullmatch('[0-9a-f]{64}', data['sha256']), 'invalid hash')
    t.require(isinstance(data['data'], str) and 4 <= len(data['data']) <= 27962028, 'invalid file data')
    try:
        raw = base64.b64decode(data['data'], validate=True)
        t.require(base64.b64encode(raw).decode('ascii') == data['data'], 'noncanonical base64')
    except (binascii.Error, ValueError): raise ValueError('invalid file data') from None
    t.require(len(raw) == data['size'] and hashlib.sha256(raw).hexdigest() == data['sha256'], 'file mismatch')
    row = await _attachment(session, source, attachment, lock=True)
    t.require(row is not None and row['name'] == data['name'], 'attachment not found')
    t.require(row['declared_sha256'] is None or row['declared_sha256'] == data['sha256'], 'manifest hash mismatch')
    if row['blob_id'] is not None:
        if row['sha256'] != data['sha256'] or row['size'] != data['size']:
            raise agent_api.Conflict('idempotency key reused')
        _bytes(root, row)
        blob = row['blob_id']
    else:
        path = t.save_file(root, 'source-v1/blobs', '.bin', raw)
        saved.append(path)
        blob = uuid4()
        await session.execute(text('INSERT INTO s1_source_blob(blob_id,attachment_version_id,path,sha256,size,declared_size_mismatch) VALUES (:blob,:attachment,:path,:sha,:size,:mismatch)'),
            {'blob': blob, 'attachment': attachment, 'path': path, 'sha': data['sha256'], 'size': data['size'],
             'mismatch': row['declared_size'] is not None and row['declared_size'] != data['size']})
        await session.execute(text("UPDATE s1_source_attachment SET state='verified',revision=revision+1 WHERE attachment_version_id=:id"), {'id': attachment})
        await _bump_observation_state(session, source=source)
    return {'schema_version': 1, 'blob_id': str(blob), 'state': 'verified', 'sha256': data['sha256'], 'size': data['size']}


async def file_publish(session, root, data):
    _file_payload(data, ('schema_version','blob_id','attachment_version_id','source_version_id','expected_sha256'))
    source, attachment, blob = (_uuid(data[k]) for k in ('source_version_id','attachment_version_id','blob_id'))
    t.require(isinstance(data['expected_sha256'], str) and re.fullmatch('[0-9a-f]{64}', data['expected_sha256']), 'invalid hash')
    row = await _attachment(session, source, attachment, lock=True)
    if row is None or row['blob_id'] != blob or row['sha256'] != data['expected_sha256']:
        raise FileNotReady('file not ready')
    try: _bytes(root, row)
    except (ValueError, OSError): raise FileNotReady('file not ready') from None
    revision = row['revision']
    if row['state'] != 'published':
        revision += 1
        await session.execute(text("UPDATE s1_source_attachment SET state='published',revision=:revision WHERE attachment_version_id=:id"), {'id': attachment, 'revision': revision})
        await _bump_observation_state(session, source=source)
    return {'schema_version': 1, 'attachment_version_id': str(attachment), 'blob_id': str(blob), 'state': 'published', 'revision': str(revision)}


async def file_find(session, root, data):
    _file_payload(data, ('schema_version','source_version_id','attachment_version_id'))
    source, attachment = _uuid(data['source_version_id']), _uuid(data['attachment_version_id'])
    row = await _attachment(session, source, attachment)
    if row is None: return {'schema_version': 1, 'found': False}
    state = row['state']
    if row['blob_id'] is not None:
        try: _bytes(root, row)
        except (ValueError, OSError): state = 'missing' if not t.safe(root, row['path']).is_file() else 'corrupt'
    return {'schema_version': 1, 'found': True, 'source_version_id': str(source), 'attachment_version_id': str(attachment),
            'state': state, 'blob_id': str(row['blob_id']) if row['blob_id'] else None,
            'sha256': row['sha256'], 'revision': str(row['revision'])}


async def file_read(session, root, data):
    import base64
    _file_payload(data, ('schema_version','attachment_version_id'))
    attachment = _uuid(data['attachment_version_id'])
    source = await session.scalar(text('SELECT source_version_id FROM s1_source_attachment WHERE attachment_version_id=:id'), {'id': attachment})
    t.require(source is not None, 'attachment not found')
    row = await _attachment(session, source, attachment)
    t.require(row is not None, 'attachment not found')
    if row['state'] != 'published' or row['blob_id'] is None: raise FileNotReady('file not ready')
    try: raw = _bytes(root, row)
    except (ValueError, OSError): raise FileNotReady('file not ready') from None
    return {'schema_version': 1, 'name': row['name'], 'size': len(raw), 'sha256': row['sha256'], 'data': base64.b64encode(raw).decode('ascii')}


async def source_find(session, root, data):
    import os
    import platform_pg_company_queries as cursors
    import web_http
    _file_payload(data, ('schema_version', 'archive_namespace', 'telegram_chat_id', 'message_id', 'cursor', 'limit'))
    namespace = _uuid(data['archive_namespace']); chat = _string(data['telegram_chat_id']); message = _string(data['message_id'])
    t.require(type(data['limit']) is int and 1 <= data['limit'] <= 100, 'invalid limit')
    t.require(data['cursor'] is None or isinstance(data['cursor'], str) and 1 <= len(data['cursor']) <= 1024, 'invalid cursor')
    instance = await session.scalar(text('SELECT instance_ref FROM platform_instance'))
    scope = canonical([str(instance), str(namespace), chat, message, data['limit']]).encode('utf-8')
    key = os.environ.get('AGENT_API_KEY', '').encode('ascii')
    after = cursors._decode_cursor(data['cursor'], scope, key)
    observation = await session.scalar(text('''SELECT id FROM s1_source_observation WHERE archive_namespace=:ns
        AND telegram_chat_id=:chat AND telegram_message_id=:message'''), {'ns': namespace, 'chat': chat, 'message': message})
    if observation is None: return {'schema_version': 1, 'found': False}
    rows = (await session.execute(text('''SELECT source_version_id,revision,current_state,original_request FROM s1_source_event
        WHERE observation_id=:observation AND revision>:after ORDER BY revision LIMIT :count'''),
        {'observation': observation, 'after': after, 'count': data['limit'] + 1})).mappings().all()
    items, next_cursor, used = [], None, 512
    for row in rows:
        if len(items) == data['limit']:
            next_cursor = cursors._encode_cursor(int(items[-1]['revision']), scope, key); break
        attachments = (await session.execute(text('''SELECT a.*,b.blob_id,b.path,b.sha256,b.size FROM s1_source_attachment a
            LEFT JOIN s1_source_blob b ON b.attachment_version_id=a.attachment_version_id
            WHERE a.source_version_id=:source ORDER BY a.attachment_version_id'''), {'source': row['source_version_id']})).mappings().all()
        files = []
        for a in attachments:
            state = a['state']
            if a['blob_id'] is not None:
                try: _bytes(root, a)
                except (OSError, ValueError): state = 'missing' if not t.safe(root, a['path']).is_file() else 'corrupt'
            files.append({'attachment_id': str(a['attachment_id']), 'attachment_version_id': str(a['attachment_version_id']),
                'source_version_id': str(a['source_version_id']), 'blob_id': str(a['blob_id']) if a['blob_id'] else None,
                'version': str(a['revision']), 'name': a['name'], 'size': a['size'] if a['blob_id'] else a['declared_size'],
                'sha256': a['sha256'] if a['blob_id'] else a['declared_sha256'], 'state': state})
        event = json.loads(row['original_request'])['payload']['event']
        item = {'source_version_id': str(row['source_version_id']), 'revision': str(row['revision']), 'current': row['current_state'],
                'update_id': event['update_id'], 'raw_sha256': event['raw_sha256'], 'text': event['text'], 'attachments': files}
        size = len(web_http.encode_json_response(item)) + 2
        if used + size > 1000000:
            if not items: raise ResultTooLarge('source version exceeds response limit')
            next_cursor = cursors._encode_cursor(int(items[-1]['revision']), scope, key); break
        items.append(item); used += size
    return {'schema_version': 1, 'found': True, 'observation_id': str(observation),
            'observation': {'archive_namespace': str(namespace), 'telegram_chat_id': chat, 'message_id': message},
            'versions': items, 'next_cursor': next_cursor}


class ResultTooLarge(ValueError):
    pass
