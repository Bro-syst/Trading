# ruff: noqa: E402

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Sequence
from datetime import timedelta
from pathlib import Path
from typing import Never

from asyncpg import PostgresError
from pydantic import ValidationError
from pydantic_settings import SettingsError
from sqlalchemy import text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC_ROOT = PROJECT_ROOT / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

import app.infrastructure.db.models  # noqa: F401
from app.infrastructure.config.settings import Settings
from app.infrastructure.db.auth_retention import (
    AuthRetentionCounts,
    SQLAlchemyAuthRetentionRepository,
)
from app.infrastructure.db.engine import create_database_engine
from app.infrastructure.db.schema import EXPECTED_SCHEMA_REVISION

EXIT_OK = 0
EXIT_INPUT = 2
EXIT_CONFIGURATION = 3
EXIT_DATABASE = 4


class AuthRetentionConfigurationError(RuntimeError):
    pass


class SafeArgumentParser(argparse.ArgumentParser):
    def error(self, _message: str) -> Never:
        super().error("Invalid command arguments.")


def build_parser() -> argparse.ArgumentParser:
    parser = SafeArgumentParser(
        description="Count or prune terminal authentication records safely.",
        allow_abbrev=False,
    )
    parser.add_argument(
        "--env",
        choices=("dev", "test", "prod"),
        required=True,
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--apply", action="store_true")
    return parser


def _settings(env_name: str) -> Settings:
    env_file = PROJECT_ROOT / {
        "dev": ".env",
        "test": ".env.test",
        "prod": ".env.prod",
    }[env_name]
    return Settings(app_env=env_name, _env_file=str(env_file))


def _validated_database_url(value: str) -> URL:
    try:
        database_url = make_url(value)
    except (ArgumentError, TypeError) as exc:
        raise AuthRetentionConfigurationError(
            "The selected environment has an invalid database URL."
        ) from exc
    if database_url.drivername != "postgresql+asyncpg" or not database_url.database:
        raise AuthRetentionConfigurationError(
            "The selected environment requires a postgresql+asyncpg database URL."
        )
    return database_url


def _session_factory(
    settings: Settings,
) -> tuple[async_sessionmaker[AsyncSession], AsyncEngine]:
    engine = create_database_engine(
        settings,
        database_url=_validated_database_url(settings.database_url),
        use_null_pool=True,
    )
    return (
        async_sessionmaker(
            engine,
            class_=AsyncSession,
            expire_on_commit=False,
            autoflush=False,
        ),
        engine,
    )


async def _ensure_schema(session_factory: async_sessionmaker[AsyncSession]) -> None:
    async with session_factory() as session:
        revisions = (
            await session.execute(
                text("SELECT array_agg(version_num ORDER BY version_num) FROM alembic_version")
            )
        ).scalar_one()
    if tuple(revisions or ()) != (EXPECTED_SCHEMA_REVISION,):
        raise AuthRetentionConfigurationError(
            "Authentication-retention schema is not ready. Set "
            "OTC_MIGRATION_ENVIRONMENT to the same value as --env, then "
            "run `poetry run alembic upgrade head`."
        )


async def execute(args: argparse.Namespace) -> None:
    settings = _settings(args.env)
    session_factory, engine = _session_factory(settings)
    try:
        await _ensure_schema(session_factory)
        async with session_factory() as session:
            repository = SQLAlchemyAuthRetentionRepository(session)
            database_now = await repository.database_now()
            cutoff = database_now - timedelta(days=settings.auth_retention_days)
            if args.dry_run:
                counts = await repository.count_eligible(cutoff=cutoff)
                _print_counts(
                    mode="dry-run",
                    counts=counts,
                    remaining=counts.total > 0,
                )
                return

        total = AuthRetentionCounts()
        remaining = False
        for _batch_number in range(settings.auth_prune_max_batches):
            async with session_factory() as session:
                async with session.begin():
                    batch = await SQLAlchemyAuthRetentionRepository(session).prune_batch(
                        cutoff=cutoff,
                        batch_size=settings.auth_prune_batch_size,
                    )
            if batch.total == 0:
                remaining = False
                break
            total = total.plus(batch)
        else:
            remaining = True
        _print_counts(mode="apply", counts=total, remaining=remaining)
    finally:
        await engine.dispose()


def _print_counts(
    *,
    mode: str,
    counts: AuthRetentionCounts,
    remaining: bool,
) -> None:
    fields = " ".join(
        f"{key}={value}" for key, value in counts.as_dict().items()
    )
    print(
        f"mode={mode} {fields} total={counts.total} "
        f"remaining={'true' if remaining else 'false'}"
    )


def _safe_error(code: str) -> None:
    print(f"error_code={code}", file=sys.stderr)


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        asyncio.run(execute(args))
    except (ValidationError, SettingsError, AuthRetentionConfigurationError):
        _safe_error("configuration_error")
        return EXIT_CONFIGURATION
    except (SQLAlchemyError, PostgresError, OSError):
        _safe_error("database_error")
        return EXIT_DATABASE
    except KeyboardInterrupt:
        return EXIT_OK
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
