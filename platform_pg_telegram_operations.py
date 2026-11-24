"""Durable Telegram operations: immutable snapshots and explicit decisions."""
import asyncio
import base64
import datetime as dt
import json
from uuid import uuid4

from sqlalchemy import text

import platform_pg_chats as chats
import platform_pg_telegram as telegram
import platform_pg_telegram_archive as archive
import platform_pg_telegram_files as files
import platform_pg_telegram_roles as roles


def valid_send(payload):
    return set(payload) == {'preview_id', 'expected_revision'} and archive._uuid(payload['preview_id']) and roles._revision(payload['expected_revision'])


def _attempt():
    return {'attempt_id': str(uuid4()), 'state': 'pending', 'cancelled': False, 'late_conflict': False,
            'conflict_observation_ids': [], 'telegram_message_id': None, 'telegram_message_id_zero': False,
            'started_at': None, 'completed_at': None, 'reason_code': None, 'retry_after_seconds': None, 'next_attempt_at': None}


def _stale(reason):
    error = telegram.TelegramError(409, 'snapshot_stale')
    error.pause_reason = reason
    return error


def component(edges, addresses):
    result = set(addresses)
    changed = True
    while changed:
        changed = False
        for row in edges:
            if row['old_chat_id'] in result or row['new_chat_id'] in result:
                before = len(result)
                result.update((row['old_chat_id'], row['new_chat_id']))
                changed = changed or len(result) != before
    return result


async def lock_addresses(session, addresses):
    await session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended('telegram.delivery.graph',0))"))
    edges = (await session.execute(text('SELECT old_chat_id,new_chat_id,conflict FROM telegram_delivery_chat_migrations'))).mappings().all()
    related = component(edges, addresses)
    for address in sorted(related, key=int):
        await session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended('telegram.delivery.address:' || :address, 0))"), {'address': address})
    return related, any(row['conflict'] and (row['old_chat_id'] in related or row['new_chat_id'] in related) for row in edges)


async def _validate_snapshot(session, root, saved, *, lock=True):
    bot = (await session.execute(text('SELECT bot_id,display_name,revision FROM telegram_bot_settings' + (' FOR SHARE' if lock else '')))).mappings().one()
    if bot['bot_id'] is None or bot['revision'] != saved['bot_revision']:
        raise _stale('bot_changed')
    recipients = saved['recipients']
    for recipient in sorted(recipients, key=lambda r: r['internal_chat_id']):
        chat = (await session.execute(text('SELECT id,name,recipient FROM chats WHERE id=:id' + (' FOR SHARE' if lock else '')),
            {'id': recipient['internal_chat_id']})).mappings().first()
        if not chat or not chat['recipient']:
            raise _stale('binding_changed')
    for recipient in sorted(recipients, key=lambda r: r['binding_id']):
        row = (await session.execute(text('SELECT * FROM telegram_bindings WHERE binding_id=CAST(:id AS uuid)' + (' FOR SHARE' if lock else '')),
            {'id': recipient['binding_id']})).mappings().first()
        if (not row or row['lifecycle'] != 'active' or str(row['revision']) != recipient['binding_revision']
                or row['bot_id'] != bot['bot_id'] or row['bot_id'] != recipient['bot_id']
                or row['telegram_chat_id'] != recipient['telegram_chat_id']
                or row['internal_chat_id'] != recipient['internal_chat_id'] or row['chat_type'] not in ('group', 'supergroup', 'private')
                or not isinstance(row['provenance'], dict) or row['provenance'].get('identity') != 'confirmed'
                or row['provenance'].get('observer_bot_id') != row['bot_id']):
            raise _stale('binding_changed')
    checked = {}
    for recipient in recipients:
        for part in recipient['parts']:
            file = part['file']
            if file is None:
                continue
            identifier = file['file_id']
            if identifier not in checked:
                try:
                    checked[identifier] = await files.lookup(session, root, file_id=identifier)
                except telegram.TelegramError as exc:
                    if exc.code == 'storage_unavailable':
                        raise
                    raise _stale('file_unavailable') from None
            if checked[identifier] != file or checked[identifier]['state'] != 'available':
                raise _stale('file_unavailable')
    return bot


async def create(session, root, command_key, payload):
    # The same global idempotency lock is acquired before this action.
    bot = (await session.execute(text('SELECT bot_id,display_name,revision FROM telegram_bot_settings FOR SHARE'))).mappings().one()
    record = (await session.execute(text('SELECT revision,snapshot FROM telegram_previews WHERE preview_id=CAST(:id AS uuid) FOR UPDATE'),
        {'id': payload['preview_id']})).mappings().first()
    if record is None:
        raise telegram.TelegramError(404, 'not_found')
    saved = record['snapshot']
    if not saved['recipients']:
        raise telegram.TelegramError(422, 'no_recipients')
    if str(record['revision']) != payload['expected_revision'] or saved['excluded']:
        raise telegram.TelegramError(409, 'snapshot_stale')
    bot = await _validate_snapshot(session, root, saved)
    # Acquire a common, ordered address lock across bots, avoiding AB/BA.
    await lock_addresses(session, {r['telegram_chat_id'] for r in saved['recipients']})
    if await session.scalar(text('''SELECT EXISTS(SELECT 1 FROM telegram_delivery_chat_migrations
        WHERE old_chat_id=ANY(CAST(:chats AS text[])))'''),
        {'chats': [r['telegram_chat_id'] for r in saved['recipients']]}):
        raise _stale('chat_migrated')
    operation_id, revision = str(uuid4()), str(uuid4())
    now_instant = dt.datetime.now(dt.timezone.utc)
    now = now_instant.isoformat()
    recipients = []
    for recipient in saved['recipients']:
        parts = [{**part, 'status': 'pending', 'cancelled': False, 'pause_reason': None,
                  'attempts': [_attempt()], 'decisions': [], 'late_observations': [],
                  'late_conflict': False, 'duplicate_risk': 'none'} for part in recipient['parts']]
        recipients.append({'binding_id': recipient['binding_id'], 'internal_chat_id': recipient['internal_chat_id'],
            'internal_name': recipient['internal_name'], 'telegram_title': recipient['telegram_title'],
            'telegram_chat_id': recipient['telegram_chat_id'], 'bot_id': recipient['bot_id'],
            'state': 'pending', 'pause_reason': None, 'parts': parts})
    snapshot = {'operation_id': operation_id, 'preview_id': payload['preview_id'], 'bot_id': bot['bot_id'],
        'bot_name': bot['display_name'], 'revision': revision, 'created_at': now, 'updated_at': now,
        'delivery_mode': saved['delivery_mode'], 'caption_file_id': saved['caption_file_id'],
        'status': 'pending', 'recipients': recipients}
    await session.execute(text('''INSERT INTO telegram_operations(operation_id,command_key,preview_id,revision,bot_revision,snapshot,created_at,updated_at)
        VALUES (CAST(:id AS uuid),CAST(:key AS uuid),CAST(:preview AS uuid),CAST(:revision AS uuid),:bot_revision,CAST(:snapshot AS jsonb),CAST(:created AS timestamptz),CAST(:created AS timestamptz))'''),
        {'id': operation_id, 'key': command_key, 'preview': payload['preview_id'], 'revision': revision,
         'bot_revision': bot['revision'], 'snapshot': json.dumps(snapshot, ensure_ascii=False), 'created': now_instant})
    for recipient in sorted(recipients, key=lambda r: int(r['telegram_chat_id'])):
        await session.execute(text('''INSERT INTO telegram_delivery_queue(operation_id,binding_id,telegram_chat_id,bot_id)
            VALUES (CAST(:id AS uuid),CAST(:binding AS uuid),:chat,:bot)'''),
            {'id': operation_id, 'binding': recipient['binding_id'], 'chat': recipient['telegram_chat_id'], 'bot': recipient['bot_id']})
    return {'operation_id': operation_id, 'status': 'pending'}


async def get(session_factory, *, operation_id=None, command_key=None):
    field, identifier = ('operation_id', operation_id) if operation_id is not None else ('command_key', command_key)
    if not archive._uuid(identifier):
        raise telegram.TelegramError(422, 'invalid_request')
    async with session_factory() as session:
        await chats.pin_schema(session)
        result = await session.scalar(text(f'SELECT snapshot FROM telegram_operations WHERE {field}=CAST(:id AS uuid)'), {'id': identifier})
        if result is None:
            raise telegram.TelegramError(404, 'operation_not_found')
        return {'operation': result}


def _query(query):
    allowed = {'limit', 'cursor', 'binding_id', 'internal_chat_id', 'bot_id', 'status', 'from', 'to'}
    if set(query) - allowed or any(len(query.getlist(k)) != 1 for k in query):
        raise telegram.TelegramError(422, 'invalid_request')
    limit = query.get('limit', '50')
    if not limit.isascii() or not limit.isdigit() or not 1 <= int(limit) <= 100:
        raise telegram.TelegramError(422, 'invalid_request')
    binding, internal, bot, status = (query.get(k) for k in ('binding_id', 'internal_chat_id', 'bot_id', 'status'))
    if binding is not None and not archive._uuid(binding):
        raise telegram.TelegramError(422, 'invalid_request')
    if internal is not None and (not internal.isascii() or not internal.isdigit() or not roles.valid_id(int(internal))):
        raise telegram.TelegramError(422, 'invalid_request')
    if bot is not None and not (bot.isascii() and bot.isdigit() and not bot.startswith('0') and int(bot) < 2**63):
        raise telegram.TelegramError(422, 'invalid_request')
    if status not in (None, 'pending', 'in_flight', 'completed', 'partial', 'rejected', 'unknown', 'cancelled'):
        raise telegram.TelegramError(422, 'invalid_request')
    start, end = query.get('from'), query.get('to')
    if (start is not None and not archive._instant(start)) or (end is not None and not archive._instant(end)):
        raise telegram.TelegramError(422, 'invalid_request')
    def when(value):
        return dt.datetime.fromisoformat(value.replace('Z', '+00:00')) if value else None
    if start and end and when(start) > when(end):
        raise telegram.TelegramError(422, 'invalid_request')
    return {'limit': int(limit), 'binding_id': binding, 'internal_chat_id': internal, 'bot_id': bot,
            'status': status, 'from': start, 'to': end}


async def list_operations(session_factory, query):
    filters = _query(query)
    after = None
    if query.get('cursor') is not None:
        try:
            value = archive.decode_cursor(query['cursor'])
            if (not isinstance(value, dict) or set(value) != {'filters', 'after'} or value['filters'] != filters
                    or not isinstance(value['after'], list) or len(value['after']) != 2
                    or not archive._instant(value['after'][0]) or not archive._uuid(value['after'][1])):
                raise ValueError()
            after = tuple(value['after'])
        except (ValueError, TypeError, UnicodeError):
            raise telegram.TelegramError(422, 'invalid_cursor') from None
    async with session_factory() as session:
        await chats.pin_schema(session)
        snapshots = (await session.execute(text('SELECT snapshot FROM telegram_operations ORDER BY created_at DESC,operation_id DESC'))).scalars().all()
    selected = []
    for operation in snapshots:
        key = (operation['created_at'], operation['operation_id'])
        if after is not None and key >= after:
            continue
        if filters['bot_id'] is not None and operation['bot_id'] != filters['bot_id']:
            continue
        if filters['status'] is not None and operation['status'] != filters['status']:
            continue
        instant = dt.datetime.fromisoformat(operation['created_at'].replace('Z', '+00:00'))
        if filters['from'] and instant < dt.datetime.fromisoformat(filters['from'].replace('Z', '+00:00')):
            continue
        if filters['to'] and instant > dt.datetime.fromisoformat(filters['to'].replace('Z', '+00:00')):
            continue
        if filters['binding_id'] and not any(r['binding_id'] == filters['binding_id'] for r in operation['recipients']):
            continue
        if filters['internal_chat_id'] and not any(r['internal_chat_id'] == int(filters['internal_chat_id']) for r in operation['recipients']):
            continue
        selected.append(operation)
    page = selected[:filters['limit']]
    cursor = None
    if len(selected) > filters['limit']:
        cursor = base64.urlsafe_b64encode(archive._canonical({'filters': filters, 'after': [page[-1]['created_at'], page[-1]['operation_id']]})).decode().rstrip('=')
    return {'items': [{'operation_id': op['operation_id'], 'created_at': op['created_at'], 'status': op['status'],
        'recipient_count': len(op['recipients']), 'bot_id': op['bot_id'], 'bot_name': op['bot_name'],
        'recipients': [{k: row[k] for k in ('binding_id', 'internal_chat_id', 'internal_name', 'telegram_title', 'telegram_chat_id')}
                       for row in op['recipients']]} for op in page], 'next_cursor': cursor}


def valid_resolve(payload):
    expected = {'action', 'part_id', 'binding_id', 'resolution', 'attempt_id', 'observation_ids', 'reason', 'expected_revision'}
    if set(payload) != expected or not roles._reason(payload['reason']) or not roles._revision(payload['expected_revision']):
        return False
    action, part, binding, attempt, resolution, observations = (payload[k] for k in ('action', 'part_id', 'binding_id', 'attempt_id', 'resolution', 'observation_ids'))
    if not isinstance(observations, list) or not all(archive._uuid(v) for v in observations) or len(set(observations)) != len(observations):
        return False
    if action == 'cancel_remaining':
        return part is None and (binding is None or archive._uuid(binding)) and attempt is None and resolution is None and not observations
    if not archive._uuid(part) or binding is not None:
        return False
    if action in ('confirm_sent', 'confirm_rejected'):
        return archive._uuid(attempt) and resolution is None and not observations
    if action == 'resolve_late_conflict':
        return archive._uuid(attempt) and resolution in ('confirm_sent', 'confirm_rejected') and bool(observations)
    if action in ('retry_rejected', 'acknowledge_duplicate'):
        return attempt is None and resolution is None and not observations
    return False


def _effective_attempt(part, attempt):
    if attempt['state'] != 'unknown':
        return attempt['state']
    relevant = [d for d in part['decisions'] if d['attempt_id'] == attempt['attempt_id']
                and d['action'] in ('confirm_sent', 'confirm_rejected', 'resolve_late_conflict')]
    if not relevant:
        return 'unknown'
    decision = relevant[-1]
    result = decision['resolution'] if decision['action'] == 'resolve_late_conflict' else decision['action']
    return 'accepted' if result == 'confirm_sent' else 'rejected'


def _refresh_part(part):
    attempts = [a for a in part['attempts'] if not a['cancelled']]
    states = [_effective_attempt(part, a) for a in attempts]
    part['late_conflict'] = any(a['late_conflict'] for a in attempts)
    if part['late_conflict'] or 'unknown' in states or part['duplicate_risk'] == 'unresolved':
        part['status'] = 'unknown'
    elif 'in_flight' in states:
        part['status'] = 'in_flight'
    elif 'accepted' in states:
        part['status'] = 'accepted'
    else:
        part['status'] = states[-1] if states else 'rejected'
    return part['status']


def _aggregate(operation):
    for recipient in operation['recipients']:
        parts = recipient['parts']
        states = [_refresh_part(part) for part in parts if not part['cancelled']]
        if 'unknown' in states:
            state = 'unknown'
        elif 'in_flight' in states:
            state = 'in_flight'
        elif states and all(s == 'accepted' for s in states) and len(states) == len(parts):
            state = 'completed'
        elif 'accepted' in states:
            state = 'partial'
        elif not states:
            state = 'cancelled'
        elif 'pending' in states:
            state = 'pending'
        else:
            state = 'rejected'
        recipient['state'] = state
        recipient['pause_reason'] = next((p['pause_reason'] for p in parts if not p['cancelled'] and p['pause_reason']), None)
    states = [r['state'] for r in operation['recipients']]
    if 'unknown' in states:
        operation['status'] = 'unknown'
    elif 'in_flight' in states:
        operation['status'] = 'in_flight'
    elif all(s == 'completed' for s in states):
        operation['status'] = 'completed'
    elif 'partial' in states or ('completed' in states and any(s != 'completed' for s in states)):
        operation['status'] = 'partial'
    elif all(s == 'cancelled' for s in states):
        operation['status'] = 'cancelled'
    elif 'pending' in states:
        operation['status'] = 'pending'
    else:
        operation['status'] = 'rejected'


async def resolve(session, root, operation_id, payload, actor_id):
    if not archive._uuid(operation_id) or not valid_resolve(payload):
        raise telegram.TelegramError(422, 'invalid_request')
    await session.execute(text('SELECT singleton FROM telegram_bot_settings FOR SHARE'))
    existing = await session.scalar(text('SELECT snapshot FROM telegram_operations WHERE operation_id=CAST(:id AS uuid)'), {'id': operation_id})
    if existing is None:
        raise telegram.TelegramError(404, 'operation_not_found')
    if payload['action'] == 'retry_rejected':
        prior = (await session.execute(text('''SELECT p.snapshot FROM telegram_operations o
            JOIN telegram_previews p ON p.preview_id=o.preview_id WHERE o.operation_id=CAST(:id AS uuid)'''),
            {'id': operation_id})).scalar_one_or_none()
        if prior is None:
            raise telegram.TelegramError(404, 'operation_not_found')
        selected = [r['binding_id'] for r in existing['recipients'] if any(p['part_id'] == payload['part_id'] for p in r['parts'])]
        if len(selected) != 1:
            raise telegram.TelegramError(404, 'not_found')
        prior = {**prior, 'recipients': [r for r in prior['recipients'] if r['binding_id'] == selected[0]]}
        await _validate_snapshot(session, root, prior)
    await lock_addresses(session, {r['telegram_chat_id'] for r in existing['recipients']})
    if payload['action'] == 'retry_rejected':
        retry_address = next(r['telegram_chat_id'] for r in existing['recipients']
                             if any(p['part_id'] == payload['part_id'] for p in r['parts']))
        if await session.scalar(text('SELECT EXISTS(SELECT 1 FROM telegram_delivery_chat_migrations WHERE old_chat_id=:chat)'),
                                {'chat': retry_address}):
            raise _stale('chat_migrated')
    row = (await session.execute(text('SELECT revision,snapshot FROM telegram_operations WHERE operation_id=CAST(:id AS uuid) FOR UPDATE'),
        {'id': operation_id})).mappings().first()
    if row is None:
        raise telegram.TelegramError(404, 'operation_not_found')
    if str(row['revision']) != payload['expected_revision']:
        raise telegram.TelegramError(409, 'revision_conflict')
    operation = row['snapshot']
    action = payload['action']
    stamp = dt.datetime.now(dt.timezone.utc).isoformat()
    decision = {'decision_id': str(uuid4()), 'action': action, 'resolution': payload['resolution'],
        'attempt_id': payload['attempt_id'], 'observation_ids': payload['observation_ids'],
        'reason': payload['reason'], 'actor_id': actor_id, 'at': stamp}
    targets = [(r, p) for r in operation['recipients'] for p in r['parts']
               if (payload['binding_id'] is None or r['binding_id'] == payload['binding_id'])
               and (payload['part_id'] is None or p['part_id'] == payload['part_id'])]
    if not targets:
        raise telegram.TelegramError(404, 'not_found')
    if action == 'cancel_remaining':
        changed = False
        for recipient, part in targets:
            current = _refresh_part(part)
            if not part['cancelled'] and current in ('pending', 'rejected'):
                part['cancelled'] = True
                if part['attempts'][-1]['state'] == 'pending':
                    part['attempts'][-1]['cancelled'] = True
                part['decisions'].append(decision)
                changed = True
        if not changed:
            raise telegram.TelegramError(409, 'operation_blocked')
    else:
        _, part = targets[0]
        accepted_before = sum(_effective_attempt(part, a) == 'accepted' for a in part['attempts'] if not a['cancelled'])
        attempt = next((a for a in part['attempts'] if a['attempt_id'] == payload['attempt_id']), None)
        if action in ('confirm_sent', 'confirm_rejected'):
            if not attempt or attempt['state'] != 'unknown' or _effective_attempt(part, attempt) != 'unknown':
                raise telegram.TelegramError(409, 'operation_blocked')
            part['decisions'].append(decision)
            expected_result = 'accepted' if action == 'confirm_sent' else 'rejected'
            conflicts = [o['observation_id'] for o in part['late_observations']
                         if o['attempt_id'] == attempt['attempt_id'] and o['result'] != expected_result]
            if conflicts:
                attempt['late_conflict'] = True
                attempt['conflict_observation_ids'] = conflicts
            if action == 'confirm_sent':
                for other in part['attempts']:
                    if other['state'] == 'pending':
                        other['cancelled'] = True
        elif action == 'resolve_late_conflict':
            if not attempt or not attempt['late_conflict']:
                raise telegram.TelegramError(409, 'operation_blocked')
            if set(attempt['conflict_observation_ids']) != set(payload['observation_ids']):
                raise telegram.TelegramError(409, 'revision_conflict')
            if payload['resolution'] == 'confirm_sent' and any(a['state'] == 'in_flight' for a in part['attempts'] if not a['cancelled']):
                raise telegram.TelegramError(409, 'operation_blocked')
            attempt['late_conflict'] = False
            attempt['conflict_observation_ids'] = []
            part['decisions'].append(decision)
            if payload['resolution'] == 'confirm_sent':
                for other in part['attempts']:
                    if other['state'] == 'pending':
                        other['cancelled'] = True
        elif action == 'retry_rejected':
            if part['cancelled'] or _refresh_part(part) != 'rejected':
                raise telegram.TelegramError(409, 'operation_blocked')
            part['decisions'].append(decision)
            part['attempts'].append(_attempt())
            part['pause_reason'] = None
        elif action == 'acknowledge_duplicate':
            if (part['duplicate_risk'] != 'unresolved' or any(a['late_conflict'] or _effective_attempt(part, a) in ('unknown', 'in_flight', 'pending')
                    for a in part['attempts'] if not a['cancelled'])):
                raise telegram.TelegramError(409, 'operation_blocked')
            part['decisions'].append(decision)
            part['duplicate_risk'] = 'acknowledged'
        accepted_after = sum(_effective_attempt(part, a) == 'accepted' for a in part['attempts'] if not a['cancelled'])
        if accepted_after >= 2 and accepted_after > accepted_before:
            part['duplicate_risk'] = 'unresolved'
    for _, part in targets:
        accepted = sum(_effective_attempt(part, a) == 'accepted' for a in part['attempts'] if not a['cancelled'])
        if accepted >= 2 and part['duplicate_risk'] == 'none':
            part['duplicate_risk'] = 'unresolved'
        if _refresh_part(part) in ('accepted', 'rejected'):
            part['pause_reason'] = None
    _aggregate(operation)
    operation['revision'], operation['updated_at'] = str(uuid4()), stamp
    await session.execute(text('''UPDATE telegram_operations SET revision=CAST(:revision AS uuid),updated_at=now(),snapshot=CAST(:snapshot AS jsonb)
        WHERE operation_id=CAST(:id AS uuid)'''), {'revision': operation['revision'], 'snapshot': json.dumps(operation, ensure_ascii=False), 'id': operation_id})
    return {'operation': operation}


def valid_migration_chat_id(value):
    import re
    return (isinstance(value, str) and re.fullmatch(r'-?[1-9][0-9]{0,18}', value) is not None
            and -(2**63) <= int(value) < 2**63)


def valid_migration_review(payload):
    return (set(payload) == {'expected_revision', 'reason'} and roles._reason(payload['reason'])
            and isinstance(payload['expected_revision'], str) and len(payload['expected_revision']) == 64
            and all(ch in '0123456789abcdef' for ch in payload['expected_revision']))


async def _migration_review_locked(session, chat_id):
    """Read a graph component under its transaction-scoped graph/address locks."""
    import hashlib
    related, conflict = await lock_addresses(session, {chat_id})
    edges = (await session.execute(text('''SELECT old_chat_id,new_chat_id,conflict,operation_id,attempt_id,observed_at
        FROM telegram_delivery_chat_migrations WHERE old_chat_id=ANY(CAST(:chats AS text[]))
        ORDER BY old_chat_id,new_chat_id'''), {'chats': list(related)})).mappings().all()
    if not edges:
        raise telegram.TelegramError(404, 'not_found')
    queue = (await session.execute(text('''SELECT q.queue_id,q.binding_id,q.telegram_chat_id,o.operation_id,o.snapshot
        FROM telegram_delivery_queue q JOIN telegram_operations o ON o.operation_id=q.operation_id
        WHERE q.telegram_chat_id=ANY(CAST(:chats AS text[])) ORDER BY q.queue_id'''),
        {'chats': list(related)})).mappings().all()
    attempts = []
    snapshots = {}
    for row in queue:
        op = row['snapshot']
        snapshots[str(row['operation_id'])] = op
        recipient = next(r for r in op['recipients'] if r['binding_id'] == str(row['binding_id']))
        for part in recipient['parts']:
            for attempt in part['attempts']:
                attempts.append({'operation_id': str(row['operation_id']), 'part_id': part['part_id'],
                    'attempt_id': attempt['attempt_id'], 'state': _effective_attempt(part, attempt),
                    'cancelled': attempt['cancelled'], 'late_conflict': attempt['late_conflict'],
                    'duplicate_risk': part['duplicate_risk']})
    addresses = sorted(related, key=int)
    history = (await session.execute(text('''SELECT id,actor_id,reason,at FROM telegram_delivery_migration_reviews
        WHERE addresses ?| CAST(:addresses AS text[]) ORDER BY id'''), {'addresses': addresses})).mappings().all()
    decisions = [{'id': str(row['id']), 'actor_id': row['actor_id'], 'reason': row['reason'],
                  'at': row['at'].isoformat()} for row in history]
    edge_facts = [{'old': e['old_chat_id'], 'new': e['new_chat_id'], 'conflict': e['conflict'],
        'operation': str(e['operation_id']), 'attempt': str(e['attempt_id']), 'at': e['observed_at'].isoformat()} for e in edges]
    # Full immutable facts and revisions prevent ABA and detect even newly added
    # observations that do not change the effective state.
    revision = hashlib.sha256(json.dumps({'addresses': addresses, 'edges': edge_facts, 'snapshots': snapshots,
        'attempts': attempts}, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')).hexdigest()
    return {'chat_ids': addresses, 'attempts': attempts, 'decisions': decisions, 'revision': revision, 'conflict': conflict}, snapshots


async def get_migration_review(session_factory, chat_id):
    if not valid_migration_chat_id(chat_id):
        raise telegram.TelegramError(422, 'invalid_request')
    async with session_factory.begin() as session:
        await chats.pin_schema(session)
        review, _ = await _migration_review_locked(session, chat_id)
        return review


async def confirm_migration_review(session, chat_id, payload, actor_id):
    if not valid_migration_chat_id(chat_id) or not valid_migration_review(payload):
        raise telegram.TelegramError(422, 'invalid_request')
    review, snapshots = await _migration_review_locked(session, chat_id)
    if review['revision'] != payload['expected_revision']:
        raise telegram.TelegramError(409, 'revision_conflict')
    if not review['conflict'] or any(not a['cancelled'] and (a['state'] in ('unknown', 'in_flight')
            or a['late_conflict'] or a['duplicate_risk'] == 'unresolved') for a in review['attempts']):
        raise telegram.TelegramError(409, 'operation_blocked')
    await session.execute(text('''INSERT INTO telegram_delivery_migration_reviews(actor_id,reason,expected_revision,addresses,attempts)
        VALUES (:actor,:reason,:revision,CAST(:addresses AS jsonb),CAST(:attempts AS jsonb))'''),
        {'actor': actor_id, 'reason': payload['reason'], 'revision': review['revision'],
         'addresses': json.dumps(review['chat_ids']), 'attempts': json.dumps(review['attempts'])})
    await session.execute(text('''UPDATE telegram_delivery_chat_migrations SET conflict=FALSE
        WHERE old_chat_id=ANY(CAST(:chats AS text[]))'''), {'chats': review['chat_ids']})
    old_addresses = set((await session.execute(text('''SELECT old_chat_id FROM telegram_delivery_chat_migrations
        WHERE old_chat_id=ANY(CAST(:chats AS text[]))'''), {'chats': review['chat_ids']})).scalars().all())
    for identifier in sorted(snapshots):
        operation = snapshots[identifier]
        changed = False
        for recipient in operation['recipients']:
            if recipient['telegram_chat_id'] not in review['chat_ids']:
                continue
            for part in recipient['parts']:
                if part['pause_reason'] == 'chat_migrated' and recipient['telegram_chat_id'] not in old_addresses:
                    part['pause_reason'] = None
                    changed = True
        if changed:
            _aggregate(operation)
            operation['revision'] = str(uuid4())
            operation['updated_at'] = dt.datetime.now(dt.timezone.utc).isoformat()
            await session.execute(text('''UPDATE telegram_operations SET revision=CAST(:revision AS uuid),updated_at=now(),snapshot=CAST(:snapshot AS jsonb)
                WHERE operation_id=CAST(:id AS uuid)'''), {'id': identifier, 'revision': operation['revision'],
                    'snapshot': json.dumps(operation, ensure_ascii=False)})
    result, _ = await _migration_review_locked(session, chat_id)
    return result
