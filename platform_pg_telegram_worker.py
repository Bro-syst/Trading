"""Fenced delivery worker. Transport is injected; it is never started by the API."""
import asyncio
import datetime as dt
import json
import re
from uuid import uuid4

from sqlalchemy import text

import platform_pg_chats as chats
import platform_pg_telegram as telegram
import platform_pg_telegram_archive as archive
import platform_pg_telegram_files as files
import platform_pg_telegram_incoming as incoming
import platform_pg_telegram_operations as operations

LOCK_A = 5526087
LOCK_B = 5523276


def _now():
    return dt.datetime.now(dt.timezone.utc).isoformat()


def _queue_finished(recipient):
    # A partially delivered set can still be terminal after its remainder is
    # explicitly cancelled; its public aggregate remains partial.
    return all(part['cancelled'] or operations._refresh_part(part) == 'accepted'
               for part in recipient['parts'])


def classify(response):
    """Classify only a trusted, direct Bot API response; everything else is unknown."""
    if not isinstance(response, dict) or response.get('trusted') is not True or not isinstance(response.get('body'), dict):
        return {'state': 'unknown', 'reason_code': 'network_ambiguous'}
    body = response['body']
    if body.get('ok') is True and isinstance(body.get('result'), dict):
        ident = body['result'].get('message_id')
        if type(ident) is int and 0 < ident < 2**63:
            return {'state': 'accepted', 'telegram_message_id': str(ident)}
        if type(ident) is int and ident == 0:
            return {'state': 'unknown', 'reason_code': 'telegram_message_id_zero', 'telegram_message_id_zero': True}
        return {'state': 'unknown', 'reason_code': 'network_ambiguous'}
    if body.get('ok') is False and type(body.get('error_code')) is int and 400 <= body['error_code'] <= 599:
        # A server error does not prove that Telegram did not process the request.
        if body['error_code'] >= 500:
            return {'state': 'unknown', 'reason_code': 'network_ambiguous'}
        if body['error_code'] == 429:
            parameters = body.get('parameters')
            delay = parameters.get('retry_after') if isinstance(parameters, dict) else None
            return {'state': 'rejected', 'reason_code': 'rate_limited',
                    'retry_after_seconds': delay if type(delay) is int and delay > 0 else None}
        parameters = body.get('parameters')
        migrated = parameters.get('migrate_to_chat_id') if isinstance(parameters, dict) else None
        if type(migrated) is int and -(2**63) <= migrated < 2**63 and migrated != 0:
            return {'state': 'rejected', 'reason_code': 'telegram_rejected', 'migrated_to': str(migrated)}
        return {'state': 'rejected', 'reason_code': 'telegram_rejected'}
    return {'state': 'unknown', 'reason_code': 'network_ambiguous'}


async def _mark_migration_conflict(session, related, *, skip_operation=None):
    identifiers = (await session.execute(text('''SELECT DISTINCT operation_id FROM telegram_delivery_queue
        WHERE telegram_chat_id=ANY(CAST(:chats AS text[])) ORDER BY operation_id'''), {'chats': list(related)})).scalars().all()
    for identifier in identifiers:
        if str(identifier) == skip_operation:
            continue
        operation = await session.scalar(text('SELECT snapshot FROM telegram_operations WHERE operation_id=CAST(:id AS uuid) FOR UPDATE'), {'id': str(identifier)})
        changed = False
        for recipient in operation['recipients']:
            if recipient['telegram_chat_id'] not in related:
                continue
            for part in recipient['parts']:
                if not part['cancelled'] and operations._refresh_part(part) != 'accepted':
                    part['pause_reason'] = 'chat_migrated'
                    changed = True
        if changed:
            operations._aggregate(operation)
            operation['revision'], operation['updated_at'] = str(uuid4()), _now()
            await session.execute(text('UPDATE telegram_operations SET revision=CAST(:revision AS uuid),updated_at=now(),snapshot=CAST(:snapshot AS jsonb) WHERE operation_id=CAST(:id AS uuid)'),
                {'revision': operation['revision'], 'snapshot': json.dumps(operation, ensure_ascii=False), 'id': str(identifier)})


class Worker:
    def __init__(self, engine, root, transport):
        self.engine, self.root, self.transport = engine, root, transport
        self.connection, self.owner, self.generation = None, str(uuid4()), None
        self.active = False
        self.busy = 0
        self._db_lock = asyncio.Lock()
        self._reservations = {}

    async def start(self):
        connection = await self.engine.connect()
        try:
            await chats.pin_schema(connection)
            acquired = await connection.scalar(text('SELECT pg_try_advisory_lock(:a,:b)'), {'a': LOCK_A, 'b': LOCK_B})
            if not acquired:
                await connection.rollback()
                await connection.close()
                return False
            control = (await connection.execute(text('SELECT * FROM telegram_delivery_control FOR UPDATE'))).mappings().one()
            if control['state'] == 'running':
                await connection.execute(text("UPDATE telegram_delivery_control SET state='quarantine',owner_unconfirmed=TRUE"))
                await connection.commit()
                await connection.execute(text('SELECT pg_advisory_unlock(:a,:b)'), {'a': LOCK_A, 'b': LOCK_B})
                await connection.commit()
                await connection.close()
                return False
            if (control['state'] != 'ready' or control['restore_review'] or control['owner_unconfirmed']
                    or control['history_incomplete']):
                await connection.rollback()
                await connection.execute(text('SELECT pg_advisory_unlock(:a,:b)'), {'a': LOCK_A, 'b': LOCK_B})
                await connection.commit()
                await connection.close()
                return False
            self.generation = control['generation'] + 1
            await connection.execute(text("""UPDATE telegram_delivery_control SET state='running',owner=CAST(:owner AS uuid),
                owner_pid=pg_backend_pid(),generation=:generation"""), {'owner': self.owner, 'generation': self.generation})
            await connection.commit()
            self.connection, self.active = connection, True
            return True
        except BaseException:
            await connection.invalidate()
            await connection.close()
            raise

    async def _owner(self, connection):
        row = (await connection.execute(text('SELECT * FROM telegram_delivery_control FOR UPDATE'))).mappings().one()
        if row['state'] != 'running' or str(row['owner']) != self.owner or row['generation'] != self.generation or row['owner_pid'] != await connection.scalar(text('SELECT pg_backend_pid()')):
            raise telegram.TelegramError(409, 'operation_blocked')

    async def stop(self):
        if not self.connection:
            return
        if self.busy:
            raise telegram.TelegramError(409, 'operation_blocked')
        connection = self.connection
        self.active = False
        try:
            await chats.pin_schema(connection)
            await self._owner(connection)
            rows = (await connection.execute(text('SELECT snapshot FROM telegram_operations'))).scalars().all()
            if any(a['state'] == 'in_flight' for op in rows for r in op['recipients'] for p in r['parts'] for a in p['attempts']):
                raise telegram.TelegramError(409, 'operation_blocked')
            await connection.execute(text("UPDATE telegram_delivery_control SET state='ready',owner=NULL,owner_pid=NULL"))
            await connection.commit()
            await connection.execute(text('SELECT pg_advisory_unlock(:a,:b)'), {'a': LOCK_A, 'b': LOCK_B})
            await connection.commit()
        except BaseException:
            await connection.invalidate()
            raise
        finally:
            await connection.close()
            self.connection = None

    async def _pick(self):
        connection = self.connection
        await chats.pin_schema(connection)
        await self._owner(connection)
        if not await connection.scalar(text('SELECT next_at<=clock_timestamp() FROM telegram_delivery_rate')):
            return None
        rows = (await connection.execute(text('''SELECT q.queue_id,q.telegram_chat_id,q.binding_id,o.operation_id,o.snapshot
            FROM telegram_delivery_queue q JOIN telegram_operations o ON o.operation_id=q.operation_id ORDER BY q.queue_id'''))).mappings().all()
        edges = (await connection.execute(text('SELECT old_chat_id,new_chat_id,conflict FROM telegram_delivery_chat_migrations'))).mappings().all()
        seen = set()
        now = dt.datetime.now(dt.timezone.utc)
        for row in rows:
            recipient = next(r for r in row['snapshot']['recipients'] if r['binding_id'] == str(row['binding_id']))
            if _queue_finished(recipient):
                continue
            related = operations.component(edges, {row['telegram_chat_id']})
            if any(related & held for held in self._reservations.values()):
                continue
            barrier = min(related, key=int)
            if barrier in seen:
                continue
            seen.add(barrier)
            if any(edge['old_chat_id'] == row['telegram_chat_id'] for edge in edges):
                continue
            if any(edge['conflict'] and edge['old_chat_id'] in related for edge in edges):
                continue
            available = await connection.scalar(text('SELECT bool_and(next_at<=clock_timestamp()) FROM telegram_delivery_chat_rate WHERE telegram_chat_id=ANY(CAST(:chats AS text[]))'), {'chats': list(related)})
            if available is False:
                continue
            for part in recipient['parts']:
                status = operations._refresh_part(part)
                if part['cancelled'] or status == 'accepted':
                    continue
                # A persisted pause is a manual barrier. Only a verified 429
                # with its deadline may advance without an operator decision.
                if part['pause_reason'] and not (part['pause_reason'] == 'rate_limit' and status == 'rejected'):
                    break
                if status == 'pending':
                    return {'operation_id': str(row['operation_id']), 'binding_id': str(row['binding_id']),
                            'part_id': part['part_id'], 'revision': row['snapshot']['revision'], 'chat_id': row['telegram_chat_id'], 'queue_id': row['queue_id'],
                            'token': await connection.scalar(text('SELECT token FROM telegram_bot_settings')), 'component': related}
                if status == 'rejected':
                    last = part['attempts'][-1]
                    next_at = last.get('next_attempt_at')
                    if last.get('reason_code') == 'rate_limited' and next_at and dt.datetime.fromisoformat(next_at) <= now:
                        return {'operation_id': str(row['operation_id']), 'binding_id': str(row['binding_id']),
                                'part_id': part['part_id'], 'revision': row['snapshot']['revision'], 'chat_id': row['telegram_chat_id'], 'queue_id': row['queue_id'], 'auto_retry': True,
                                'token': await connection.scalar(text('SELECT token FROM telegram_bot_settings')), 'component': related}
                break
        return None

    async def _pause(self, candidate, reason):
        conn = self.connection
        await chats.pin_schema(conn)
        await self._owner(conn)
        await operations.lock_addresses(conn, {candidate['chat_id']})
        operation = await conn.scalar(text('SELECT snapshot FROM telegram_operations WHERE operation_id=CAST(:id AS uuid) FOR UPDATE'), {'id': candidate['operation_id']})
        if operation and operation['revision'] == candidate['revision']:
            recipient = next(r for r in operation['recipients'] if r['binding_id'] == candidate['binding_id'])
            part = next(p for p in recipient['parts'] if p['part_id'] == candidate['part_id'])
            if part['pause_reason'] != reason or recipient['pause_reason'] != reason:
                part['pause_reason'] = recipient['pause_reason'] = reason
                operation['revision'], operation['updated_at'] = str(uuid4()), _now()
                await conn.execute(text('UPDATE telegram_operations SET revision=CAST(:revision AS uuid),updated_at=now(),snapshot=CAST(:snapshot AS jsonb) WHERE operation_id=CAST(:id AS uuid)'),
                    {'revision': operation['revision'], 'snapshot': json.dumps(operation, ensure_ascii=False), 'id': candidate['operation_id']})
        await conn.commit()

    async def run_once(self):
        if not self.active or not self.connection:
            raise telegram.TelegramError(409, 'operation_blocked')
        self.busy += 1
        await self._db_lock.acquire()
        locked = True
        conn = self.connection
        result = None
        attempt = None
        reservation = None
        try:
            if not self.active or conn is None:
                raise telegram.TelegramError(409, 'operation_blocked')
            candidate = await self._pick()
            await conn.commit()
            if candidate is None:
                return False
            reservation = str(uuid4())
            self._reservations[reservation] = candidate['component']
            self._db_lock.release()
            locked = False
            try:
                allowed = await self.transport.check(candidate['token'], candidate['chat_id'])
            except Exception:
                allowed = False
            finally:
                await self._db_lock.acquire()
                locked = True
            if not self.active:
                raise telegram.TelegramError(409, 'operation_blocked')
            if allowed is not True:
                await self._pause(candidate, 'manual_review')
                return False
            await chats.pin_schema(conn)
            await self._owner(conn)
            await conn.execute(text('SELECT singleton FROM telegram_bot_settings FOR SHARE'))
            saved = await conn.scalar(text('''SELECT p.snapshot FROM telegram_operations o JOIN telegram_previews p ON p.preview_id=o.preview_id
                WHERE o.operation_id=CAST(:id AS uuid)'''), {'id': candidate['operation_id']})
            original = dict(saved)
            original['recipients'] = [r for r in saved['recipients'] if r['binding_id'] == candidate['binding_id']]
            try:
                await operations._validate_snapshot(conn, self.root, original)
            except telegram.TelegramError as exc:
                await conn.rollback()
                await self._pause(candidate, getattr(exc, 'pause_reason', 'file_unavailable'))
                return False
            related, conflict = await operations.lock_addresses(conn, {candidate['chat_id']})
            old_address = await conn.scalar(text('SELECT EXISTS(SELECT 1 FROM telegram_delivery_chat_migrations WHERE old_chat_id=:chat)'),
                {'chat': candidate['chat_id']})
            if conflict or old_address:
                await conn.rollback()
                await self._pause(candidate, 'chat_migrated')
                return False
            if any(related & held for identifier, held in self._reservations.items() if identifier != reservation):
                await conn.rollback()
                return False
            self._reservations[reservation] = related
            if not await conn.scalar(text('SELECT next_at<=clock_timestamp() FROM telegram_delivery_rate FOR UPDATE')):
                await conn.rollback()
                return False
            eligible = await conn.scalar(text('SELECT bool_and(next_at<=clock_timestamp()) FROM telegram_delivery_chat_rate WHERE telegram_chat_id=ANY(CAST(:chats AS text[]))'), {'chats': list(related)})
            if eligible is False:
                await conn.rollback()
                return False
            older = (await conn.execute(text('''SELECT q.binding_id,o.snapshot FROM telegram_delivery_queue q
                JOIN telegram_operations o ON o.operation_id=q.operation_id
                WHERE q.telegram_chat_id=ANY(CAST(:chats AS text[])) AND q.queue_id<:queue ORDER BY q.queue_id'''),
                {'chats': list(related), 'queue': candidate['queue_id']})).mappings().all()
            if any(not _queue_finished(next(r for r in prior['snapshot']['recipients'] if r['binding_id'] == str(prior['binding_id']))) for prior in older):
                await conn.rollback()
                return False
            row = (await conn.execute(text('SELECT snapshot FROM telegram_operations WHERE operation_id=CAST(:id AS uuid) FOR UPDATE'),
                {'id': candidate['operation_id']})).mappings().one()
            operation = row['snapshot']
            if operation['revision'] != candidate['revision']:
                await conn.rollback()
                return False
            recipient = next(r for r in operation['recipients'] if r['binding_id'] == candidate['binding_id'])
            part = next(p for p in recipient['parts'] if p['part_id'] == candidate['part_id'])
            if part['pause_reason'] and not (candidate.get('auto_retry') and part['pause_reason'] == 'rate_limit'):
                await conn.rollback()
                return False
            part['pause_reason'] = recipient['pause_reason'] = None
            if candidate.get('auto_retry'):
                part['attempts'].append(operations._attempt())
                part['pause_reason'] = None
            attempt = part['attempts'][-1]
            if part['cancelled'] or attempt['state'] != 'pending' or attempt['cancelled']:
                await conn.rollback()
                return False
            attempt['state'], attempt['started_at'] = 'in_flight', _now()
            await conn.execute(text("UPDATE telegram_delivery_rate SET next_at=clock_timestamp()+interval '1 second'/30"))
            await conn.execute(text("""INSERT INTO telegram_delivery_chat_rate(telegram_chat_id,next_at)
                VALUES (:chat,clock_timestamp()+interval '1 second') ON CONFLICT(telegram_chat_id)
                DO UPDATE SET next_at=EXCLUDED.next_at"""), {'chat': candidate['chat_id']})
            operations._aggregate(operation)
            operation['revision'], operation['updated_at'] = str(uuid4()), _now()
            token = await conn.scalar(text('SELECT token FROM telegram_bot_settings'))
            await conn.execute(text('UPDATE telegram_operations SET revision=CAST(:revision AS uuid),updated_at=now(),snapshot=CAST(:snapshot AS jsonb) WHERE operation_id=CAST(:id AS uuid)'),
                {'revision': operation['revision'], 'snapshot': json.dumps(operation, ensure_ascii=False), 'id': candidate['operation_id']})
            await conn.commit()
            try:
                attachment = None
                if part['file'] is not None:
                    await chats.pin_schema(conn)
                    await self._owner(conn)
                    row = (await conn.execute(text('SELECT * FROM telegram_notification_files WHERE file_id=CAST(:id AS uuid)'),
                        {'id': part['file']['file_id']})).mappings().one_or_none()
                    if row is None or row['sha256'] != part['file']['sha256'] or row['size_bytes'] != part['file']['size_bytes']:
                        raise FileNotFoundError('snapshot unavailable')
                    root_fd = files._open_root(self.root)
                    try:
                        state = {'path': row['path'], 'sha256': row['sha256'], 'expected_size': row['size_bytes']}
                        file_state, size, copy = await asyncio.to_thread(incoming._file_data, root_fd, state, copy=True)
                        if file_state != 'saved' or size != row['size_bytes']:
                            raise FileNotFoundError('snapshot unavailable')
                        try:
                            attachment = await asyncio.to_thread(copy.read)
                        finally:
                            copy.close()
                    finally:
                        import os
                        os.close(root_fd)
                    await conn.commit()
            except (FileNotFoundError, OSError, archive.ArchiveError, telegram.TelegramError):
                result = {'state': 'pending', 'reason_code': None, 'pause_reason': 'file_unavailable'}
            else:
                self._db_lock.release()
                locked = False
                try:
                    response = await self.transport.send(token, candidate['chat_id'], part, attachment)
                    result = classify(response)
                except Exception:
                    result = {'state': 'unknown', 'reason_code': 'network_ambiguous'}
                finally:
                    await self._db_lock.acquire()
                    locked = True
            await chats.pin_schema(conn)
            await self._owner(conn)
            migrated_to = result.get('migrated_to')
            addresses = {candidate['chat_id']}
            if migrated_to is not None:
                addresses.add(migrated_to)
            related, _ = await operations.lock_addresses(conn, addresses)
            if migrated_to is not None and migrated_to != candidate['chat_id']:
                linked = (await conn.execute(text('''SELECT q.binding_id,o.snapshot FROM telegram_delivery_queue q
                    JOIN telegram_operations o ON o.operation_id=q.operation_id
                    WHERE q.telegram_chat_id=ANY(CAST(:chats AS text[]))'''), {'chats': list(related)})).mappings().all()
                in_flight = any(a['state'] == 'in_flight' and a['attempt_id'] != attempt['attempt_id']
                    for other in linked for recipient in other['snapshot']['recipients']
                    if recipient['binding_id'] == str(other['binding_id']) for p in recipient['parts'] for a in p['attempts'])
                reviewed = await conn.scalar(text('''SELECT EXISTS(SELECT 1 FROM telegram_delivery_migration_reviews
                    WHERE addresses ?| CAST(:addresses AS text[]))'''), {'addresses': list(related)})
                in_flight = in_flight or reviewed
                await conn.execute(text('''INSERT INTO telegram_delivery_chat_migrations(old_chat_id,new_chat_id,conflict,operation_id,attempt_id)
                    VALUES (:old,:new,:conflict,CAST(:operation AS uuid),CAST(:attempt AS uuid))
                    ON CONFLICT(old_chat_id,new_chat_id) DO UPDATE SET conflict=telegram_delivery_chat_migrations.conflict OR EXCLUDED.conflict'''),
                    {'old': candidate['chat_id'], 'new': migrated_to, 'conflict': in_flight,
                     'operation': candidate['operation_id'], 'attempt': attempt['attempt_id']})
                if in_flight:
                    await _mark_migration_conflict(conn, related)
            current = (await conn.execute(text('SELECT snapshot FROM telegram_operations WHERE operation_id=CAST(:id AS uuid) FOR UPDATE'),
                {'id': candidate['operation_id']})).scalar_one()
            target = next(p for r in current['recipients'] if r['binding_id'] == candidate['binding_id'] for p in r['parts'] if p['part_id'] == candidate['part_id'])
            target_attempt = next(a for a in target['attempts'] if a['attempt_id'] == attempt['attempt_id'])
            if target_attempt['state'] != 'in_flight':
                raise telegram.TelegramError(409, 'operation_blocked')
            pause = result.pop('pause_reason', None)
            target_attempt.update({k: v for k, v in result.items() if k != 'migrated_to'})
            target_attempt['completed_at'] = None if result['state'] == 'pending' else _now()
            if pause:
                target['pause_reason'] = pause
                next(r for r in current['recipients'] if r['binding_id'] == candidate['binding_id'])['pause_reason'] = pause
            if migrated_to is not None and migrated_to != candidate['chat_id']:
                target['pause_reason'] = 'chat_migrated'
            if result.get('reason_code') == 'rate_limited':
                target['pause_reason'] = 'rate_limit'
                if result.get('retry_after_seconds'):
                    try:
                        target_attempt['next_attempt_at'] = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=result['retry_after_seconds'])).isoformat()
                    except (OverflowError, ValueError):
                        target_attempt['next_attempt_at'] = None
            elif result['state'] == 'unknown':
                target['pause_reason'] = 'ambiguous_delivery'
            if target['pause_reason']:
                next(r for r in current['recipients'] if r['binding_id'] == candidate['binding_id'])['pause_reason'] = target['pause_reason']
            operations._aggregate(current)
            current['revision'], current['updated_at'] = str(uuid4()), _now()
            await conn.execute(text('UPDATE telegram_operations SET revision=CAST(:revision AS uuid),updated_at=now(),snapshot=CAST(:snapshot AS jsonb) WHERE operation_id=CAST(:id AS uuid)'),
                {'revision': current['revision'], 'snapshot': json.dumps(current, ensure_ascii=False), 'id': candidate['operation_id']})
            await conn.commit()
            return True
        except BaseException:
            self.active = False
            if conn is not None:
                # Several HTTP calls can finish after the owner connection is
                # lost. Closing it is best effort and must not hide any of
                # their independently useful late responses.
                try:
                    await conn.invalidate()
                except Exception:
                    pass
                try:
                    await conn.close()
                except Exception:
                    pass
            if self.connection is conn:
                self.connection = None
            if attempt is not None and result is not None and result.get('state') in ('accepted', 'rejected'):
                try:
                    from sqlalchemy.ext.asyncio import async_sessionmaker
                    await observe_late(async_sessionmaker(self.engine, expire_on_commit=False), attempt['attempt_id'],
                                       result['state'], result.get('telegram_message_id'),
                                       reason_code=result.get('reason_code'), migration_chat_id=result.get('migrated_to'))
                except Exception:
                    # A missing late record is never proof of non-delivery.
                    pass
            raise
        finally:
            if reservation is not None:
                self._reservations.pop(reservation, None)
            if locked:
                self._db_lock.release()
            self.busy -= 1


async def attest_stopped(engine, *, actor_id, reason, stopped, history_reviewed=False):
    """Offline operator attestation; never infer stopped processes from a timeout."""
    if stopped is not True or not isinstance(actor_id, str) or not actor_id.strip() or not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 500 or type(history_reviewed) is not bool:
        raise telegram.TelegramError(422, 'invalid_request')
    async with engine.connect() as conn:
        await chats.pin_schema(conn)
        if not await conn.scalar(text('SELECT pg_try_advisory_lock(:a,:b)'), {'a': LOCK_A, 'b': LOCK_B}):
            await conn.rollback()
            raise telegram.TelegramError(409, 'operation_blocked')
        try:
            guard = (await conn.execute(text('SELECT * FROM telegram_delivery_control FOR UPDATE'))).mappings().one()
            # Recovery changes attempt facts and must serialize with review CAS.
            await conn.execute(text("SELECT pg_advisory_xact_lock(hashtextextended('telegram.delivery.graph',0))"))
            rows = (await conn.execute(text('SELECT operation_id,snapshot FROM telegram_operations ORDER BY operation_id FOR UPDATE'))).mappings().all()
            for row in rows:
                operation = row['snapshot']
                changed = False
                for recipient in operation['recipients']:
                    for part in recipient['parts']:
                        for attempt in part['attempts']:
                            if attempt['state'] == 'in_flight':
                                attempt.update(state='unknown', reason_code='worker_interrupted', completed_at=_now())
                                part['pause_reason'] = 'worker_recovery'
                                changed = True
                if changed:
                    operations._aggregate(operation)
                    operation['revision'], operation['updated_at'] = str(uuid4()), _now()
                    await conn.execute(text('UPDATE telegram_operations SET revision=CAST(:revision AS uuid),updated_at=now(),snapshot=CAST(:snapshot AS jsonb) WHERE operation_id=CAST(:id AS uuid)'),
                        {'revision': operation['revision'], 'snapshot': json.dumps(operation, ensure_ascii=False), 'id': str(row['operation_id'])})
            blocked = guard['restore_review'] and not history_reviewed
            await conn.execute(text('''UPDATE telegram_delivery_control SET owner=NULL,owner_pid=NULL,generation=generation+1,
                state=:state,restore_review=:restore,owner_unconfirmed=FALSE,history_incomplete=:restore'''), {'state': 'quarantine' if blocked else 'ready', 'restore': bool(blocked)})
            await conn.execute(text('INSERT INTO telegram_delivery_guard_audit(actor_id,reason,history_reviewed) VALUES (:actor,:reason,:reviewed)'),
                {'actor': actor_id, 'reason': reason, 'reviewed': history_reviewed})
            await conn.commit()
            return not blocked
        finally:
            try:
                if conn.in_transaction():
                    await conn.rollback()
                await conn.execute(text('SELECT pg_advisory_unlock(:a,:b)'), {'a': LOCK_A, 'b': LOCK_B})
                await conn.commit()
            except Exception:
                await conn.invalidate()
                raise


async def observe_late(session_factory, attempt_id, result, telegram_message_id=None, *, reason_code=None, migration_chat_id=None):
    """Record a separately verified late result for one unknown attempt only."""
    import platform_pg_telegram_archive as archive
    if (not archive._uuid(attempt_id) or result not in ('accepted', 'rejected')
            or (result == 'accepted' and (not isinstance(telegram_message_id, str) or not telegram_message_id.isascii()
                or not telegram_message_id.isdigit() or telegram_message_id.startswith('0') or int(telegram_message_id) >= 2**63))
            or (result == 'rejected' and telegram_message_id is not None)
            or reason_code not in (None, 'telegram_rejected', 'rate_limited')
            or (migration_chat_id is not None and (result != 'rejected' or not isinstance(migration_chat_id, str)
                or not re.fullmatch(r'-?[1-9][0-9]{0,18}', migration_chat_id) or not -(2**63) <= int(migration_chat_id) < 2**63))):
        raise telegram.TelegramError(422, 'invalid_request')
    async with session_factory.begin() as session:
        await chats.pin_schema(session)
        rows = (await session.execute(text("SELECT operation_id,snapshot FROM telegram_operations WHERE snapshot::text LIKE :needle"),
            {'needle': '%' + attempt_id + '%'})).mappings().all()
        matches = [(row, recipient, part, attempt) for row in rows for recipient in row['snapshot']['recipients']
                   for part in recipient['parts'] for attempt in part['attempts'] if attempt['attempt_id'] == attempt_id]
        if len(matches) != 1:
            raise telegram.TelegramError(404 if not matches else 409, 'not_found' if not matches else 'operation_blocked')
        old_row, old_recipient, _, _ = matches[0]
        addresses = {old_recipient['telegram_chat_id']}
        if migration_chat_id is not None:
            addresses.add(migration_chat_id)
        related, _ = await operations.lock_addresses(session, addresses)
        reviewed = await session.scalar(text('''SELECT EXISTS(SELECT 1 FROM telegram_delivery_migration_reviews
            WHERE addresses ?| CAST(:addresses AS text[]))'''), {'addresses': list(related)})
        if reviewed:
            await session.execute(text('''UPDATE telegram_delivery_chat_migrations SET conflict=TRUE
                WHERE old_chat_id=ANY(CAST(:addresses AS text[]))'''), {'addresses': list(related)})
            await _mark_migration_conflict(session, related, skip_operation=str(old_row['operation_id']))
        row = (await session.execute(text('SELECT operation_id,snapshot FROM telegram_operations WHERE operation_id=CAST(:id AS uuid) FOR UPDATE'),
            {'id': str(old_row['operation_id'])})).mappings().one()
        found = [(part, attempt) for recipient in row['snapshot']['recipients'] for part in recipient['parts']
                 for attempt in part['attempts'] if attempt['attempt_id'] == attempt_id]
        if len(found) != 1:
            raise telegram.TelegramError(409, 'operation_blocked')
        part, attempt = found[0]
        if attempt['state'] not in ('unknown', 'in_flight') or attempt['cancelled']:
            raise telegram.TelegramError(409, 'operation_blocked')
        if reviewed:
            part['pause_reason'] = 'chat_migrated'
            for recipient in row['snapshot']['recipients']:
                if recipient['telegram_chat_id'] in related:
                    for pending in recipient['parts']:
                        if not pending['cancelled'] and operations._refresh_part(pending) != 'accepted':
                            pending['pause_reason'] = 'chat_migrated'
        if migration_chat_id is not None and migration_chat_id != old_recipient['telegram_chat_id']:
            linked = (await session.execute(text('''SELECT q.binding_id,o.snapshot FROM telegram_delivery_queue q
                JOIN telegram_operations o ON o.operation_id=q.operation_id WHERE q.telegram_chat_id=ANY(CAST(:chats AS text[]))'''), {'chats': list(related)})).mappings().all()
            in_flight = any(a['state'] == 'in_flight' and a['attempt_id'] != attempt_id for other in linked
                for recipient in other['snapshot']['recipients'] if recipient['binding_id'] == str(other['binding_id'])
                for p in recipient['parts'] for a in p['attempts'])
            await session.execute(text('''INSERT INTO telegram_delivery_chat_migrations(old_chat_id,new_chat_id,conflict,operation_id,attempt_id)
                VALUES (:old,:new,:conflict,CAST(:operation AS uuid),CAST(:attempt AS uuid))
                ON CONFLICT(old_chat_id,new_chat_id) DO UPDATE SET conflict=telegram_delivery_chat_migrations.conflict OR EXCLUDED.conflict'''),
                {'old': old_recipient['telegram_chat_id'], 'new': migration_chat_id, 'conflict': in_flight,
                 'operation': str(row['operation_id']), 'attempt': attempt_id})
            part['pause_reason'] = 'chat_migrated'
            if in_flight:
                await _mark_migration_conflict(session, related, skip_operation=str(row['operation_id']))
                for recipient in row['snapshot']['recipients']:
                    if recipient['telegram_chat_id'] in related:
                        for pending in recipient['parts']:
                            if not pending['cancelled'] and operations._refresh_part(pending) != 'accepted':
                                pending['pause_reason'] = 'chat_migrated'
        old = operations._effective_attempt(part, attempt)
        observation = {'observation_id': str(uuid4()), 'attempt_id': attempt_id, 'at': _now(),
                       'result': result, 'telegram_message_id': telegram_message_id,
                       'reason_code': (reason_code or 'telegram_rejected') if result == 'rejected' else None}
        part['late_observations'].append(observation)
        if old in ('accepted', 'rejected') and old != result:
            attempt['late_conflict'] = True
            attempt['conflict_observation_ids'].append(observation['observation_id'])
        if result == 'accepted' and not attempt['late_conflict']:
            for other in part['attempts']:
                if other['state'] == 'pending':
                    other['cancelled'] = True
        accepted = sum(operations._effective_attempt(part, a) == 'accepted' for a in part['attempts'] if not a['cancelled'])
        if accepted >= 2:
            part['duplicate_risk'] = 'unresolved'
        operation = row['snapshot']
        operations._aggregate(operation)
        operation['revision'], operation['updated_at'] = str(uuid4()), _now()
        await session.execute(text('UPDATE telegram_operations SET revision=CAST(:revision AS uuid),updated_at=now(),snapshot=CAST(:snapshot AS jsonb) WHERE operation_id=CAST(:id AS uuid)'),
            {'revision': operation['revision'], 'snapshot': json.dumps(operation, ensure_ascii=False), 'id': str(row['operation_id'])})
        return observation


async def serve(engine, root, transport, stop_event, *, idle_seconds=0.2):
    """Explicitly started single owner; never launched by an HTTP request."""
    worker = Worker(engine, root, transport)
    if not await worker.start():
        raise telegram.TelegramError(409, 'operation_blocked')
    tasks = set()
    try:
        while not stop_event.is_set():
            while len(tasks) < 4:
                tasks.add(asyncio.create_task(worker.run_once()))
            done, tasks = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            progressed = False
            for task in done:
                progressed = task.result() or progressed
            if not progressed:
                try:
                    await asyncio.wait_for(stop_event.wait(), timeout=idle_seconds)
                except TimeoutError:
                    pass
    finally:
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        if worker.active:
            await worker.stop()


def main():
    import argparse
    import signal
    from pathlib import Path
    import platform_database
    import platform_pg_migrate
    import platform_pg_telegram_transport

    parser = argparse.ArgumentParser(description='Explicit managed Telegram delivery worker')
    commands = parser.add_subparsers(dest='action', required=True)
    run = commands.add_parser('serve')
    run.add_argument('--root', required=True)
    attest = commands.add_parser('attest-stopped')
    attest.add_argument('--actor', required=True)
    attest.add_argument('--reason', required=True)
    attest.add_argument('--stopped', action='store_true', required=True)
    attest.add_argument('--history-reviewed', action='store_true')
    args = parser.parse_args()
    async def execute():
        engine, _ = platform_database.create_database(platform_database.database_url())
        try:
            async with engine.connect() as connection:
                await platform_pg_migrate.check_schema(connection)
            if args.action == 'attest-stopped':
                return await attest_stopped(engine, actor_id=args.actor, reason=args.reason,
                                            stopped=args.stopped, history_reviewed=args.history_reviewed)
            root = Path(args.root).expanduser().resolve(strict=True)
            event = asyncio.Event()
            loop = asyncio.get_running_loop()
            for signum in (signal.SIGINT, signal.SIGTERM):
                loop.add_signal_handler(signum, event.set)
            await serve(engine, root, platform_pg_telegram_transport.BotAPI(), event)
            return True
        finally:
            await engine.dispose()
    try:
        result = asyncio.run(execute())
    except Exception as exc:
        # The exception class is safe; tokens, paths and response bodies are not.
        print('Delivery worker failed:', type(exc).__name__)
        raise SystemExit(1) from None
    if result is False:
        print('Delivery remains restricted')
        raise SystemExit(1)
    print('Delivery worker stopped' if args.action == 'serve' else 'Attestation recorded')


if __name__ == '__main__':
    main()
