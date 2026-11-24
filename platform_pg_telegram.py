"""Stage-one Telegram bot settings; no collector or webhook management."""
import asyncio
import datetime as dt
import hashlib
import hmac
import json
import os
import stat
import urllib.error
import urllib.request
from urllib.parse import urlsplit
from pathlib import Path
from uuid import UUID, uuid4

from sqlalchemy import text

import platform_pg_chats

DOMAIN = b'trading.telegram.bot.command.v1\0'
VERIFIER = b'trading.telegram.bot.key-verifier.v1\0'


def load_key():
    """Read a private, operator-provisioned key outside the database and repository."""
    path = os.environ.get('TRADING_TELEGRAM_HMAC_KEY_FILE')
    if not path:
        raise ValueError('key unavailable')
    file = Path(path)
    if not file.is_absolute() or file.is_symlink():
        raise ValueError('invalid key file')
    info = file.stat()
    if (not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077 or info.st_uid != os.getuid()
            or not 32 <= info.st_size <= 4096):
        raise ValueError('invalid key permissions')
    key = file.read_bytes()
    if len(key) < 32 or len(key) > 4096:
        raise ValueError('invalid key')
    return key


def verifier(key):
    return hmac.new(key, VERIFIER, hashlib.sha256).hexdigest()


def body_mac(key, route, payload):
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode('utf-8')
    return hmac.new(key, DOMAIN + route.encode('ascii') + b'\0' + canonical, hashlib.sha256).hexdigest()


async def initialize_verifier(session_factory, key):
    """Explicit one-time provisioning; never replace a lost or mismatched verifier."""
    async with session_factory.begin() as session:
        await platform_pg_chats.pin_schema(session)
        row = (await session.execute(text('SELECT * FROM telegram_bot_settings FOR UPDATE'))).mappings().one()
        count = (await session.execute(text('SELECT count(*) FROM telegram_commands'))).scalar_one()
        if row['verifier'] is not None or row['bot_id'] is not None or count:
            raise ValueError('already initialized or nonempty')
        await session.execute(text('UPDATE telegram_bot_settings SET verifier=:verifier'), {'verifier': verifier(key)})


def collector():
    return {'archive_namespace': None, 'archive_access': 'unconfigured', 'identity': 'unknown',
            'observer_bot_id': None, 'identity_evidence': None, 'evidence_at': None,
            'webhook': 'unknown', 'receiving': 'unknown', 'last_observed_at': None,
            'history_complete': False, 'limitations': []}


def snapshot(row):
    bot = None if row['bot_id'] is None else {
        'bot_id': row['bot_id'], 'username': row['username'], 'display_name': row['display_name'],
        'revision': row['revision'], 'enabled': True,
    }
    return {'bot': bot, 'bot_settings_revision': row['revision'], 'collector': collector()}


async def status(session_factory, reveal_allowed):
    async with session_factory() as session:
        await platform_pg_chats.pin_schema(session)
        row = (await session.execute(text('SELECT * FROM telegram_bot_settings'))).mappings().one()
        data = snapshot(row)
        guard = (await session.execute(text('''SELECT c.state,c.restore_review,c.owner_pid,c.owner_unconfirmed,c.history_incomplete,
            EXISTS(SELECT 1 FROM pg_locks l WHERE l.pid=c.owner_pid AND l.locktype='advisory'
                   AND l.classid=5526087 AND l.objid=5523276 AND l.objsubid=2 AND l.granted) AS owns_lock
            FROM telegram_delivery_control c'''))).mappings().one()
    direction = {'state': 'unknown', 'restrictions': [], 'checked_at': None}
    reasons = set()
    if guard['restore_review']:
        reasons.add('restore_review')
    if guard['owner_unconfirmed'] or (guard['state'] == 'running' and not guard['owns_lock']):
        reasons.add('owner_unconfirmed')
    if guard['history_incomplete']:
        reasons.add('history_incomplete')
    if guard['state'] == 'quarantine' and not reasons:
        reasons.add('other_guard')
    if reasons:
        delivery = {'state': 'restricted', 'restrictions': [{'reason': reason, 'scope': 'instance'} for reason in sorted(reasons)],
                    'checked_at': dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds')}
    elif guard['state'] == 'running' and guard['owns_lock']:
        delivery = {'state': 'clear', 'restrictions': [], 'checked_at': dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds')}
    else:
        delivery = direction.copy()
    data.update(quarantine={'receiving': direction, 'delivery': delivery},
                local_token_reveal_allowed=reveal_allowed,
                upload_limits={'max_files': 10, 'max_file_bytes': 10485760, 'max_total_bytes': 20971520})
    return data


class TelegramError(Exception):
    def __init__(self, status, code):
        self.status, self.code = status, code


def _get_me(token):
    # This URL is never logged or returned, including on errors.
    base = 'https://api.telegram.org'
    fake = os.environ.get('TRADING_TELEGRAM_FAKE_API_BASE')
    if fake:
        parsed = urlsplit(fake)
        if (os.environ.get('TRADING_TELEGRAM_CLOSED_TEST') != '1' or parsed.scheme != 'http'
                or parsed.hostname != '127.0.0.1' or parsed.port is None or parsed.username is not None
                or parsed.password is not None or parsed.path not in ('', '/') or parsed.query or parsed.fragment):
            raise TelegramError(503, 'telegram_unavailable')
        base = fake.rstrip('/')
    url = base + '/bot' + token + '/getMe'
    try:
        with urllib.request.urlopen(url, timeout=10) as response:
            raw = response.read(65537)
            if len(raw) > 65536:
                raise ValueError('response too large')
            data = json.loads(raw)
    except urllib.error.HTTPError as exc:
        if exc.code in (400, 401, 403):
            raise TelegramError(422, 'invalid_bot_token') from None
        raise TelegramError(503, 'telegram_unavailable') from None
    except Exception:
        raise TelegramError(503, 'telegram_unavailable') from None
    if not isinstance(data, dict) or data.get('ok') is not True or not isinstance(data.get('result'), dict):
        raise TelegramError(503, 'telegram_unavailable')
    result = data['result']
    identity = result.get('id')
    name = result.get('first_name')
    username = result.get('username')
    if result.get('is_bot') is not True or type(identity) is not int or not 0 < identity < 2**63 or not isinstance(name, str) or not name or (username is not None and not isinstance(username, str)):
        raise TelegramError(503, 'telegram_unavailable')
    return {'bot_id': str(identity), 'display_name': name, 'username': username}


async def get_me(token):
    return await asyncio.to_thread(_get_me, token)


async def command(session_factory, key, command_key, route, payload, get_me_fn=get_me, *, reveal_allowed=False, actor_id='test'):
    """Serialize each key with a session advisory lock, and fence every takeover.

    The lock remains held on a dedicated connection while network I/O runs with
    no open transaction. A lost database connection does not prove that the
    process stopped, so a pending operation requires offline authorization
    before an explicit retry can increment its generation.
    """
    mac = body_mac(key, route, payload)
    owner = str(uuid4())
    engine = session_factory.kw['bind']
    async with engine.connect() as conn:
        await platform_pg_chats.pin_schema(conn)
        settings = (await conn.execute(text('SELECT verifier FROM telegram_bot_settings'))).mappings().one()
        if settings['verifier'] is None or not hmac.compare_digest(settings['verifier'], verifier(key)):
            raise TelegramError(503, 'storage_unavailable')
        previous = (await conn.execute(text('SELECT * FROM telegram_commands WHERE key=CAST(:key AS uuid)'), {'key': command_key})).mappings().first()
        if previous and (previous['route'] != route or not hmac.compare_digest(previous['body_mac'], mac)):
            raise TelegramError(409, 'idempotency_conflict')
        if previous and previous['status'] == 'terminal' and route != 'reveal':
            return previous['http_status'], previous['result']
        acquired = (await conn.execute(text("SELECT pg_try_advisory_lock(hashtextextended('trading.telegram.bot:' || :key, 0))"), {'key': command_key})).scalar_one()
        await conn.commit()
        if not acquired:
            # The owner may have acquired the lock just before publishing its
            # reservation. Wait briefly for that commit so a competing body is
            # classified as a conflict, without ever starting another getMe.
            for _ in range(20):
                await platform_pg_chats.pin_schema(conn)
                previous = (await conn.execute(text('SELECT * FROM telegram_commands WHERE key=CAST(:key AS uuid)'), {'key': command_key})).mappings().first()
                await conn.commit()
                if previous:
                    if previous['route'] != route or not hmac.compare_digest(previous['body_mac'], mac):
                        raise TelegramError(409, 'idempotency_conflict')
                    if previous['status'] == 'terminal' and route != 'reveal':
                        return previous['http_status'], previous['result']
                    break
                await asyncio.sleep(0.01)
            raise TelegramError(409, 'operation_blocked')
        try:
            await platform_pg_chats.pin_schema(conn)
            settings = (await conn.execute(text('SELECT * FROM telegram_bot_settings FOR UPDATE'))).mappings().one()
            if settings['verifier'] is None or not hmac.compare_digest(settings['verifier'], verifier(key)):
                raise TelegramError(503, 'storage_unavailable')
            previous = (await conn.execute(text('SELECT * FROM telegram_commands WHERE key=CAST(:key AS uuid) FOR UPDATE'), {'key': command_key})).mappings().first()
            if previous and (previous['route'] != route or not hmac.compare_digest(previous['body_mac'], mac)):
                raise TelegramError(409, 'idempotency_conflict')
            if previous and previous['status'] == 'terminal' and route != 'reveal':
                return previous['http_status'], previous['result']
            if previous and previous['status'] == 'pending' and not previous['recovery_allowed']:
                raise TelegramError(409, 'operation_blocked')
            if route == 'reveal':
                if not reveal_allowed:
                    raise TelegramError(403, 'forbidden')
                if settings['revision'] != payload['expected_revision']:
                    raise TelegramError(409, 'revision_conflict')
                if settings['token'] is None:
                    raise TelegramError(404, 'not_found')
                if not previous:
                    await conn.execute(text("INSERT INTO telegram_commands (key, route, body_mac, owner, generation, status, http_status, result) VALUES (CAST(:key AS uuid), :route, :mac, CAST(:owner AS uuid), 1, 'terminal', 200, '{}'::jsonb)"),
                                       {'key': command_key, 'route': route, 'mac': mac, 'owner': owner})
                await conn.execute(text("INSERT INTO telegram_bot_audit (actor_id, action, http_status) VALUES (:actor, 'reveal', 200)"), {'actor': actor_id})
                token = settings['token']
                await conn.commit()
                return 200, {'token': token}
            generation = previous['generation'] + 1 if previous else 1
            await conn.execute(text("""INSERT INTO telegram_commands (key, route, body_mac, owner, generation, status) VALUES (CAST(:key AS uuid), :route, :mac, CAST(:owner AS uuid), :generation, 'pending')
                ON CONFLICT (key) DO UPDATE SET owner=EXCLUDED.owner,generation=EXCLUDED.generation,recovery_allowed=FALSE"""),
                {'key': command_key, 'route': route, 'mac': mac, 'owner': owner, 'generation': generation})
            await conn.commit()
            failure = None
            identity = None
            if payload['action'] == 'connect':
                try:
                    identity = await get_me_fn(payload['token'])
                except TelegramError as exc:
                    failure = (exc.status, {'code': exc.code})
                except Exception:
                    failure = (503, {'code': 'telegram_unavailable'})
            await platform_pg_chats.pin_schema(conn)
            settings = (await conn.execute(text('SELECT * FROM telegram_bot_settings FOR UPDATE'))).mappings().one()
            if settings['verifier'] is None or not hmac.compare_digest(settings['verifier'], verifier(key)):
                raise TelegramError(503, 'storage_unavailable')
            reservation = (await conn.execute(text('SELECT * FROM telegram_commands WHERE key=CAST(:key AS uuid) FOR UPDATE'), {'key': command_key})).mappings().one()
            if str(reservation['owner']) != owner or reservation['generation'] != generation or reservation['status'] != 'pending':
                raise TelegramError(409, 'operation_blocked')
            if failure is None and settings['revision'] != payload['expected_revision']:
                failure = (409, {'code': 'revision_conflict'})
            if failure is None:
                values = identity or {'bot_id': None, 'username': None, 'display_name': None}
                if settings['bot_id'] is not None and settings['bot_id'] != values['bot_id']:
                    await conn.execute(text("""INSERT INTO telegram_role_history(chat_id,action,data)
                        SELECT internal_chat_id,'telegram_binding',jsonb_build_object(
                            'binding_id',binding_id,'action','bot_changed','actor_id',CAST(:actor AS text))
                        FROM telegram_bindings WHERE bot_id=:bot AND lifecycle='active' AND internal_chat_id IS NOT NULL"""),
                        {'actor': actor_id, 'bot': settings['bot_id']})
                    await conn.execute(text("""UPDATE telegram_binding_links SET unlinked_at=now(),reason='Смена бота'
                        WHERE unlinked_at IS NULL AND binding_id IN
                        (SELECT binding_id FROM telegram_bindings WHERE bot_id=:bot AND lifecycle='active')"""),
                        {'bot': settings['bot_id']})
                    await conn.execute(text("""UPDATE telegram_bindings SET lifecycle='historical',
                        internal_chat_id=NULL,linked_at=NULL,revision=gen_random_uuid()
                        WHERE bot_id=:bot AND lifecycle='active'"""), {'bot': settings['bot_id']})
                values.update(revision=str(uuid4()), token=payload.get('token'))
                updated = (await conn.execute(text('''UPDATE telegram_bot_settings SET revision=:revision, bot_id=:bot_id,
                    username=:username, display_name=:display_name, token=:token RETURNING *'''), values)).mappings().one()
                result = (200, snapshot(updated))
            else:
                result = failure
            await conn.execute(text("UPDATE telegram_commands SET status='terminal', http_status=:status, result=CAST(:result AS jsonb) WHERE key=CAST(:key AS uuid)"),
                               {'key': command_key, 'status': result[0], 'result': json.dumps(result[1], ensure_ascii=False)})
            await conn.execute(text('INSERT INTO telegram_bot_audit (actor_id, action, http_status) VALUES (:actor, :action, :status)'),
                               {'actor': actor_id, 'action': payload['action'], 'status': result[0]})
            await conn.commit()
            return result
        finally:
            try:
                if conn.in_transaction():
                    await conn.rollback()
                unlocked = (await conn.execute(text("SELECT pg_advisory_unlock(hashtextextended('trading.telegram.bot:' || :key, 0))"), {'key': command_key})).scalar_one()
                if not unlocked:
                    raise RuntimeError('advisory lock lost')
                await conn.commit()
            except BaseException:
                # Never return a connection with an unknown session lock to the pool.
                await conn.invalidate()
                raise


async def _provision():
    import platform_database
    engine, sessions = platform_database.create_database(platform_database.database_url())
    try:
        await initialize_verifier(sessions, load_key())
    finally:
        await engine.dispose()


async def authorize_stopped_owner(session_factory, key, command_key):
    """Offline only: caller must have independently stopped every API process."""
    if str(UUID(command_key)) != command_key:
        raise ValueError('invalid command key')
    async with session_factory.begin() as session:
        await platform_pg_chats.pin_schema(session)
        row = (await session.execute(text('SELECT verifier FROM telegram_bot_settings FOR UPDATE'))).mappings().one()
        if row['verifier'] is None or not hmac.compare_digest(row['verifier'], verifier(key)):
            raise ValueError('key mismatch')
        locked = (await session.execute(text("SELECT pg_try_advisory_xact_lock(hashtextextended('trading.telegram.bot:' || :key, 0))"), {'key': command_key})).scalar_one()
        if not locked:
            raise ValueError('owner still connected')
        result = await session.execute(text("""UPDATE telegram_commands SET recovery_allowed=TRUE,
            generation=generation+1, owner=CAST(:owner AS uuid)
            WHERE key=CAST(:key AS uuid) AND route='bot' AND status='pending' AND recovery_allowed=FALSE"""),
            {'key': command_key, 'owner': str(uuid4())})
        if result.rowcount != 1:
            raise ValueError('no pending command')
        await session.execute(text("INSERT INTO telegram_bot_audit (actor_id, action, http_status) VALUES ('offline-operator', 'authorize_recovery', 200)"))


async def _recover(command_key):
    import platform_database
    engine, sessions = platform_database.create_database(platform_database.database_url())
    try:
        await authorize_stopped_owner(sessions, load_key(), command_key)
    finally:
        await engine.dispose()


def main(argv=None):
    import argparse
    parser = argparse.ArgumentParser(description='Offline Telegram settings key maintenance')
    parser.add_argument('operation', choices=('provision', 'authorize-recovery'))
    parser.add_argument('--command-key')
    parser.add_argument('--all-api-processes-stopped', action='store_true')
    args = parser.parse_args(argv)
    try:
        if args.operation == 'provision' and not args.command_key and not args.all_api_processes_stopped:
            asyncio.run(_provision())
        elif args.operation == 'authorize-recovery' and args.command_key and args.all_api_processes_stopped:
            asyncio.run(_recover(args.command_key))
        else:
            raise ValueError('invalid arguments')
    except Exception:
        print('Offline Telegram operation failed; no changes were made.')
        raise SystemExit(1) from None
    print('Offline Telegram operation completed.')


if __name__ == '__main__':
    main()
