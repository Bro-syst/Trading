"""Unexposed v4 exact-byte operation journal and recovery lookup.

No capability or HTTP route is registered by this module. A future dispatcher
must authenticate first and supply only audited v4 business handlers.
"""
import hashlib
import json
from pathlib import Path
from uuid import UUID

from anyio import CancelScope
from jsonschema import Draft202012Validator, FormatChecker
from referencing import Resource
from sqlalchemy import text

from platform_pg_legacy_visibility import wa_schema

import agent_api
import platform_pg_positions as positions
import platform_pg_wa_mapping as wa_mapping
import platform_pg_wa_operations as wa_operations
import platform_pg_write_gateway as gateway
import trading

_SCHEMA = json.loads((Path(__file__).resolve().parent / 'Проект-WhatsApp-контракта' / 'position-v4.schema.json').read_text())
_REGISTRY = positions._REGISTRY.with_resource(_SCHEMA['$id'], Resource.from_contents(_SCHEMA))
_COMMANDS = frozenset(('position-confirm', 'position-update', 'position-links-update', 'position-text-save'))


def _validator(definition):
    return Draft202012Validator({'$ref': _SCHEMA['$id'] + '#/$defs/' + definition}, registry=_REGISTRY, format_checker=FormatChecker())


def _key(value):
    return wa_operations._key(value)


def _request(raw, header):
    trading.require(isinstance(raw, bytes) and 0 < len(raw) <= 1_000_000, 'invalid request size')
    key = _key(header)
    def unique(pairs):
        obj = {}
        for name, value in pairs:
            trading.require(name not in obj, 'duplicate JSON key')
            obj[name] = value
        return obj
    try:
        request = json.loads(raw.decode('utf-8'), object_pairs_hook=unique,
                             parse_constant=lambda _: (_ for _ in ()).throw(ValueError('invalid JSON number')))
    except (UnicodeError, ValueError):
        raise ValueError('invalid JSON request') from None
    trading.require(isinstance(request, dict) and set(request) == {'command', 'payload'}
                    and request['command'] in _COMMANDS and isinstance(request['payload'], dict), 'invalid request')
    trading.require('idempotency_key' not in request['payload'], 'idempotency key belongs in header')
    validator = _validator('request_' + request['command'] + '-v3')
    trading.require(validator.is_valid(request), 'invalid position DTO')
    return request, key


def _validate_result(command, request, result):
    trading.require(_validator('response_' + command + '-v3').is_valid(result), 'invalid position result')
    payload = request['payload']
    if command == 'position-confirm' and result.get('outcome') == 'existing':
        identity = result['current_position_show']
        trading.require(UUID(identity['installation_namespace']) == UUID(payload['installation_namespace'])
                        and UUID(identity['position_id']) == UUID(payload['position_id']), 'position identity mismatch')
    elif command in ('position-text-save', 'position-links-update'):
        trading.require(UUID(result['readback']['summary']['position_id']) == UUID(payload['position_id']), 'position identity mismatch')
    else:
        trading.require(UUID(result['position_id']) == UUID(payload['position_id']), 'position identity mismatch')


async def execute_with_handler(sessions, root, raw, header, handler):
    """Execute one audited handler atomically with journal; not API-wired."""
    request, key = _request(raw, header)
    payload, command = request['payload'], request['command']
    digest, saved = hashlib.sha256(raw).hexdigest(), []
    namespace, position, instance = UUID(payload['installation_namespace']), UUID(payload['position_id']), UUID(payload['instance_ref'])
    async with sessions() as session:
        await session.begin()
        try:
            await gateway.acquire(session)
            if not await wa_schema(session):
                raise wa_operations.UnsupportedSchema('position v4 schema unavailable')
            if await session.scalar(text('SELECT instance_ref FROM platform_instance WHERE singleton')) != instance:
                raise wa_mapping.InstanceMismatch('instance mismatch')
            old = (await session.execute(text('''SELECT request_bytes,operation_sha256,result_bytes,command,
                installation_namespace,position_id,instance_ref FROM s1_wa_position_operation WHERE idempotency_key=:key'''),
                {'key': key})).mappings().one_or_none()
            if old:
                if bytes(old['request_bytes']) != raw:
                    raise agent_api.Conflict('idempotency conflict')
                trading.require(old['operation_sha256'] == digest and old['command'] == command and old['instance_ref'] == instance
                    and old['installation_namespace'] == namespace and old['position_id'] == position, 'corrupt position journal')
                result = json.loads(bytes(old['result_bytes']).decode('utf-8'))
                _validate_result(command, request, result)
                await session.rollback()
                return result
            # The marker attributes generic history; it is not authorization.
            await session.execute(text("SELECT set_config('trading.wa_position_write','on',true)"))
            result = await handler(session, root, payload, saved)
            _validate_result(command, request, result)
            encoded = json.dumps(result, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode('utf-8')
            await session.execute(text('''INSERT INTO s1_wa_position_operation
                (idempotency_key,instance_ref,command,installation_namespace,position_id,request_bytes,operation_sha256,result_bytes)
                VALUES (:key,:instance,:command,:namespace,:position,:request,:digest,:result)'''),
                {'key': key, 'instance': instance, 'command': command, 'namespace': namespace, 'position': position,
                 'request': raw, 'digest': digest, 'result': encoded})
        except BaseException:
            with CancelScope(shield=True):
                await session.rollback()
            for relative in saved:
                try: trading.safe(root, relative).unlink(missing_ok=True)
                except (OSError, ValueError): pass
            raise
        try:
            await session.commit()
        except Exception as exc:
            raise RuntimeError('PostgreSQL transaction outcome is unknown') from exc
    return result


async def operation_get(session, payload):
    request = {'command': 'wa-position-operation-get-v4', 'payload': payload}
    trading.require(_validator('request_wa-position-operation-get-v4').is_valid(request), 'invalid lookup request')
    instance, key = UUID(payload['instance_ref']), _key(payload['idempotency_key'])
    if await session.scalar(text('SELECT instance_ref FROM platform_instance WHERE singleton')) != instance:
        raise wa_mapping.InstanceMismatch('instance mismatch')
    row = (await session.execute(text('''SELECT request_bytes,operation_sha256,result_bytes,command,installation_namespace,position_id,instance_ref
        FROM s1_wa_position_operation WHERE idempotency_key=:key'''), {'key': key})).mappings().one_or_none()
    result = {'status': 'unknown'}
    if row:
        raw = bytes(row['request_bytes'])
        trading.require(hashlib.sha256(raw).hexdigest() == row['operation_sha256'], 'corrupt position journal')
        original, original_key = _request(raw, str(key))
        data = original['payload']; saved = json.loads(bytes(row['result_bytes']).decode('utf-8'))
        trading.require(original_key == key and UUID(data['instance_ref']) == row['instance_ref'] == instance
            and original['command'] == row['command'] and UUID(data['installation_namespace']) == row['installation_namespace']
            and UUID(data['position_id']) == row['position_id'], 'corrupt position journal')
        _validate_result(original['command'], original, saved)
        result = {'status': 'committed', 'command': original['command'], 'result': saved,
                  'operation_sha256': row['operation_sha256'], 'operation_hash_profile': 'frozen-request-bytes-sha256-v1',
                  'position_identity': {'installation_namespace': data['installation_namespace'], 'position_id': data['position_id']}}
    response = {'command': 'wa-position-operation-get-v4', 'payload': {**payload, 'result': result}}
    trading.require(_validator('response_wa-position-operation-get-v4').is_valid(response), 'invalid lookup result')
    return response
