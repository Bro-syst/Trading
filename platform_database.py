"""Async PostgreSQL connection for the future platform, separate from the SQLite prototype."""
import asyncio
from contextlib import asynccontextmanager
import os
from pathlib import Path

from dotenv import dotenv_values
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine


def database_url(env_file=None):
    """Process environment overrides the local file; never include the URL in errors."""
    path = Path(env_file) if env_file is not None else Path(__file__).resolve().parent / '.env'
    value = os.environ.get('DATABASE_URL') or dotenv_values(path).get('DATABASE_URL')
    return parse_database_url(value)


def parse_database_url(value, variable='DATABASE_URL'):
    if not value:
        raise ValueError(f'{variable} не задан')
    try:
        url = make_url(value)
    except (ArgumentError, ValueError):
        raise ValueError(f'Некорректный {variable}') from None
    if url.drivername != 'postgresql+asyncpg' or not url.database:
        raise ValueError(f'{variable} должен использовать postgresql+asyncpg и содержать имя базы')
    return url


def create_database(url):
    """Create a lazy async engine and per-request session factory."""
    engine = create_async_engine(url, pool_pre_ping=True, hide_parameters=True)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


def postgres_lifespan(session_factory, *, owned_engine=None):
    from platform_pg_migrate import check_schema

    @asynccontextmanager
    async def lifespan(app):
        try:
            async with session_factory() as session:
                await check_schema(session)
            yield
        finally:
            if owned_engine is not None:
                await owned_engine.dispose()

    return lifespan


async def check_connection():
    engine, _ = create_database(database_url())
    try:
        async with engine.connect() as connection:
            return (await connection.execute(text('SELECT 1'))).scalar_one() == 1
    finally:
        await engine.dispose()


if __name__ == '__main__':
    try:
        if not asyncio.run(check_connection()):
            raise RuntimeError('Неожиданный результат проверки')
    except Exception as exc:
        # Driver errors can contain connection details: report only the type.
        print('Подключение не выполнено:', type(exc).__name__)
        raise SystemExit(1) from None
    print('Асинхронное подключение к PostgreSQL работает.')
