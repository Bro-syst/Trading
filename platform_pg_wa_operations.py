"""Draft byte-exact v2 operation journal; not exposed by the current API.

The caller must provide the future schema and only expose commands after their
full lifecycle and recovery are verified. The journal and business update share
one transaction under the Trading write gateway.
"""
import hashlib
import json
import os
import tempfile
from uuid import UUID

from anyio import CancelScope
from sqlalchemy import text

import agent_api
import platform_pg_write_gateway as gateway
import platform_pg_wa_mapping as mapping
import trading as t


class UnsupportedSchema(ValueError):
    pass


def _key(value):
    t.require(isinstance(value, str), 'invalid idempotency key')
    try:
        key = UUID(value)
    except ValueError:
        raise ValueError('invalid idempotency key') from None
    t.require(key.version == 4 and str(key) == value, 'invalid idempotency key')
    return key


def _decode(raw, header, *, maximum=1_000_000):
    t.require(isinstance(raw, bytes) and 0 < len(raw) <= maximum, 'invalid request size')
    def unique(pairs):
        result = {}
        for name, value in pairs:
            t.require(name not in result, 'duplicate JSON key')
            result[name] = value
        return result
    try:
        request = json.loads(raw.decode('utf-8'), object_pairs_hook=unique,
                             parse_constant=lambda _: (_ for _ in ()).throw(ValueError('invalid JSON number')))
    except (UnicodeError, ValueError):
        raise ValueError('invalid JSON request') from None
    t.require(isinstance(request, dict) and set(request) == {'command', 'payload'}, 'invalid request')
    payload = request['payload']
    t.require(isinstance(payload, dict), 'invalid payload')
    key = _key(payload.get('idempotency_key'))
    t.require(header == str(key), 'idempotency key mismatch')
    return request, key


async def execute_mapping(sessions, raw, header, *, actor_ref):
    request, key = _decode(raw, header)
    t.require(request['command'] == 'wa-source-mapping-set-v2', 'unsupported command')
    digest = hashlib.sha256(raw).hexdigest()
    async with sessions.begin() as session:
        await gateway.acquire(session)
        if await session.scalar(text('SELECT version FROM platform_schema_version')) != 20:
            raise UnsupportedSchema('WhatsApp schema unavailable')
        instance = mapping.legacy._uuid(request['payload'].get('instance_ref'))
        if await session.scalar(text('SELECT instance_ref FROM platform_instance WHERE singleton')) != instance:
            raise mapping.InstanceMismatch('instance mismatch')
        old = (await session.execute(text('''SELECT request_bytes,operation_sha256,response_bytes FROM s1_wa_operation
            WHERE idempotency_key=:key'''), {'key': key})).mappings().one_or_none()
        if old:
            if bytes(old['request_bytes']) != raw:
                raise agent_api.Conflict('idempotency conflict')
            t.require(old['operation_sha256'] == digest, 'corrupt operation journal')
            response = json.loads(bytes(old['response_bytes']).decode('utf-8'))
            t.require(response['command'] == request['command']
                      and response['payload']['instance_ref'] == request['payload']['instance_ref'], 'corrupt operation journal')
            return response
        result = await mapping.mapping_set(session, request['payload'], actor_ref=actor_ref)
        response = json.dumps(result, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode('utf-8')
        await session.execute(text('''INSERT INTO s1_wa_operation
            (idempotency_key,request_bytes,operation_sha256,response_bytes)
            VALUES (:key,:request,:digest,:response)'''),
            {'key': key, 'request': raw, 'digest': digest, 'response': response})
    return result


async def execute_event(sessions, root, raw, header):
    from platform_pg_wa_events import register_message, register_revoke

    request, key = _decode(raw, header)
    t.require(request['command'] == 'wa-source-event-register-v2', 'unsupported command')
    digest, saved = hashlib.sha256(raw).hexdigest(), []
    async with sessions() as session:
        await session.begin()
        try:
            await gateway.acquire(session)
            if await session.scalar(text('SELECT version FROM platform_schema_version')) != 20:
                raise UnsupportedSchema('WhatsApp schema unavailable')
            instance = mapping.legacy._uuid(request['payload'].get('instance_ref'))
            if await session.scalar(text('SELECT instance_ref FROM platform_instance WHERE singleton')) != instance:
                raise mapping.InstanceMismatch('instance mismatch')
            old = (await session.execute(text('''SELECT request_bytes,operation_sha256,response_bytes FROM s1_wa_operation
                WHERE idempotency_key=:key'''), {'key': key})).mappings().one_or_none()
            if old:
                if bytes(old['request_bytes']) != raw:
                    raise agent_api.Conflict('idempotency conflict')
                t.require(old['operation_sha256'] == digest, 'corrupt operation journal')
                result = json.loads(bytes(old['response_bytes']).decode('utf-8'))
                t.require(result['command'] == request['command'] and result['payload']['instance_ref'] == request['payload']['instance_ref'], 'corrupt operation journal')
                await session.rollback()
                return result
            if request['payload'].get('event', {}).get('kind') == 'delete':
                result, encoded = await register_revoke(session, request, raw)
            else:
                result, encoded = await register_message(session, root, request, raw, saved)
            await session.execute(text('''INSERT INTO s1_wa_operation
                (idempotency_key,request_bytes,operation_sha256,response_bytes)
                VALUES (:key,:request,:digest,:response)'''),
                {'key': key, 'request': raw, 'digest': digest, 'response': encoded})
        except BaseException:
            with CancelScope(shield=True):
                await session.rollback()
            for relative in saved:
                try:
                    t.safe(root, relative).unlink(missing_ok=True)
                except (OSError, ValueError):
                    pass
            raise
        try:
            await session.commit()
        except Exception as exc:
            raise RuntimeError('PostgreSQL transaction outcome is unknown') from exc
    return result


async def execute_file(sessions, root, raw, header):
    import platform_pg_wa_files as files

    request, key = _decode(raw, header, maximum=28 * 1024 * 1024)
    command = request['command']
    t.require(command in ('wa-source-file-stage-v2', 'wa-source-file-publish-v2', 'wa-source-attachment-register-v2'), 'unsupported command')
    files.validate(request)
    prepared = tempfile.TemporaryFile() if command == 'wa-source-file-stage-v2' else None
    try:
        if prepared is not None:
            data = files.prepare_bytes(request)
            prepared.write(data)
            prepared.flush()
            os.fsync(prepared.fileno())
            del data
        digest, saved = hashlib.sha256(raw).hexdigest(), []
        async with sessions() as session:
            await session.begin()
            try:
                await gateway.acquire(session)
                if await session.scalar(text('SELECT version FROM platform_schema_version')) != 20:
                    raise UnsupportedSchema('WhatsApp schema unavailable')
                instance = mapping.legacy._uuid(request['payload'].get('instance_ref'))
                if await session.scalar(text('SELECT instance_ref FROM platform_instance WHERE singleton')) != instance:
                    raise mapping.InstanceMismatch('instance mismatch')
                old = (await session.execute(text('''SELECT request_bytes,operation_sha256,response_bytes FROM s1_wa_operation
                    WHERE idempotency_key=:key'''), {'key': key})).mappings().one_or_none()
                if old:
                    if bytes(old['request_bytes']) != raw:
                        raise agent_api.Conflict('idempotency conflict')
                    t.require(old['operation_sha256'] == digest, 'corrupt operation journal')
                    response = json.loads(bytes(old['response_bytes']).decode('utf-8'))
                    t.require(response['command'] == command and response['payload']['instance_ref'] == request['payload']['instance_ref'], 'corrupt operation journal')
                    await session.rollback()
                    return response
                if prepared is not None:
                    prepared.seek(0)
                    data = prepared.read(20 * 1024 * 1024 + 1)
                    attachment = request['payload']['attachment']
                    t.require(len(data) == attachment['size'] and hashlib.sha256(data).hexdigest() == attachment['sha256'], 'file mismatch')
                    result = await files.stage(session, root, request, data, saved)
                elif command == 'wa-source-file-publish-v2':
                    result = await files.publish(session, root, request)
                else:
                    result = await files.register_attachment(session, request)
                encoded = json.dumps(result, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode('utf-8')
                await session.execute(text('''INSERT INTO s1_wa_operation
                    (idempotency_key,request_bytes,operation_sha256,response_bytes)
                    VALUES (:key,:request,:digest,:response)'''),
                    {'key': key, 'request': raw, 'digest': digest, 'response': encoded})
            except BaseException:
                with CancelScope(shield=True):
                    await session.rollback()
                for relative in saved:
                    try:
                        t.safe(root, relative).unlink(missing_ok=True)
                    except (OSError, ValueError):
                        pass
                raise
            try:
                await session.commit()
            except Exception as exc:
                raise RuntimeError('PostgreSQL transaction outcome is unknown') from exc
        return result
    finally:
        if prepared is not None:
            prepared.close()


async def operation_get(session, payload):
    t.require(isinstance(payload, dict) and set(payload) == {'schema_version', 'instance_ref', 'idempotency_key'}, 'invalid request')
    t.require(type(payload['schema_version']) is int and payload['schema_version'] == 2, 'invalid version')
    instance, key = mapping.legacy._uuid(payload['instance_ref']), _key(payload['idempotency_key'])
    if await session.scalar(text('SELECT instance_ref FROM platform_instance WHERE singleton')) != instance:
        raise mapping.InstanceMismatch('instance mismatch')
    row = (await session.execute(text('''SELECT request_bytes,operation_sha256,response_bytes FROM s1_wa_operation
        WHERE idempotency_key=:key'''), {'key': key})).mappings().one_or_none()
    result = {'status': 'unknown'}
    if row:
        raw = bytes(row['request_bytes'])
        t.require(hashlib.sha256(raw).hexdigest() == row['operation_sha256'], 'corrupt operation journal')
        request, parsed_key = _decode(raw, str(key), maximum=28 * 1024 * 1024)
        response = json.loads(bytes(row['response_bytes']).decode('utf-8'))
        t.require(parsed_key == key and request['payload']['instance_ref'] == payload['instance_ref']
                  and response['command'] == request['command'], 'corrupt operation journal')
        event_identity = None
        if request['command'] == 'wa-source-event-register-v2':
            event_identity = {'observation': request['payload']['observation'], 'event_key': request['payload']['event']['event_key']}
            obs, event = request['payload']['observation'], request['payload']['event']
            evidence = (await session.execute(text('''SELECT original_request,original_result FROM s1_wa_event_identity
                WHERE archive_namespace=:ns AND wa_session_id=:session AND wa_event_key=:key'''),
                {'ns': mapping.legacy._uuid(obs['archive_namespace']), 'session': obs['session_id'], 'key': event['event_key']})).mappings().one_or_none()
            t.require(evidence is not None and bytes(evidence['original_request']) == raw
                      and bytes(evidence['original_result']) == bytes(row['response_bytes']), 'corrupt operation journal')
            event_id = mapping.legacy._uuid(response['payload']['result']['event_id'])
            if event['kind'] == 'delete':
                exists = await session.scalar(text('SELECT 1 FROM s1_wa_revocation WHERE event_id=:id AND wa_event_key=:key'),
                                              {'id': event_id, 'key': event['event_key']})
            else:
                exists = await session.scalar(text("SELECT 1 FROM s1_source_event WHERE event_id=:id AND platform='whatsapp' AND wa_event_key=:key"),
                                              {'id': event_id, 'key': event['event_key']})
            t.require(exists is not None, 'corrupt operation journal')
        elif request['command'] in ('wa-source-file-stage-v2', 'wa-source-file-publish-v2', 'wa-source-attachment-register-v2'):
            event_row = (await session.execute(text("SELECT original_request,registration_fingerprint,wa_event_key FROM s1_source_event WHERE event_id=:id AND platform='whatsapp'"),
                                               {'id': mapping.legacy._uuid(request['payload']['event_id'])})).mappings().one_or_none()
            t.require(event_row is not None and hashlib.sha256(event_row['original_request'].encode('utf-8')).hexdigest()
                      == event_row['registration_fingerprint'], 'corrupt operation journal')
            original_event = json.loads(event_row['original_request'])['payload']
            t.require(original_event['event']['event_key'] == event_row['wa_event_key'], 'corrupt operation journal')
            event_identity = {'observation': original_event['observation'], 'event_key': original_event['event']['event_key']}
        result = {'status': 'committed', 'command': request['command'], 'result': response['payload']['result'],
                  'operation_sha256': row['operation_sha256'], 'operation_hash_profile': 'frozen-request-bytes-sha256-v1',
                  'event_identity': event_identity}
    return {'command': 'wa-source-operation-get-v2', 'payload': {**payload, 'result': result}}
