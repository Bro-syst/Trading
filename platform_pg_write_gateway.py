"""Transaction-scoped serialization for Trading write operations.

The gateway belongs to the WhatsApp contour (РЕШЕНИЕ-ТРАНЗАКЦИИ-WHATSAPP.md): WA writers
and the participating legacy writers take one advisory lock under READ COMMITTED before
any business read. It applies only where the WA objects exist
(platform_pg_legacy_visibility.wa_schema). Elsewhere an entry point keeps the isolation
it used before the gateway, takes no lock and never answers write_gateway_busy, so a
database without the WA draft behaves exactly as before. Turning the gateway on for a
working database is an architecture change that needs explicit approval
(ИНТЕГРАЦИЯ-WHATSAPP-2026-11-27.md).
"""
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

import platform_pg_chats
from platform_pg_legacy_visibility import wa_schema


class WriteGatewayBusy(RuntimeError):
    """The write gateway could not be acquired within its time limit."""


async def applies(sessions):
    """Whether the gateway applies, read in a short transaction of its own.

    An entry point that needs a stricter level than READ COMMITTED must know this before
    its transaction starts: the level is fixed by the first query, and looking at the
    catalog is a query. WA objects appear only through the draft or a migration, which run
    with every other process stopped.
    """
    async with sessions.begin() as session:
        await platform_pg_chats.pin_schema(session)
        return await wa_schema(session)


async def acquire(session, *, isolation='READ COMMITTED', applies=None):
    """Enter a write transaction; call before business reads or writes.

    With the default READ COMMITTED the WA check runs in this transaction: a statement
    under READ COMMITTED pins no snapshot. A caller that needs another level passes
    `applies` read by applies() before the transaction.
    """
    if applies is None and isolation != 'READ COMMITTED':
        raise ValueError('read applies() before a ' + isolation + ' transaction')
    if applies is False:
        await session.execute(text('SET TRANSACTION ISOLATION LEVEL ' + isolation))
        return
    await session.execute(text('SET TRANSACTION ISOLATION LEVEL READ COMMITTED'))
    if applies is None:
        await platform_pg_chats.pin_schema(session)
        if not await wa_schema(session):
            return
    previous = (await session.execute(text("SELECT current_setting('lock_timeout')"))).scalar_one()
    await session.execute(text("SELECT set_config('lock_timeout', '5s', true)"))
    try:
        await session.execute(text('SELECT pg_advisory_xact_lock(1463897171, 1)'))
    except DBAPIError as exc:
        if getattr(exc.orig, 'sqlstate', None) == '55P03':
            raise WriteGatewayBusy('write_gateway_busy') from exc
        raise
    await session.execute(text("SELECT set_config('lock_timeout', :previous, true)"), {'previous': previous})
