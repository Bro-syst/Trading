"""Fail-closed preflight for the proposed WhatsApp schema migration.

This module does not migrate the database. The migration must run this check in
its own transaction while all incompatible processes are stopped.
"""
import hashlib
import json
from pathlib import Path

from sqlalchemy import text

import platform_pg_sources_v1 as sources
import trading


def _file_digest(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


async def audit_legacy_sources(connection, *, source_root=None):
    """Validate stored v1 event evidence against its observation and result.

    Checks database evidence, matching operation journals and source files.
    Backup completeness requires separate migration checks.
    """
    rows = (await connection.execute(text('''
        SELECT e.event_id, e.source_version_id, e.observation_id, e.archive_namespace,
               e.update_id, e.revision, e.original_request, e.original_result,
               e.registration_fingerprint, o.archive_namespace AS obs_namespace,
               o.telegram_chat_id, o.telegram_message_id
        FROM s1_source_event e JOIN s1_source_observation o ON o.id=e.observation_id
        ORDER BY e.observation_id, e.revision
    '''))).mappings().all()
    orphans = await connection.scalar(text('''
        SELECT count(*) FROM s1_source_observation o
        WHERE NOT EXISTS (SELECT 1 FROM s1_source_event e WHERE e.observation_id=o.id)
    '''))
    if orphans:
        raise ValueError('legacy source audit failed: observation without event')
    if rows and source_root is None:
        raise ValueError('legacy source audit failed: source root required')
    root = Path(source_root).expanduser().resolve() if source_root is not None else None
    for row in rows:
        try:
            request = json.loads(row['original_request'])
            result = json.loads(row['original_result'])
            if not isinstance(request, dict) or set(request) != {'command', 'payload'}:
                raise ValueError('invalid request')
            if request['command'] != 'source-event-register':
                raise ValueError('invalid command')
            original = sources.canonical(request)
            if original != row['original_request']:
                raise ValueError('noncanonical request')
            digest = hashlib.sha256(original.encode('utf-8')).hexdigest()
            if digest != row['registration_fingerprint']:
                raise ValueError('fingerprint mismatch')
            payload = request['payload']
            sources.validate_event(payload)
            obs, event = payload['observation'], payload['event']
            if (sources._uuid(obs['archive_namespace']) != row['archive_namespace']
                    or row['archive_namespace'] != row['obs_namespace']
                    or obs['telegram_chat_id'] != row['telegram_chat_id']
                    or obs['message_id'] != row['telegram_message_id']
                    or event['update_id'] != row['update_id']):
                raise ValueError('identity mismatch')
            if (not isinstance(result, dict) or set(result) != {'schema_version', 'observation_id', 'event_id',
                    'source_version_id', 'current', 'revision'} or type(result.get('schema_version')) is not int
                    or result['schema_version'] != 1 or result.get('current') not in ('yes', 'no', 'uncertain')
                    or sources.canonical(result) != row['original_result']
                    or sources._uuid(result['observation_id']) != row['observation_id']
                    or sources._uuid(result['event_id']) != row['event_id']
                    or sources._uuid(result['source_version_id']) != row['source_version_id']
                    or result.get('revision') != str(row['revision'])):
                raise ValueError('result mismatch')
            message = (await connection.execute(text('''SELECT m.* FROM messages m JOIN s1_source_event e ON e.message_id=m.id
                WHERE e.event_id=:event'''), {'event': row['event_id']})).mappings().one()
            sent = sources._stamp(event['sent_at'])
            original_text = event['text'] if event['text'] is not None else ''
            expected_hash = hashlib.sha256(original_text.encode('utf-8')).hexdigest()
            if (message['chat_id'] != payload['mapping']['chat_id'] or message['date'] != sent.date().isoformat()
                    or message['time'] != sent.timetz().isoformat() or message['author'] != event['author']
                    or message['source_id'] != 's1:' + str(row['observation_id']) or message['version'] != row['revision']
                    or message['text'] != original_text or message['sha256'] != expected_hash):
                raise ValueError('legacy message mismatch')
            source_file = trading.safe(root, message['path'])
            if not source_file.is_file() or _file_digest(source_file) != expected_hash:
                raise ValueError('legacy source file mismatch')
            copy_path, copy_sha = message['source_copy_path'], message['source_copy_sha256']
            if (copy_path is None) != (copy_sha is None):
                raise ValueError('legacy attachment evidence incomplete')
            if copy_path is not None:
                source_copy = trading.safe(root, copy_path)
                if not source_copy.is_file() or _file_digest(source_copy) != copy_sha:
                    raise ValueError('legacy attachment file mismatch')
            attachments = (await connection.execute(text('''SELECT a.*,b.blob_id,b.path,b.sha256,b.size
                FROM s1_source_attachment a LEFT JOIN s1_source_blob b ON b.attachment_version_id=a.attachment_version_id
                WHERE a.source_version_id=:source'''), {'source': row['source_version_id']})).mappings().all()
            expected = {sources._uuid(item['attachment_version_id']): item for item in event['attachments']}
            if len(attachments) != len(expected) or {item['attachment_version_id'] for item in attachments} != set(expected):
                raise ValueError('legacy manifest mismatch')
            for attachment in attachments:
                manifest = expected[attachment['attachment_version_id']]
                if (attachment['attachment_id'] != sources._uuid(manifest['attachment_id'])
                        or attachment['name'] != manifest['name'] or attachment['mime'] != manifest['mime']
                        or attachment['declared_size'] != manifest['size'] or attachment['declared_sha256'] != manifest['sha256']):
                    raise ValueError('legacy manifest mismatch')
                if attachment['blob_id'] is not None:
                    sources._bytes(root, attachment)
                elif attachment['state'] != 'pending':
                    raise ValueError('legacy blob missing')
        except (ValueError, TypeError, KeyError, AttributeError, UnicodeError, OSError) as exc:
            raise ValueError('legacy source audit failed: invalid event evidence') from exc
    for row in rows:
        recorded = (await connection.execute(text("""SELECT result FROM operations
            WHERE key LIKE 'agent:%' AND payload_hash=:digest"""),
            {'digest': row['registration_fingerprint']})).scalars().all()
        if not recorded or any(item != row['original_result'] for item in recorded):
            raise ValueError('legacy source audit failed: invalid operation evidence')
    event_by_id = {str(row['event_id']): row for row in rows}
    results = (await connection.execute(text("SELECT payload_hash,result FROM operations WHERE key LIKE 'agent:%'"))).mappings()
    for operation in results:
        try:
            value = json.loads(operation['result'])
            keys = {'schema_version', 'observation_id', 'event_id', 'source_version_id', 'current', 'revision'}
            if isinstance(value, dict) and set(value) == keys and value['schema_version'] == 1:
                row = event_by_id.get(str(sources._uuid(value['event_id'])))
                if row is None or row['registration_fingerprint'] != operation['payload_hash'] or row['original_result'] != operation['result']:
                    raise ValueError('orphan source operation')
        except (ValueError, TypeError, KeyError, AttributeError) as exc:
            raise ValueError('legacy source audit failed: invalid operation evidence') from exc
    return {'observations': len({row['observation_id'] for row in rows}), 'events': len(rows)}
