"""v4 source and file CAS checks; caller holds the shared write gateway."""
import json
from uuid import UUID

from sqlalchemy import text

import agent_api
import platform_pg_chats
import platform_pg_sources_v1 as legacy
import trading


def _uuid(value):
    return legacy._uuid(value)


def _items(records):
    return [item.get('link', item) for item in records]


async def check_sources(session, root, conditions, links, documents, target_chat):
    """Recheck the exact source/file set and verified bytes in one transaction."""
    links, documents = _items(links), _items(documents)
    required_sources = {_uuid(item['source_version_id']) for item in links + documents}
    condition_ids = [_uuid(item['source_version_id']) for item in conditions]
    trading.require(len(set(condition_ids)) == len(condition_ids) and set(condition_ids) == required_sources, 'source precondition set mismatch')
    files = {}
    all_versions = []
    for document in documents:
        source, version = _uuid(document['source_version_id']), _uuid(document['attachment_version_id'])
        files.setdefault(source, {})[version] = document
        all_versions.append(version)
    trading.require(len(all_versions) == len(set(all_versions)), 'duplicate attachment')
    snapshots = {}
    for condition in sorted(conditions, key=lambda item: str(_uuid(item['source_version_id']))):
        source_id = _uuid(condition['source_version_id'])
        event = (await session.execute(text('''SELECT e.source_version_id,e.observation_id,e.revision,e.current_state,e.platform,
            e.original_request,o.archive_namespace,o.telegram_chat_id,o.telegram_message_id,o.wa_session_id,o.wa_chat_id,
            o.wa_message_id,o.state_revision,m.chat_id AS message_chat
            FROM s1_source_event e JOIN s1_source_observation o ON o.id=e.observation_id JOIN messages m ON m.id=e.message_id
            WHERE e.source_version_id=:id FOR UPDATE OF e,o'''), {'id': source_id})).mappings().one_or_none()
        if event is None:
            raise agent_api.Conflict('precondition failed')
        if (_uuid(condition['observation_id']) != event['observation_id']
                or condition['observation_state_revision'] != str(event['state_revision'])
                or condition['event_revision'] != str(event['revision']) or event['current_state'] != 'yes'):
            raise agent_api.Conflict('source uncertain')
        key = condition['mapping']['key']; platform = event['platform']
        if platform == 'whatsapp':
            expected_key = {'platform': 'whatsapp', 'archive_namespace': str(event['archive_namespace']),
                            'session_id': event['wa_session_id'], 'source_chat_id': event['wa_chat_id']}
            current = (await session.execute(text('''SELECT chat_id,revision FROM s1_wa_mapping
                WHERE archive_namespace=:ns AND session_id=:session AND source_chat_id=:chat FOR UPDATE'''),
                {'ns': event['archive_namespace'], 'session': event['wa_session_id'], 'chat': event['wa_chat_id']})).mappings().one_or_none()
            if await session.scalar(text('SELECT EXISTS(SELECT 1 FROM s1_wa_revocation WHERE observation_id=:id)'), {'id': event['observation_id']}):
                raise agent_api.Conflict('source uncertain')
        elif platform == 'telegram':
            expected_key = {'platform': 'telegram', 'archive_namespace': str(event['archive_namespace']), 'telegram_chat_id': event['telegram_chat_id']}
            current = (await session.execute(text('''SELECT chat_id,revision FROM s1_source_mapping
                WHERE archive_namespace=:ns AND telegram_chat_id=:chat FOR UPDATE'''),
                {'ns': event['archive_namespace'], 'chat': event['telegram_chat_id']})).mappings().one_or_none()
        else:
            raise agent_api.Conflict('precondition failed')
        normalized = dict(key)
        normalized['archive_namespace'] = str(_uuid(normalized['archive_namespace']))
        mapping = condition['mapping']
        if (normalized != expected_key or current is None or current['chat_id'] != mapping['chat_id']
                or str(current['revision']) != mapping['revision'] or current['chat_id'] != target_chat
                or event['message_chat'] != target_chat or await platform_pg_chats._platform(session, target_chat) != platform):
            raise agent_api.Conflict('precondition failed')
        supplied = condition['attachments']
        supplied_ids = [_uuid(item['attachment_version_id']) for item in supplied]
        if len(set(supplied_ids)) != len(supplied_ids) or set(supplied_ids) != set(files.get(source_id, {})):
            raise agent_api.Conflict('precondition failed')
        for attachment in supplied:
            version = _uuid(attachment['attachment_version_id'])
            row = (await session.execute(text('''SELECT a.*,b.blob_id,b.path,b.sha256,b.size FROM s1_source_attachment a
                LEFT JOIN s1_source_blob b ON b.attachment_version_id=a.attachment_version_id
                WHERE a.source_version_id=:source AND a.attachment_version_id=:version FOR UPDATE OF a'''),
                {'source': source_id, 'version': version})).mappings().one_or_none()
            link = files[source_id][version]
            if (row is None or row['state'] != 'published' or row['blob_id'] is None
                    or str(row['revision']) != attachment['attachment_revision']
                    or row['blob_id'] != _uuid(attachment['blob_id']) or row['sha256'] != attachment['sha256']
                    or str(row['revision']) != link['attachment_revision'] or row['blob_id'] != _uuid(link['blob_id'])
                    or row['sha256'] != link['sha256']):
                raise agent_api.Conflict('precondition failed')
            try:
                legacy._bytes(root, row)
            except (ValueError, OSError):
                raise agent_api.Conflict('precondition failed') from None
        snapshots[source_id] = event
    for link in links:
        event = snapshots[_uuid(link['source_version_id'])]
        if (link['basis'] == 'whatsapp' and event['platform'] != 'whatsapp'
                or link['basis'] == 'telegram' and event['platform'] != 'telegram'
                or link['expected_revision'] != str(event['revision'])):
            raise agent_api.Conflict('precondition failed')
    for document in documents:
        event = snapshots[_uuid(document['source_version_id'])]
        if (document['basis'] == 'whatsapp' and event['platform'] != 'whatsapp'
                or document['basis'] == 'telegram' and event['platform'] != 'telegram'):
            raise agent_api.Conflict('precondition failed')
    # WA supporting relations require proof in registered immutable events.
    primary = [link for link in links if link['role'] == 'primary']
    if len(primary) == 1:
        primary_event = snapshots[_uuid(primary[0]['source_version_id'])]
        for link in links:
            if link['role'] != 'supporting' or link['basis'] != 'whatsapp':
                continue
            candidate = snapshots[_uuid(link['source_version_id'])]
            if (candidate['platform'] != 'whatsapp' or primary_event['platform'] != 'whatsapp'
                    or candidate['archive_namespace'] != primary_event['archive_namespace']
                    or candidate['wa_session_id'] != primary_event['wa_session_id']):
                raise agent_api.Conflict('precondition failed')
            def references(left, right):
                related = json.loads(left['original_request'])['payload']['event']['relations']
                return any(item.get('type') in ('reply', 'forward')
                           and item.get('source_chat_id') == right['wa_chat_id']
                           and item.get('source_message_id') == right['wa_message_id'] for item in related)
            if not references(candidate, primary_event) and not references(primary_event, candidate):
                raise agent_api.Conflict('precondition failed')
    return snapshots


async def check_affected(session, root, command, payload, row, snapshot):
    """Validate exact position CAS for changes to shared company/invoice rows.

    Legacy offers with no position identity cannot be expressed in the v4
    precondition DTO and are rejected rather than implicitly modified.
    """
    provided = payload['affected_position_preconditions']
    expected = {}
    if command == 'position-update' and payload.get('changes') is not None:
        before = snapshot['card']; changes = payload['changes']
        card = json.loads(json.dumps(before))
        for name, value in changes.items():
            if name in ('company', 'bank', 'terms', 'invoice') and isinstance(value, dict) and isinstance(card.get(name), dict):
                card[name].update(value)
            else:
                card[name] = value
        previous_company = before['company']['existing_id']
        next_company = card['company']['existing_id']
        target_company = row['company_id'] if next_company == previous_company else next_company
        company_changed = False
        if target_company is not None:
            company = (await session.execute(text('SELECT * FROM companies WHERE id=:id FOR UPDATE'), {'id': target_company})).mappings().one_or_none()
            if company is None:
                raise agent_api.Conflict('precondition failed')
            identity = payload['enrichment']['company']
            _, inn, status = trading.company_create_identity({'company': card['company']})
            company_changed = (any(company[field] != identity[field] for field in ('name', 'inn', 'kpp', 'ogrn'))
                               or company['inn_status'] != status)
        if company_changed:
            rows = (await session.execute(text('''SELECT * FROM s1_position WHERE company_id=:id
                AND (installation_namespace,position_id)<>(:ns,:position) ORDER BY installation_namespace,position_id FOR UPDATE'''),
                {'id': target_company, 'ns': row['installation_namespace'], 'position': row['position_id']})).mappings().all()
            for other in rows:
                expected[(other['installation_namespace'], other['position_id'])] = other
            legacy = await session.scalar(text('''SELECT EXISTS(SELECT 1 FROM offers o LEFT JOIN s1_position p ON p.offer_id=o.id
                WHERE o.company_id=:id AND p.offer_id IS NULL)'''), {'id': target_company})
            if legacy:
                raise agent_api.Conflict('precondition failed')
        old_invoice, new_invoice = before['invoice'], card['invoice']
        same_invoice = (old_invoice is not None and new_invoice is not None and row['invoice_id'] is not None
                        and old_invoice['existing_id'] == new_invoice['existing_id'] and before['kind'] == card['kind'])
        invoice_changed = False
        if same_invoice:
            invoice = (await session.execute(text('SELECT data FROM invoices WHERE id=:id FOR UPDATE'), {'id': row['invoice_id']})).scalar_one_or_none()
            if invoice is None:
                raise agent_api.Conflict('precondition failed')
            current_data = json.loads(invoice)
            fields = ('number','date','due_date','amount','currency','subject','vat','description')
            proposed = dict(current_data)
            for field in fields:
                proposed[field] = new_invoice[field]
            proposed = trading.normalize_invoice_data(proposed)
            invoice_changed = any(current_data.get(field) != proposed.get(field) for field in fields)
        if invoice_changed:
            rows = (await session.execute(text('''SELECT * FROM s1_position WHERE invoice_id=:id
                AND (installation_namespace,position_id)<>(:ns,:position) ORDER BY installation_namespace,position_id FOR UPDATE'''),
                {'id': row['invoice_id'], 'ns': row['installation_namespace'], 'position': row['position_id']})).mappings().all()
            for other in rows:
                expected[(other['installation_namespace'], other['position_id'])] = other
            legacy = await session.scalar(text('''SELECT EXISTS(SELECT 1 FROM invoice_offers io LEFT JOIN s1_position p ON p.offer_id=io.offer_id
                WHERE io.invoice_id=:id AND p.offer_id IS NULL)'''), {'id': row['invoice_id']})
            if legacy:
                raise agent_api.Conflict('precondition failed')
    supplied = {}
    for item in provided:
        key = (_uuid(item['installation_namespace']), _uuid(item['position_id']))
        if key in supplied:
            raise agent_api.Conflict('precondition failed')
        supplied[key] = item
    if len(expected) > 100 or set(expected) != set(supplied):
        raise agent_api.Conflict('precondition failed')
    for key, other in expected.items():
        item = supplied[key]
        if item['expected_revision'] != str(other['revision']):
            raise agent_api.Conflict('precondition failed')
        other_snapshot = json.loads(other['snapshot'])
        await check_sources(session, root, item['source_state_preconditions'], other_snapshot['source_links'],
                            other_snapshot['documents'], other_snapshot['chat_id'])


async def validate_request(session, root, command, payload):
    """Validate v4 current state while holding gateway, before any business write.

    The caller must first validate the complete v4 DTO and instance; this
    function does not itself implement any position mutation or authorization.
    """
    namespace, position = _uuid(payload['installation_namespace']), _uuid(payload['position_id'])
    row = (await session.execute(text('''SELECT * FROM s1_position WHERE installation_namespace=:ns AND position_id=:id FOR UPDATE'''),
                                 {'ns': namespace, 'id': position})).mappings().one_or_none()
    if command == 'position-confirm':
        links, documents, target = payload['source_links'], payload['documents'], payload['target']['chat_id']
        if row is not None:
            if row['contract_version'] != 4:
                raise agent_api.Conflict('precondition failed')
            snapshot = json.loads(row['snapshot'])
            old_sources = {_uuid(link['link']['source_version_id']) for link in snapshot['source_links']}
            old_documents = {_uuid(link['link']['attachment_version_id']) for link in snapshot['documents']}
            if old_sources != {_uuid(link['source_version_id']) for link in links} or old_documents != {_uuid(link['attachment_version_id']) for link in documents}:
                raise agent_api.Conflict('precondition failed')
        else:
            snapshot = None
    else:
        if row is None or row['contract_version'] != 4 or payload['expected_revision'] != str(row['revision']):
            raise agent_api.Conflict('precondition failed')
        snapshot = json.loads(row['snapshot'])
        links, documents, target = _items(snapshot['source_links']), _items(snapshot['documents']), snapshot['chat_id']
        if command == 'position-text-save':
            actual_text_revision = snapshot['client_text']['revision'] if snapshot['client_text'] is not None else None
            if payload['expected_text_revision'] != actual_text_revision:
                raise agent_api.Conflict('precondition failed')
        if command == 'position-links-update':
            for field, records in (('remove_sources', snapshot['source_links']), ('remove_documents', snapshot['documents'])):
                current = {_uuid(record['link_id']): record for record in records}
                removed = set()
                for item in payload[field]:
                    identifier = _uuid(item['link_id'])
                    record = current.get(identifier)
                    if (identifier in removed or record is None or item['expected_revision'] != record['revision']
                            or field == 'remove_sources' and record['link']['role'] == 'primary'):
                        raise agent_api.Conflict('precondition failed')
                    removed.add(identifier)
            links += payload['add_sources']
            documents += payload['add_documents']
    source_ids = [_uuid(link['source_version_id']) for link in links]
    if len(source_ids) != len(set(source_ids)):
        raise agent_api.Conflict('precondition failed')
    await check_sources(session, root, payload['source_state_preconditions'], links, documents, target)
    if command == 'position-confirm':
        primary = next((link for link in links if link['role'] == 'primary'), None)
        if primary is None:
            raise agent_api.Conflict('precondition failed')
        precondition = next(item for item in payload['source_state_preconditions'] if _uuid(item['source_version_id']) == _uuid(primary['source_version_id']))
        if precondition['mapping']['revision'] != payload['target']['mapping_revision']:
            raise agent_api.Conflict('precondition failed')
    await check_affected(session, root, command, payload, row, snapshot)
    return row, snapshot
