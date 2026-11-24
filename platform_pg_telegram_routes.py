"""Persistent source recipient presets; no Telegram access or delivery."""
from uuid import uuid4

from sqlalchemy import text

import platform_pg_chats as chats
import platform_pg_telegram as telegram
import platform_pg_telegram_roles as roles


def valid_route(payload):
    if set(payload) != {'recipient_ids', 'expected_revision'} or not roles._revision(payload['expected_revision']):
        return False
    ids = payload['recipient_ids']
    return isinstance(ids, list) and len(ids) <= 1000 and all(roles.valid_id(value) for value in ids) and len(set(ids)) == len(ids)


async def _route(session, source_id, *, lock=False):
    if not roles.valid_id(source_id):
        raise telegram.TelegramError(422, 'invalid_request')
    row = (await session.execute(text('''SELECT id,source,route_revision,
        ARRAY(SELECT recipient_id FROM telegram_route_recipients WHERE source_id=chats.id ORDER BY recipient_id) AS recipient_ids
        FROM chats WHERE id=:id''' + (' FOR NO KEY UPDATE' if lock else '')), {'id': source_id})).mappings().first()
    if row is None or not row['source']:
        raise telegram.TelegramError(404, 'not_found')
    return {'source_id': row['id'], 'recipient_ids': list(row['recipient_ids']), 'revision': str(row['route_revision'])}


async def get_route(session_factory, source_id):
    async with session_factory() as session:
        await chats.pin_schema(session)
        return await _route(session, source_id)


async def update_route(session, source_id, payload, actor_id):
    current = await _route(session, source_id, lock=True)
    if current['revision'] != payload['expected_revision']:
        raise telegram.TelegramError(409, 'revision_conflict')
    recipients = payload['recipient_ids']
    if recipients:
        rows = (await session.execute(text('SELECT id,recipient FROM chats WHERE id=ANY(:ids)'), {'ids': recipients})).mappings().all()
        previously_saved = set(current['recipient_ids'])
        if len(rows) != len(recipients) or any(not row['recipient'] and row['id'] not in previously_saved for row in rows):
            raise telegram.TelegramError(422, 'invalid_request')
    await session.execute(text('DELETE FROM telegram_route_recipients WHERE source_id=:id'), {'id': source_id})
    if recipients:
        await session.execute(text('INSERT INTO telegram_route_recipients(source_id,recipient_id) SELECT :id,unnest(CAST(:ids AS bigint[]))'),
                              {'id': source_id, 'ids': recipients})
    revision = str(uuid4())
    await session.execute(text('UPDATE chats SET route_revision=CAST(:revision AS uuid) WHERE id=:id'), {'revision': revision, 'id': source_id})
    await roles.audit(session, source_id, 'route', {'recipient_ids': sorted(recipients), 'actor_id': actor_id})
    return {'source_id': source_id, 'recipient_ids': sorted(recipients), 'revision': revision}
