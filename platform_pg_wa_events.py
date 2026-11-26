"""Experimental, fail-closed WhatsApp message registration.

Only narrow synthetic WEBJS messages/edits and one directly described media file
are accepted. Revocation, relations and real WAHA formats remain unconfirmed;
this module does not advertise a capability or establish WAHA compatibility.
"""
import hashlib
import importlib.util
import json
from datetime import datetime
from pathlib import Path
from uuid import uuid4

import jsonschema
from sqlalchemy import text

import agent_api
import platform_pg_chats
import platform_pg_sources_v1 as legacy
import platform_pg_wa_mapping as mapping
import trading as t

_spec = importlib.util.spec_from_file_location('trading_waha_canonical',
    Path(__file__).resolve().parent / 'telegram-collector' / 'waha_canonical.py')
_canonical = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_canonical)
_schema = json.loads((Path(__file__).resolve().parent / 'Проект-WhatsApp-контракта' / 'source-v2.schema.json').read_text())
_validator = jsonschema.Draft202012Validator({'$ref': '#/$defs/request_wa-source-event-register-v2', '$defs': _schema['$defs']},
                                              format_checker=jsonschema.FormatChecker())
_result_validator = jsonschema.Draft202012Validator({'$ref': '#/$defs/response_wa-source-event-register-v2', '$defs': _schema['$defs']},
                                                     format_checker=jsonschema.FormatChecker())


class UnsupportedSourceFormat(ValueError):
    pass


def _raw_event_fragment(text_body):
    """Locate the original raw_event token without normalizing its numbers."""
    decoder = json.JSONDecoder(parse_int=_canonical.Num, parse_float=_canonical.Num,
                               parse_constant=_canonical.reject_constant)
    length, count, found = len(text_body), 0, None

    def space(index):
        while index < length and text_body[index] in ' \t\r\n':
            index += 1
        return index

    def value(index, path, depth):
        nonlocal count, found
        count += 1
        t.require(count <= _canonical.MAX_VALUES + 10_000 and depth <= _canonical.MAX_DEPTH + 4, 'event resource limit')
        index = space(index)
        start = index
        if index < length and text_body[index] == '{':
            index = space(index + 1)
            if index < length and text_body[index] == '}':
                index += 1
            else:
                while True:
                    key, index = decoder.raw_decode(text_body, index)
                    t.require(isinstance(key, str), 'invalid object key')
                    index = space(index)
                    t.require(index < length and text_body[index] == ':', 'invalid object')
                    index = value(index + 1, path + (key,), depth + 1)
                    index = space(index)
                    t.require(index < length, 'invalid object')
                    if text_body[index] == '}':
                        index += 1
                        break
                    t.require(text_body[index] == ',', 'invalid object')
                    index = space(index + 1)
        elif index < length and text_body[index] == '[':
            index = space(index + 1)
            if index < length and text_body[index] == ']':
                index += 1
            else:
                while True:
                    index = space(value(index, path + (None,), depth + 1))
                    t.require(index < length, 'invalid array')
                    if text_body[index] == ']':
                        index += 1
                        break
                    t.require(text_body[index] == ',', 'invalid array')
                    index = space(index + 1)
        else:
            _, index = decoder.raw_decode(text_body, index)
        if path == ('payload', 'event', 'raw_event'):
            t.require(found is None, 'duplicate raw event')
            found = text_body[start:index].encode('utf-8')
        return index

    end = value(0, (), 1)
    t.require(space(end) == length and found is not None, 'invalid event envelope')
    return found


def _event_hash(raw):
    try:
        text_body = raw.decode('utf-8', 'strict')
        if text_body.startswith('\ufeff'):
            raise ValueError('BOM')
        fragment = _raw_event_fragment(text_body)
        return hashlib.sha256(_canonical.canonical(fragment, webhook=True)).hexdigest()
    except (KeyError, TypeError, ValueError, UnicodeError, RecursionError) as exc:
        raise ValueError('invalid source event') from exc


def validate_message(request, raw):
    if not _validator.is_valid(request):
        raise ValueError('invalid source event')
    data = request['payload']; obs = data['observation']; event = data['event']; wa = event['raw_event']
    digest = _event_hash(raw)
    t.require(event['hash_profile'] == 'waha-event-v1' and event['event_key'] == digest
              and event['raw_sha256'] == digest, 'raw hash mismatch')
    msg = wa.get('payload')
    kind = event['kind']
    expected_event = {'message': 'message.any', 'edit': 'message.edited'}.get(kind)
    if (expected_event is None or wa.get('event') != expected_event or wa.get('engine') != 'WEBJS'
            or not isinstance(msg, dict)):
        raise UnsupportedSourceFormat('unsupported source format')
    reply = msg.get('replyTo')
    if reply is None:
        if event['relations']:
            raise UnsupportedSourceFormat('unverified relation')
    elif not isinstance(reply, dict) or event['relations'] != [{'type': 'unknown'}]:
        # A quoted reply without a separately verified source chat remains
        # unknown; neither its ID nor quoted body creates a source link.
        raise UnsupportedSourceFormat('unverified relation')
    attachments, media = event['attachments'], msg.get('media')
    if msg.get('hasMedia') is False:
        if media is not None or attachments:
            raise UnsupportedSourceFormat('unsupported source format')
    elif msg.get('hasMedia') is True:
        if (not isinstance(media, dict) or len(attachments) > 1
                or not isinstance(media.get('filename'), str) or not media['filename']
                or not isinstance(media.get('mimetype'), str) or not media['mimetype']
                or attachments and (media['filename'] != attachments[0]['filename']
                                    or media['mimetype'] != attachments[0]['mime_type'])):
            raise UnsupportedSourceFormat('unsupported source format')
        if attachments:
            for name in ('filename', 'mime_type'):
                t.require('\0' not in attachments[0][name], 'invalid attachment')
    else:
        raise UnsupportedSourceFormat('unsupported source format')
    t.require(wa.get('session') == obs['session_id'] and msg.get('from') == obs['source_chat_id']
              and msg.get('id') == obs['source_message_id'] and msg.get('fromMe') is False
              and msg.get('body') == event['text'] and msg.get('participant') == event['author']
              and type(msg.get('timestamp')) is int, 'invalid source event')
    sent = legacy._stamp(event['sent_at']); legacy._stamp(event['received_at'])
    t.require(sent.timestamp() == msg['timestamp'], 'invalid source timestamp')
    if kind == 'message':
        t.require(event['edited_at'] is None, 'invalid edit timestamp')
    else:
        edited_timestamp = msg.get('editedTimestamp')
        if edited_timestamp is None:
            t.require(event['edited_at'] is None, 'unverified edit timestamp')
        else:
            t.require(type(edited_timestamp) is int and event['edited_at'] is not None
                      and legacy._stamp(event['edited_at']).timestamp() == edited_timestamp, 'invalid edit timestamp')
    return sent


async def register_message(session, root, request, raw, saved):
    """Caller owns gateway, instance check, byte journal and transaction."""
    sent = validate_message(request, raw)
    data = request['payload']; obs = data['observation']; event = data['event']; supplied = data['mapping']
    ns = legacy._uuid(obs['archive_namespace'])
    params = {'ns': ns, 'session': obs['session_id'], 'chat': obs['source_chat_id'], 'key': event['event_key']}
    t.require(all(isinstance(obs[x], str) and 0 < len(obs[x]) <= 512 and '\0' not in obs[x]
                  for x in ('session_id', 'source_chat_id', 'source_message_id')), 'invalid identifier')
    old = await session.scalar(text('''SELECT 1 FROM s1_wa_event_identity
        WHERE archive_namespace=:ns AND wa_session_id=:session AND wa_event_key=:key'''), params)
    if old:
        raise agent_api.Conflict('idempotency conflict')
    matched = (await session.execute(text('''SELECT chat_id,revision FROM s1_wa_mapping
        WHERE archive_namespace=:ns AND session_id=:session AND source_chat_id=:chat FOR UPDATE'''), params)).mappings().one_or_none()
    if (matched is None or matched['chat_id'] != supplied['chat_id'] or str(matched['revision']) != supplied['revision']):
        raise agent_api.Conflict('mapping conflict')
    if await platform_pg_chats._platform(session, matched['chat_id']) != 'whatsapp':
        raise mapping.ChatPlatformConflict('whatsapp chat required')
    existing = (await session.execute(text('''SELECT id,state_revision FROM s1_source_observation WHERE platform='whatsapp'
        AND archive_namespace=:ns AND wa_session_id=:session AND wa_chat_id=:chat AND wa_message_id=:message FOR UPDATE'''),
        {**params, 'message': obs['source_message_id']})).mappings().one_or_none()
    event_id, source_id = uuid4(), uuid4()
    sort_time = sent if event['kind'] == 'message' else legacy._stamp(event['edited_at']) if event['edited_at'] else None
    if existing is None:
        # An edit without the original stays in the archive until identity can be proved.
        if event['kind'] != 'message':
            raise UnsupportedSourceFormat('original message required')
        observation, revision, state_revision, state = uuid4(), 1, 1, 'yes'
        await session.execute(text('''INSERT INTO s1_source_observation(id,archive_namespace,platform,wa_session_id,wa_chat_id,wa_message_id,state_revision)
            VALUES (:id,:ns,'whatsapp',:session,:chat,:message,1)'''),
            {**params, 'id': observation, 'message': obs['source_message_id']})
    else:
        if event['kind'] != 'edit':
            raise UnsupportedSourceFormat('original already registered')
        observation = existing['id']
        if existing['state_revision'] >= 2**63 - 1:
            raise agent_api.Conflict('precondition failed')
        if await session.scalar(text('SELECT EXISTS(SELECT 1 FROM s1_wa_revocation WHERE observation_id=:id)'), {'id': observation}):
            raise agent_api.Conflict('source uncertain')
        prior = (await session.execute(text('''SELECT revision,sort_time,original_request FROM s1_source_event
            WHERE observation_id=:id ORDER BY revision FOR UPDATE'''), {'id': observation})).mappings().all()
        if not prior or max(row['revision'] for row in prior) >= 2**63 - 1:
            raise agent_api.Conflict('precondition failed')
        original = json.loads(prior[0]['original_request'])['payload']['event']
        t.require(original['kind'] == 'message' and legacy._stamp(original['sent_at']) == sent, 'source timestamp mismatch')
        revision, state_revision = max(row['revision'] for row in prior) + 1, existing['state_revision'] + 1
        times = [row['sort_time'] for row in prior] + [sort_time]
        uncertain = any(value is None for value in times) or len(set(times)) != len(times)
        if uncertain:
            state = 'uncertain'
            await session.execute(text("UPDATE s1_source_event SET current_state='uncertain' WHERE observation_id=:id"), {'id': observation})
        else:
            newest = max(times)
            state = 'yes' if sort_time == newest else 'no'
            await session.execute(text("UPDATE s1_source_event SET current_state=CASE WHEN sort_time=:newest THEN 'yes' ELSE 'no' END WHERE observation_id=:id"), {'id': observation, 'newest': newest})
        await session.execute(text('UPDATE s1_source_observation SET state_revision=:revision WHERE id=:id'),
                              {'id': observation, 'revision': state_revision})
    content = (event['text'] or '').encode('utf-8')
    path = t.save_file(root, f"дни/{sent.date().isoformat()}/входящие/chat-{matched['chat_id']}", '.txt', content)
    saved.append(path)
    message_id = await session.scalar(text('''INSERT INTO messages(chat_id,date,time,author,source_id,version,text,path,sha256,registered_at)
        VALUES (:chat,:date,:time,:author,:source,:revision,:content,:path,:sha,:now) RETURNING id'''),
        {'chat': matched['chat_id'], 'date': sent.date().isoformat(), 'time': sent.timetz().isoformat(),
         'author': event['author'], 'source': 'wa:' + str(observation), 'content': event['text'] or '',
         'path': path, 'sha': hashlib.sha256(content).hexdigest(), 'now': t.now(), 'revision': revision})
    result = {'observation_id': str(observation), 'event_id': str(event_id), 'event_key': event['event_key'],
              'mapping': supplied, 'source_version_id': str(source_id), 'event_revision': str(revision), 'kind': event['kind'],
              'observation_state_revision': str(state_revision)}
    response = {'command': request['command'], 'payload': {'schema_version': 2, 'instance_ref': data['instance_ref'], 'result': result}}
    encoded = json.dumps(response, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode('utf-8')
    operation_hash = hashlib.sha256(raw).hexdigest()
    await session.execute(text('''INSERT INTO s1_wa_event_identity(archive_namespace,wa_session_id,wa_event_key,event_kind,
        original_request,operation_sha256,original_result) VALUES (:ns,:session,:key,'version',:raw,:hash,:result)'''),
        {**params, 'raw': raw, 'hash': operation_hash, 'result': encoded})
    await session.execute(text('''INSERT INTO s1_source_event(event_id,source_version_id,observation_id,message_id,archive_namespace,
        update_id,revision,current_state,sort_time,original_request,original_result,registration_fingerprint,
        platform,wa_session_id,wa_event_key,wa_event_kind)
        VALUES (:event,:source,:obs,:message,:ns,NULL,:revision,:state,:sent,:raw,:result,:hash,'whatsapp',:session,:key,'version')'''),
        {**params, 'event': event_id, 'source': source_id, 'obs': observation, 'message': message_id,
         'sent': sort_time, 'revision': revision, 'state': state, 'raw': raw.decode('utf-8'), 'result': encoded.decode('utf-8'), 'hash': operation_hash})
    for attachment in event['attachments']:
        await session.execute(text('''INSERT INTO s1_source_attachment(attachment_id,attachment_version_id,source_version_id,
            name,mime,declared_size,declared_sha256) VALUES (:id,:version,:source,:name,:mime,:size,:sha)'''),
            {'id': legacy._uuid(attachment['file_id']), 'version': legacy._uuid(attachment['version_id']), 'source': source_id,
             'name': attachment['filename'], 'mime': attachment['mime_type'], 'size': attachment['size'], 'sha': attachment['sha256']})
    return response, encoded


async def event_get(session, payload):
    legacy._object(payload, ('schema_version', 'instance_ref', 'event_id'))
    t.require(type(payload['schema_version']) is int and payload['schema_version'] == 2, 'invalid version')
    instance, identifier = legacy._uuid(payload['instance_ref']), legacy._uuid(payload['event_id'])
    t.require(identifier.version == 4, 'invalid event id')
    if await session.scalar(text('SELECT instance_ref FROM platform_instance WHERE singleton')) != instance:
        raise mapping.InstanceMismatch('instance mismatch')
    row = (await session.execute(text('''SELECT e.event_id,e.source_version_id,e.observation_id,e.archive_namespace,
        e.wa_session_id,e.wa_event_key,e.revision,e.original_request,e.original_result,e.registration_fingerprint,
        o.wa_chat_id,o.wa_message_id,o.state_revision FROM s1_source_event e JOIN s1_source_observation o ON o.id=e.observation_id
        WHERE e.event_id=:id AND e.platform='whatsapp' AND o.platform='whatsapp' '''), {'id': identifier})).mappings().one_or_none()
    if row is None:
        revoked = (await session.execute(text('''SELECT r.event_id,r.observation_id,r.archive_namespace,r.wa_session_id,
            r.wa_event_key,r.observation_state_revision AS recorded_revision,o.wa_chat_id,o.wa_message_id,o.state_revision,
            i.original_request,i.original_result,i.operation_sha256
            FROM s1_wa_revocation r JOIN s1_source_observation o ON o.id=r.observation_id
            JOIN s1_wa_event_identity i ON i.archive_namespace=r.archive_namespace AND i.wa_session_id=r.wa_session_id
                AND i.wa_event_key=r.wa_event_key AND i.event_kind='revocation'
            WHERE r.event_id=:id AND o.platform='whatsapp' '''), {'id': identifier})).mappings().one_or_none()
        if revoked is None:
            raise LookupError('event not found')
        raw = bytes(revoked['original_request'])
        t.require(hashlib.sha256(raw).hexdigest() == revoked['operation_sha256'], 'corrupt event')
        request = json.loads(raw)
        if not _validator.is_valid(request):
            raise ValueError('corrupt event')
        obs, event = request['payload']['observation'], request['payload']['event']
        stored = json.loads(bytes(revoked['original_result']).decode('utf-8'))
        t.require(_result_validator.is_valid(stored), 'corrupt event')
        old = stored['payload']['result']
        content = event['raw_event'].get('payload', {})
        before = content.get('before') if isinstance(content, dict) else None
        t.require(event['kind'] == 'delete' and event['hash_profile'] == 'waha-event-v1'
                  and event['raw_event'].get('event') == 'message.revoked' and event['raw_event'].get('engine') == 'WEBJS'
                  and event['raw_event'].get('session') == obs['session_id'] and not event['attachments'] and not event['relations']
                  and event['text'] is None and event['author'] is None and event['sent_at'] is None and event['edited_at'] is None
                  and _event_hash(raw) == event['event_key'] == event['raw_sha256'] == revoked['wa_event_key']
                  and legacy._uuid(obs['archive_namespace']) == revoked['archive_namespace']
                  and obs['session_id'] == revoked['wa_session_id'] and obs['source_chat_id'] == revoked['wa_chat_id']
                  and obs['source_message_id'] == revoked['wa_message_id'] and isinstance(before, dict)
                  and before.get('id') == obs['source_message_id'] and before.get('from') == obs['source_chat_id']
                  and content.get('revokedMessageId') == obs['source_message_id']
                  and stored['command'] == request['command'] and stored['payload']['instance_ref'] == request['payload']['instance_ref']
                  and legacy._uuid(old['event_id']) == revoked['event_id'] and legacy._uuid(old['observation_id']) == revoked['observation_id']
                  and old['event_key'] == event['event_key'] and old['mapping'] == request['payload']['mapping']
                  and old['kind'] == 'delete' and old['observation_state_revision'] == str(revoked['recorded_revision']), 'corrupt event')
        result = {'observation_id': str(revoked['observation_id']), 'event_id': str(revoked['event_id']),
                  'observation': obs, 'mapping': request['payload']['mapping'], 'event': event,
                  'observation_state_revision': str(revoked['state_revision'])}
        return {'command': 'wa-source-event-get-v2', 'payload': {'schema_version': 2, 'instance_ref': payload['instance_ref'], 'result': result}}
    raw = row['original_request'].encode('utf-8')
    t.require(hashlib.sha256(raw).hexdigest() == row['registration_fingerprint'], 'corrupt event')
    request = json.loads(raw)
    validate_message(request, raw)
    stored = json.loads(row['original_result'])
    t.require(_result_validator.is_valid(stored), 'corrupt event')
    old = stored['payload']['result']
    obs, event = request['payload']['observation'], request['payload']['event']
    t.require(legacy._uuid(obs['archive_namespace']) == row['archive_namespace']
              and obs['session_id'] == row['wa_session_id'] and obs['source_chat_id'] == row['wa_chat_id']
              and obs['source_message_id'] == row['wa_message_id'] and event['event_key'] == row['wa_event_key']
              and legacy._uuid(old['event_id']) == row['event_id'] and legacy._uuid(old['source_version_id']) == row['source_version_id']
              and legacy._uuid(old['observation_id']) == row['observation_id'] and old['event_revision'] == str(row['revision']), 'corrupt event')
    t.require(stored['command'] == request['command'] and stored['payload']['instance_ref'] == request['payload']['instance_ref']
              and old['event_key'] == event['event_key'] and old['mapping'] == request['payload']['mapping']
              and old['kind'] == event['kind'] and 0 < int(old['observation_state_revision']) <= row['state_revision'], 'corrupt event')
    result = {'observation_id': str(row['observation_id']), 'event_id': str(row['event_id']), 'observation': obs,
              'mapping': request['payload']['mapping'], 'event': event, 'source_version_id': str(row['source_version_id']),
              'event_revision': str(row['revision']), 'observation_state_revision': str(row['state_revision'])}
    return {'command': 'wa-source-event-get-v2', 'payload': {'schema_version': 2, 'instance_ref': payload['instance_ref'], 'result': result}}


async def observation_get(session, payload):
    legacy._object(payload, ('schema_version', 'instance_ref', 'observation'))
    t.require(type(payload['schema_version']) is int and payload['schema_version'] == 2, 'invalid version')
    instance = legacy._uuid(payload['instance_ref'])
    if await session.scalar(text('SELECT instance_ref FROM platform_instance WHERE singleton')) != instance:
        raise mapping.InstanceMismatch('instance mismatch')
    obs = payload['observation']
    legacy._object(obs, ('platform', 'archive_namespace', 'session_id', 'source_chat_id', 'source_message_id'))
    t.require(obs['platform'] == 'whatsapp', 'invalid platform')
    for name in ('session_id', 'source_chat_id', 'source_message_id'):
        t.require(isinstance(obs[name], str) and 0 < len(obs[name]) <= 512 and '\0' not in obs[name], 'invalid source')
    row = (await session.execute(text('''SELECT id FROM s1_source_observation WHERE platform='whatsapp'
        AND archive_namespace=:ns AND wa_session_id=:session AND wa_chat_id=:chat AND wa_message_id=:message'''),
        {'ns': legacy._uuid(obs['archive_namespace']), 'session': obs['session_id'],
         'chat': obs['source_chat_id'], 'message': obs['source_message_id']})).mappings().one_or_none()
    if row is None:
        raise LookupError('observation not found')
    events = (await session.execute(text('''SELECT event_id,current_state FROM s1_source_event WHERE observation_id=:id
        UNION ALL SELECT event_id,'deleted' AS current_state FROM s1_wa_revocation WHERE observation_id=:id
        ORDER BY event_id LIMIT 25001'''), {'id': row['id']})).mappings().all()
    if len(events) > 25000:
        raise legacy.ResultTooLarge('observation exceeds response limit')
    states = {event['current_state'] for event in events}
    state = 'uncertain' if 'uncertain' in states else 'deleted' if 'deleted' in states else 'current' if 'yes' in states else 'uncertain'
    result = {'observation_id': str(row['id']), 'observation': obs, 'current_state': state,
              'event_ids': [str(event['event_id']) for event in events]}
    return {'command': 'wa-source-observation-get-v2', 'payload': {'schema_version': 2, 'instance_ref': payload['instance_ref'], 'result': result}}


async def register_revoke(session, request, raw):
    """Register only a strictly double-identified synthetic revoke form."""
    if not _validator.is_valid(request):
        raise ValueError('invalid source event')
    data = request['payload']; obs, event = data['observation'], data['event']
    wa, content = event['raw_event'], event['raw_event'].get('payload')
    digest = _event_hash(raw)
    t.require(event['hash_profile'] == 'waha-event-v1' and event['event_key'] == digest
              and event['raw_sha256'] == digest, 'raw hash mismatch')
    before = content.get('before') if isinstance(content, dict) else None
    if (event['kind'] != 'delete' or wa.get('event') != 'message.revoked' or wa.get('engine') != 'WEBJS'
            or wa.get('session') != obs['session_id'] or not isinstance(before, dict)
            or before.get('id') != obs['source_message_id'] or before.get('from') != obs['source_chat_id']
            or content.get('revokedMessageId') != obs['source_message_id']
            or event['attachments'] or event['relations'] or event['text'] is not None
            or event['author'] is not None or event['sent_at'] is not None or event['edited_at'] is not None):
        raise UnsupportedSourceFormat('unverified revoke target')
    legacy._stamp(event['received_at'])
    for name in ('session_id', 'source_chat_id', 'source_message_id'):
        t.require(isinstance(obs[name], str) and 0 < len(obs[name]) <= 512 and '\0' not in obs[name], 'invalid identifier')
    params = {'ns': legacy._uuid(obs['archive_namespace']), 'session': obs['session_id'],
              'chat': obs['source_chat_id'], 'key': event['event_key'], 'message': obs['source_message_id']}
    if await session.scalar(text('''SELECT 1 FROM s1_wa_event_identity
        WHERE archive_namespace=:ns AND wa_session_id=:session AND wa_event_key=:key'''), params):
        raise agent_api.Conflict('idempotency conflict')
    current = (await session.execute(text('''SELECT chat_id,revision FROM s1_wa_mapping
        WHERE archive_namespace=:ns AND session_id=:session AND source_chat_id=:chat FOR UPDATE'''), params)).mappings().one_or_none()
    supplied = data['mapping']
    if current is None or current['chat_id'] != supplied['chat_id'] or str(current['revision']) != supplied['revision']:
        raise agent_api.Conflict('mapping conflict')
    if await platform_pg_chats._platform(session, current['chat_id']) != 'whatsapp':
        raise mapping.ChatPlatformConflict('whatsapp chat required')
    observation = (await session.execute(text('''SELECT id,state_revision FROM s1_source_observation WHERE platform='whatsapp'
        AND archive_namespace=:ns AND wa_session_id=:session AND wa_chat_id=:chat AND wa_message_id=:message FOR UPDATE'''), params)).mappings().one_or_none()
    if observation is None:
        raise UnsupportedSourceFormat('original message required')
    if observation['state_revision'] >= 2**63-1:
        raise agent_api.Conflict('precondition failed')
    origin = (await session.execute(text('''SELECT source_version_id,original_request FROM s1_source_event
        WHERE observation_id=:id AND platform='whatsapp' ORDER BY revision LIMIT 1 FOR UPDATE'''), {'id': observation['id']})).mappings().one_or_none()
    if origin is None or json.loads(origin['original_request'])['payload']['event']['kind'] != 'message':
        raise UnsupportedSourceFormat('original message required')
    event_id, revision = uuid4(), observation['state_revision'] + 1
    result = {'observation_id': str(observation['id']), 'event_id': str(event_id), 'event_key': event['event_key'],
              'mapping': supplied, 'kind': 'delete', 'observation_state_revision': str(revision)}
    response = {'command': request['command'], 'payload': {'schema_version': 2, 'instance_ref': data['instance_ref'], 'result': result}}
    encoded = json.dumps(response, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode('utf-8')
    await session.execute(text('''INSERT INTO s1_wa_event_identity(archive_namespace,wa_session_id,wa_event_key,event_kind,
        original_request,operation_sha256,original_result) VALUES (:ns,:session,:key,'revocation',:raw,:hash,:result)'''),
        {**params, 'raw': raw, 'hash': hashlib.sha256(raw).hexdigest(), 'result': encoded})
    await session.execute(text('''INSERT INTO s1_wa_revocation(event_id,archive_namespace,wa_session_id,wa_event_key,
        observation_id,target_source_version_id,observation_state_revision,received_at)
        VALUES (:event,:ns,:session,:key,:observation,:target,:revision,:received)'''),
        {**params, 'event': event_id, 'observation': observation['id'], 'target': origin['source_version_id'],
         'revision': revision, 'received': legacy._stamp(event['received_at'])})
    await session.execute(text('UPDATE s1_source_observation SET state_revision=:revision WHERE id=:id'),
                          {'id': observation['id'], 'revision': revision})
    return response, encoded


async def event_response_bytes(session, response, event_id):
    """Emit the exact canonical raw event without an IEEE-754 round trip."""
    import copy
    import web_http
    identifier = legacy._uuid(event_id)
    original = await session.scalar(text("SELECT original_request FROM s1_source_event WHERE event_id=:id AND platform='whatsapp'"), {'id': identifier})
    if original is None:
        original = await session.scalar(text('''SELECT i.original_request FROM s1_wa_revocation r JOIN s1_wa_event_identity i
            ON i.archive_namespace=r.archive_namespace AND i.wa_session_id=r.wa_session_id AND i.wa_event_key=r.wa_event_key
            AND i.event_kind='revocation' WHERE r.event_id=:id'''), {'id': identifier})
    if original is None:
        raise LookupError('event not found')
    raw = original.encode('utf-8') if isinstance(original, str) else bytes(original)
    canonical = _canonical.canonical(_raw_event_fragment(raw.decode('utf-8')), webhook=True)
    value = copy.deepcopy(response)
    marker = 'wa-raw-event-' + str(uuid4())
    value['payload']['result']['event']['raw_event'] = marker
    encoded = web_http.encode_json_response(value)
    token = json.dumps(marker).encode('utf-8')
    t.require(encoded.count(token) == 1, 'invalid event response')
    return encoded.replace(token, canonical, 1)
