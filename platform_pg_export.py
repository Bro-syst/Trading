"""Read PostgreSQL report inputs for the shared Markdown exporter."""
from sqlalchemy import text
from starlette.concurrency import run_in_threadpool

import trading as t
import platform_pg_legacy_visibility as visibility
import platform_pg_messages


async def export(session, root, payload):
    day, paths = await run_in_threadpool(t.export_paths, root, payload)
    parameters = {'day': day}
    hidden = await visibility.excluded(session)
    predicate = await platform_pg_messages.legacy_message_filter(session, 'm.id')
    term_predicate = predicate + await platform_pg_messages.legacy_term_filter(session, 't.id')
    rows = (await session.execute(text("""
        SELECT t.id,c.name,c.inn,c.inn_status,t.data,m.id AS message_id,
               m.path AS source_path,ch.name AS chat
        FROM terms t JOIN offers o ON o.id=t.offer_id
        JOIN companies c ON c.id=o.company_id JOIN messages m ON m.id=o.message_id
        JOIN chats ch ON ch.id=m.chat_id
        WHERE m.date=:day AND t.active=1 {predicate} ORDER BY t.id
    """.replace('{predicate}', term_predicate)), parameters)).mappings().all()
    companies = (await session.execute(text(
        'SELECT id,name,inn,inn_status FROM companies ORDER BY id'
    ))).mappings().all()
    requests = (await session.execute(text("""
        SELECT q.id,q.data,m.id AS message_id,m.path AS source_path,m.chat_id
        FROM requests q JOIN messages m ON m.id=q.message_id WHERE m.date=:day {predicate} ORDER BY q.id
    """.replace('{predicate}', predicate)), parameters)).mappings().all()
    blocks = (await session.execute(text(
        'SELECT * FROM blocks WHERE date=:day ORDER BY id'
    ), parameters)).mappings().all()
    sends = (await session.execute(text("""
        SELECT s.* FROM sends s JOIN blocks b ON b.id=s.block_id WHERE b.date=:day ORDER BY s.id
    """), parameters)).mappings().all()
    if hidden is not None:
        blocks = [row for row in blocks if row['id'] not in hidden['blocks']]
        sends = [row for row in sends if row['id'] not in hidden['sends']]
    return await run_in_threadpool(t.export_reports, root, paths, rows, companies, requests, blocks, sends)
