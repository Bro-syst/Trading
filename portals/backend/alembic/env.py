from __future__ import annotations

import asyncio
import os
from logging.config import fileConfig

from sqlalchemy import text
from sqlalchemy.engine import Connection

import app.infrastructure.db.models  # noqa: F401
from alembic import context
from app.infrastructure.config.settings import get_settings
from app.infrastructure.db.base import Base
from app.infrastructure.db.engine import create_database_engine
from app.infrastructure.db.migration_environment import validate_migration_environment

config = context.config

if config.config_file_name is not None:
    # Migrations may run in the application process (for example, from tests or
    # bootstrap tooling), so configuring Alembic must not disable app loggers.
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = Base.metadata


def _migration_settings():
    settings = get_settings()
    validate_migration_environment(
        app_env=settings.app_env,
        selected_environment=os.getenv("OTC_MIGRATION_ENVIRONMENT"),
    )
    config.attributes["otc_settings"] = settings
    return settings


def run_migrations_offline() -> None:
    settings = _migration_settings()
    context.configure(
        url=settings.database_url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )

    with context.begin_transaction():
        if settings.database_schema == "auth":
            context.execute("CREATE SCHEMA IF NOT EXISTS auth")
            context.execute("SET search_path TO auth")
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=target_metadata)

    with context.begin_transaction():
        context.run_migrations()


async def run_migrations_online() -> None:
    settings = _migration_settings()
    if settings.database_schema == "auth":
        # Establish the schema before creating a connection whose default schema is auth.
        bootstrap = create_database_engine(
            settings.model_copy(update={"database_schema": "public"}),
            use_null_pool=True,
        )
        try:
            async with bootstrap.begin() as connection:
                await connection.execute(text("CREATE SCHEMA IF NOT EXISTS auth"))
        finally:
            await bootstrap.dispose()

    engine = create_database_engine(settings, use_null_pool=True)
    try:
        async with engine.connect() as connection:
            await connection.run_sync(do_run_migrations)
    finally:
        await engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    asyncio.run(run_migrations_online())
