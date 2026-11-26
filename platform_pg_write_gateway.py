"""Transaction-scoped serialization for Trading write operations."""
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError


class WriteGatewayBusy(RuntimeError):
    """The write gateway could not be acquired within its time limit."""


async def acquire(session):
    """Acquire before business reads or writes, within an active transaction."""
    await session.execute(text('SET TRANSACTION ISOLATION LEVEL READ COMMITTED'))
    previous = (await session.execute(text("SELECT current_setting('lock_timeout')"))).scalar_one()
    await session.execute(text("SELECT set_config('lock_timeout', '5s', true)"))
    try:
        await session.execute(text('SELECT pg_advisory_xact_lock(1463897171, 1)'))
    except DBAPIError as exc:
        if getattr(exc.orig, 'sqlstate', None) == '55P03':
            raise WriteGatewayBusy('write_gateway_busy') from exc
        raise
    await session.execute(text("SELECT set_config('lock_timeout', :previous, true)"), {'previous': previous})
