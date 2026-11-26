"""Read the saved transmission history from PostgreSQL."""
from collections import defaultdict

from sqlalchemy import text
import platform_pg_legacy_visibility as visibility


async def history(session):
    hidden = await visibility.excluded(session)
    corrections = defaultdict(list)
    for correction in (await session.execute(text('SELECT * FROM corrections ORDER BY id'))).mappings():
        if hidden is None or correction['send_id'] not in hidden['sends']:
            corrections[correction['send_id']].append(dict(correction))

    sends = [
        {**send, 'corrections': corrections[send['id']]}
        for send in (await session.execute(text('SELECT * FROM sends ORDER BY id DESC'))).mappings()
        if hidden is None or send['id'] not in hidden['sends']
    ]
    events = (await session.execute(text('SELECT * FROM history ORDER BY id DESC'))).mappings()
    return {'history': [dict(event) for event in events if visibility.history_visible(event, hidden)], 'sends': sends}


async def agent_history(session):
    hidden = await visibility.excluded(session)
    result = {}
    for table in ('history', 'requests', 'blocks', 'sends'):
        rows = (await session.execute(text(f'SELECT * FROM {table} ORDER BY id'))).mappings()
        if table == 'history':
            result[table] = [dict(row) for row in rows if visibility.history_visible(row, hidden)]
        else:
            result[table] = [dict(row) for row in rows if hidden is None or row['id'] not in hidden[table]]
    return result
