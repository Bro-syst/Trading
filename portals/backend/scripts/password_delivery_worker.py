# ruff: noqa: E402

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Never
from uuid import uuid4

from asyncpg import PostgresError
from pydantic import ValidationError
from pydantic_settings import SettingsError
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC_ROOT = PROJECT_ROOT / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

import app.infrastructure.db.models  # noqa: F401
from app.infrastructure.config.settings import Settings
from app.infrastructure.db.engine import create_database_engine
from app.infrastructure.db.schema import EXPECTED_SCHEMA_REVISION
from app.infrastructure.email.contracts import EmailProviderError
from app.infrastructure.email.runner import (
    PasswordDeliveryBatchError,
    PasswordDeliveryRunner,
)
from app.infrastructure.email.smtp_provider import SMTPEmailProvider
from app.infrastructure.observability.events import configure_operational_logging

EXIT_OK = 0
EXIT_INPUT = 2
EXIT_CONFIGURATION = 3
EXIT_DATABASE = 4
EXIT_OPERATION = 5


class WorkerConfigurationError(RuntimeError):
    pass


class SafeArgumentParser(argparse.ArgumentParser):
    def error(self, _message: str) -> Never:
        super().error("Invalid command arguments.")


def build_parser() -> argparse.ArgumentParser:
    parser = SafeArgumentParser(
        description="Run the protected password-delivery outbox worker.",
        allow_abbrev=False,
    )
    subparsers = parser.add_subparsers(
        dest="command",
        required=True,
        parser_class=SafeArgumentParser,
    )
    for command in ("run-once", "run"):
        command_parser = subparsers.add_parser(command, allow_abbrev=False)
        command_parser.add_argument(
            "--env",
            choices=("dev", "test", "prod"),
            required=True,
        )
    return parser


def _settings(env_name: str) -> Settings:
    env_file = PROJECT_ROOT / {"dev": ".env", "test": ".env.test", "prod": ".env.prod"}[
        env_name
    ]
    return Settings(app_env=env_name, _env_file=str(env_file))


def _session_factory(
    settings: Settings,
    *,
    use_null_pool: bool | None = None,
) -> tuple[async_sessionmaker[AsyncSession], AsyncEngine]:
    try:
        url = make_url(settings.database_url)
    except (ArgumentError, TypeError) as exc:
        raise WorkerConfigurationError("Invalid worker database URL.") from exc
    if url.drivername != "postgresql+asyncpg" or not url.database:
        raise WorkerConfigurationError("Worker requires a PostgreSQL database URL.")
    engine = create_database_engine(
        settings,
        database_url=url,
        use_null_pool=use_null_pool,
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
    from sqlalchemy import text

    async with session_factory() as session:
        revision = (
            await session.execute(
                text(
                    "SELECT CASE WHEN to_regclass('email_outbox_messages') "
                    "IS NULL THEN NULL ELSE "
                    "(SELECT array_agg(version_num ORDER BY version_num) "
                    "FROM alembic_version) END"
                )
            )
        ).scalar_one()
    if tuple(revision or ()) != (EXPECTED_SCHEMA_REVISION,):
        raise WorkerConfigurationError(
            "Password-delivery schema is not ready. Set "
            "OTC_MIGRATION_ENVIRONMENT to the same value as --env, then "
            "run `poetry run alembic upgrade head`."
        )


async def execute(args: argparse.Namespace) -> None:
    settings = _settings(args.env)
    configure_operational_logging(settings.log_level)
    session_factory, engine = _session_factory(
        settings,
        use_null_pool=True if args.command == "run-once" else None,
    )
    try:
        await _ensure_schema(session_factory)
        runner = PasswordDeliveryRunner(
            settings=settings,
            session_factory=session_factory,
            provider=SMTPEmailProvider(settings),
            worker_id=f"password-delivery-{uuid4()}",
        )
        while True:
            result = await runner.run_once()
            print(
                f"claimed={result.claimed} sent={result.sent} "
                f"retried={result.retried} dead_lettered={result.dead_lettered}"
            )
            if args.command == "run-once":
                return
            await asyncio.sleep(settings.email_delivery_poll_seconds)
    finally:
        await engine.dispose()


def _safe_error(code: str) -> None:
    print(f"error_code={code}", file=sys.stderr)


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        asyncio.run(execute(args))
    except (ValidationError, SettingsError, WorkerConfigurationError):
        _safe_error("configuration_error")
        return EXIT_CONFIGURATION
    except (SQLAlchemyError, PostgresError, OSError):
        _safe_error("database_error")
        return EXIT_DATABASE
    except EmailProviderError:
        _safe_error("provider_error")
        return EXIT_OPERATION
    except PasswordDeliveryBatchError:
        _safe_error("internal_error")
        return EXIT_OPERATION
    except KeyboardInterrupt:
        return EXIT_OK
    except Exception:
        # This is the final process boundary. Unexpected exception text may
        # contain provider or message data and must never reach stderr.
        _safe_error("internal_error")
        return EXIT_OPERATION
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
