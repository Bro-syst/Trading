"""Experimental v2 file operations for an already verified WA manifest."""
import base64
import binascii
import copy
import hashlib
import json
from pathlib import Path
from uuid import uuid4

import jsonschema
from sqlalchemy import text

import agent_api
import platform_pg_chats
import platform_pg_sources_v1 as legacy
import platform_pg_wa_mapping as mapping
import trading as t

_schema = json.loads((Path(__file__).resolve().parent / 'Проект-WhatsApp-контракта' / 'source-v2.schema.json').read_text())
_stage_schema = copy.deepcopy(_schema)
# A regex repeated over a 20 MiB base64 string consumes excessive memory in
# Python's regex engine. prepare_bytes performs strict decoding and an exact
# re-encoding check instead, while the schema still enforces the size bound.
_stage_schema['$defs']['request_wa-source-file-stage-v2']['properties']['payload']['properties']['data_base64'].pop('pattern')
_validators = {}


def validate(request):
    definition = 'request_' + request['command']
    t.require(definition in _schema['$defs'], 'invalid file command')
    if definition not in _validators:
        definitions = _stage_schema['$defs'] if request['command'] == 'wa-source-file-stage-v2' else _schema['$defs']
        _validators[definition] = jsonschema.Draft202012Validator({'$ref': '#/$defs/' + definition, '$defs': definitions},
                                                                  format_checker=jsonschema.FormatChecker())
    validator = _validators[definition]
    t.require(validator.is_valid(request), 'invalid file request')
    p = request['payload']
    for name in ('expected_observation_state_revision', 'expected_attachment_revision', 'expected_event_revision'):
        if name in p:
            t.require(int(p[name]) <= 2**63 - 1, 'invalid revision')


def prepare_bytes(request):
    validate(request)
    payload = request['payload']; attachment = payload['attachment']
    try:
        data = base64.b64decode(payload['data_base64'], validate=True)
    except (ValueError, binascii.Error):
        raise ValueError('invalid file data') from None
    t.require(base64.b64encode(data).decode('ascii') == payload['data_base64']
              and len(data) == attachment['size'] and hashlib.sha256(data).hexdigest() == attachment['sha256'], 'file mismatch')
    return data


async def _context(session, event_id, *, lock):
    suffix = ' FOR UPDATE OF e,o' if lock else ''
    row = (await session.execute(text('''SELECT e.event_id,e.source_version_id,e.revision AS event_revision,
        e.original_request,e.current_state,o.id AS observation_id,o.state_revision,o.archive_namespace,
        o.wa_session_id,o.wa_chat_id FROM s1_source_event e JOIN s1_source_observation o ON o.id=e.observation_id
        WHERE e.event_id=:id AND e.platform='whatsapp' AND o.platform='whatsapp' ''' + suffix),
        {'id': legacy._uuid(event_id)})).mappings().one_or_none()
    if row is None:
        raise LookupError('event not found')
    return row


async def _check_current(session, row, payload):
    if str(row['state_revision']) != payload['expected_observation_state_revision']:
        raise agent_api.Conflict('precondition failed')
    if row['state_revision'] >= 2**63-1 or row['current_state'] != 'yes':
        raise agent_api.Conflict('source uncertain')
    if await session.scalar(text('SELECT EXISTS(SELECT 1 FROM s1_wa_revocation WHERE observation_id=:id)'), {'id': row['observation_id']}):
        raise agent_api.Conflict('source uncertain')
    saved = json.loads(row['original_request'])['payload']['mapping']
    current = (await session.execute(text('''SELECT chat_id,revision FROM s1_wa_mapping
        WHERE archive_namespace=:ns AND session_id=:session AND source_chat_id=:chat FOR UPDATE'''),
        {'ns': row['archive_namespace'], 'session': row['wa_session_id'], 'chat': row['wa_chat_id']})).mappings().one_or_none()
    if current is None or current['chat_id'] != saved['chat_id'] or str(current['revision']) != saved['revision']:
        raise agent_api.Conflict('mapping conflict')
    if await platform_pg_chats._platform(session, current['chat_id']) != 'whatsapp':
        raise mapping.ChatPlatformConflict('whatsapp chat required')


async def _attachment(session, event, version, *, lock):
    suffix = ' FOR UPDATE OF a' if lock else ''
    return (await session.execute(text('''SELECT a.*,b.blob_id,b.path,b.sha256,b.size FROM s1_source_attachment a
        LEFT JOIN s1_source_blob b ON b.attachment_version_id=a.attachment_version_id
        WHERE a.source_version_id=:source AND a.attachment_version_id=:version ''' + suffix),
        {'source': event['source_version_id'], 'version': legacy._uuid(version)})).mappings().one_or_none()


def _metadata(row):
    return {'file_id': str(row['attachment_id']), 'version_id': str(row['attachment_version_id']),
            'filename': row['name'], 'mime_type': row['mime'], 'size': row['declared_size'], 'sha256': row['declared_sha256']}


def _response(request, result):
    return {'command': request['command'], 'payload': {'schema_version': 2,
            'instance_ref': request['payload']['instance_ref'], 'result': result}}


async def stage(session, root, request, data, saved):
    payload = request['payload']; event = await _context(session, payload['event_id'], lock=True)
    await _check_current(session, event, payload)
    row = await _attachment(session, event, payload['attachment']['version_id'], lock=True)
    if row is None or _metadata(row) != payload['attachment']:
        raise ValueError('file manifest mismatch')
    if str(row['revision']) != payload['expected_attachment_revision']:
        raise agent_api.Conflict('precondition failed')
    if row['revision'] >= 2**63 - 1 or row['state'] == 'published':
        raise agent_api.Conflict('precondition failed')
    revision, state_revision = row['revision'], event['state_revision']
    if row['blob_id'] is None:
        path = t.save_file(root, 'source-v2/blobs', '.bin', data); saved.append(path)
        blob = uuid4()
        await session.execute(text('''INSERT INTO s1_source_blob(blob_id,attachment_version_id,path,sha256,size)
            VALUES (:id,:attachment,:path,:sha,:size)'''), {'id': blob, 'attachment': row['attachment_version_id'],
            'path': path, 'sha': payload['attachment']['sha256'], 'size': len(data)})
        revision += 1; state_revision += 1
        await session.execute(text("UPDATE s1_source_attachment SET state='verified',revision=:revision WHERE attachment_version_id=:id"),
                              {'revision': revision, 'id': row['attachment_version_id']})
        await session.execute(text('UPDATE s1_source_observation SET state_revision=:revision WHERE id=:id'),
                              {'revision': state_revision, 'id': event['observation_id']})
    else:
        t.require(row['sha256'] == payload['attachment']['sha256'] and row['size'] == len(data), 'file mismatch')
        legacy._bytes(root, row)
        blob = row['blob_id']
    return _response(request, {'event_id': payload['event_id'], 'version_id': payload['attachment']['version_id'],
        'blob_id': str(blob), 'sha256': payload['attachment']['sha256'], 'size': len(data), 'state': 'staged',
        'observation_state_revision': str(state_revision), 'attachment_revision': str(revision)})


async def publish(session, root, request):
    payload = request['payload']; event = await _context(session, payload['event_id'], lock=True)
    await _check_current(session, event, payload)
    row = await _attachment(session, event, payload['version_id'], lock=True)
    if row is None or row['blob_id'] != legacy._uuid(payload['blob_id']) or row['sha256'] != payload['expected_sha256']:
        raise ValueError('file mismatch')
    if str(row['revision']) != payload['expected_attachment_revision']:
        raise agent_api.Conflict('precondition failed')
    if row['revision'] >= 2**63 - 1:
        raise agent_api.Conflict('precondition failed')
    legacy._bytes(root, row)
    revision, state_revision = row['revision'], event['state_revision']
    if row['state'] != 'published':
        revision += 1; state_revision += 1
        await session.execute(text("UPDATE s1_source_attachment SET state='published',revision=:revision WHERE attachment_version_id=:id"),
                              {'revision': revision, 'id': row['attachment_version_id']})
        await session.execute(text('UPDATE s1_source_observation SET state_revision=:revision WHERE id=:id'),
                              {'revision': state_revision, 'id': event['observation_id']})
    return _response(request, {'event_id': payload['event_id'], 'version_id': payload['version_id'], 'blob_id': payload['blob_id'],
        'sha256': payload['expected_sha256'], 'state': 'published', 'observation_state_revision': str(state_revision),
        'attachment_revision': str(revision)})


async def read_file(session, root, request):
    validate(request)
    payload = request['payload']
    instance = legacy._uuid(payload['instance_ref'])
    if await session.scalar(text('SELECT instance_ref FROM platform_instance WHERE singleton')) != instance:
        raise mapping.InstanceMismatch('instance mismatch')
    event = await _context(session, payload['event_id'], lock=False)
    row = await _attachment(session, event, payload['version_id'], lock=False)
    if row is None:
        raise LookupError('file not found')
    if request['command'] == 'wa-source-file-get-v2':
        state = {'pending': 'not_staged', 'verified': 'staged', 'published': 'published'}[row['state']]
        if row['blob_id'] is not None:
            try:
                legacy._bytes(root, row)
            except (ValueError, OSError):
                state = 'unavailable'
        return _response(request, {'event_id': payload['event_id'], 'attachment': _metadata(row), 'server_state': state})
    if request['command'] != 'wa-source-file-read-v2' or row['state'] != 'published' or row['blob_id'] != legacy._uuid(payload['blob_id']):
        raise LookupError('file not found')
    try:
        raw = legacy._bytes(root, row)
    except (ValueError, OSError):
        raise LookupError('file not found') from None
    return _response(request, {'event_id': payload['event_id'], 'version_id': payload['version_id'],
        'blob_id': payload['blob_id'], 'sha256': row['sha256'], 'size': len(raw),
        'data_base64': base64.b64encode(raw).decode('ascii')})


async def register_attachment(session, request):
    """Register a separately confirmed file version for proven event media."""
    payload = request['payload']; event = await _context(session, payload['event_id'], lock=True)
    await _check_current(session, event, payload)
    if str(event['event_revision']) != payload['expected_event_revision']:
        raise agent_api.Conflict('precondition failed')
    attachment = payload['attachment']
    original = json.loads(event['original_request'])['payload']['event']['raw_event']['payload']
    media = original.get('media')
    if (original.get('hasMedia') is not True or not isinstance(media, dict)
            or media.get('filename') != attachment['filename'] or media.get('mimetype') != attachment['mime_type']):
        raise ValueError('unverified media association')
    t.require(all('\0' not in attachment[name] for name in ('filename', 'mime_type')), 'invalid attachment')
    prior = (await session.execute(text('SELECT attachment_id,attachment_version_id FROM s1_source_attachment WHERE source_version_id=:id'),
                                   {'id': event['source_version_id']})).mappings().all()
    file_id, version_id = legacy._uuid(attachment['file_id']), legacy._uuid(attachment['version_id'])
    if any(row['attachment_id'] != file_id or row['attachment_version_id'] == version_id for row in prior):
        raise agent_api.Conflict('precondition failed')
    if await session.scalar(text('SELECT 1 FROM s1_source_attachment WHERE attachment_version_id=:id'), {'id': version_id}):
        raise agent_api.Conflict('precondition failed')
    await session.execute(text('''INSERT INTO s1_source_attachment(attachment_id,attachment_version_id,source_version_id,
        name,mime,declared_size,declared_sha256) VALUES (:file,:version,:source,:name,:mime,:size,:sha)'''),
        {'file': file_id, 'version': version_id, 'source': event['source_version_id'], 'name': attachment['filename'],
         'mime': attachment['mime_type'], 'size': attachment['size'], 'sha': attachment['sha256']})
    next_revision = event['state_revision'] + 1
    await session.execute(text('UPDATE s1_source_observation SET state_revision=:revision WHERE id=:id'),
                          {'revision': next_revision, 'id': event['observation_id']})
    return _response(request, {'event_id': payload['event_id'], 'attachment': attachment,
        'observation_state_revision': str(next_revision), 'attachment_revision': '1'})
