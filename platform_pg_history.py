"""Read the saved transmission history from PostgreSQL."""
from collections import defaultdict

from sqlalchemy import text


async def history(session):
    corrections = defaultdict(list)
    for correction in (await session.execute(text('SELECT * FROM corrections ORDER BY id'))).mappings():
        corrections[correction['send_id']].append(dict(correction))

    sends = [
        {**send, 'corrections': corrections[send['id']]}
        for send in (await session.execute(text('SELECT * FROM sends ORDER BY id DESC'))).mappings()
    ]
    events = (await session.execute(text('SELECT * FROM history ORDER BY id DESC'))).mappings()
    return {'history': [dict(event) for event in events], 'sends': sends}


async def agent_history(session):
    result = {}
    for table in ('history', 'requests', 'blocks', 'sends'):
        result[table] = [
            dict(row) for row in (await session.execute(text(f'SELECT * FROM {table} ORDER BY id'))).mappings()
        ]
    return result
