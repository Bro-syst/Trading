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
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC_ROOT = PROJECT_ROOT / "src"

EXIT_OK = 0
EXIT_INPUT = 2
EXIT_CONFIGURATION = 3
EXIT_DATABASE = 4
EXIT_OPERATION = 5

if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

import app.infrastructure.db.models  # noqa: F401
from app.infrastructure.audit.security_events import (
    SecurityAuditEvent,
    SecurityAuditEventWriter,
)
from app.infrastructure.config.settings import Settings
from app.infrastructure.db.engine import create_database_engine
from app.infrastructure.db.schema import EXPECTED_SCHEMA_REVISION
from app.infrastructure.security.contours import PortalContour
from app.infrastructure.security.operator_identity import (
    OperatorIdentityError,
    require_operator_actor_ref,
)
from app.infrastructure.security.secret_protector import (
    SecretProtectionError,
    SecretProtector,
)
from app.infrastructure.security.totp_key_rotation import (
    TOTPSecretKeyRotationService,
    TOTPSecretRotationResult,
)


class TOTPKeyCLIConfigurationError(RuntimeError):
    pass


class TOTPKeyCLISchemaError(RuntimeError):
    pass


class SafeArgumentParser(argparse.ArgumentParser):
    def error(self, _message: str) -> Never:
        super().error("Invalid command arguments.")


def build_parser() -> argparse.ArgumentParser:
    parser = SafeArgumentParser(
        description="Inspect or atomically rotate encrypted TOTP secrets.",
        allow_abbrev=False,
    )
    subparsers = parser.add_subparsers(
        dest="command",
        required=True,
        parser_class=SafeArgumentParser,
    )
    for command in ("status", "rotate"):
        command_parser = subparsers.add_parser(
            command,
            allow_abbrev=False,
        )
        command_parser.add_argument(
            "--env",
            choices=("dev", "test", "prod"),
            required=True,
        )
    return parser


def resolve_env_file(env_name: str) -> Path:
    return PROJECT_ROOT / {"dev": ".env", "test": ".env.test", "prod": ".env.prod"}[
        env_name
    ]


def build_settings(env_name: str) -> Settings:
    return Settings(app_env=env_name, _env_file=str(resolve_env_file(env_name)))


def build_session_factory(
    settings: Settings,
) -> tuple[async_sessionmaker[AsyncSession], AsyncEngine]:
    try:
        database_url = make_url(settings.database_url)
    except (ArgumentError, TypeError) as exc:
        raise TOTPKeyCLIConfigurationError(
            "The selected environment has an invalid database URL."
        ) from exc
    if database_url.drivername != "postgresql+asyncpg" or not database_url.database:
        raise TOTPKeyCLIConfigurationError(
            "The selected environment requires a postgresql+asyncpg database URL."
        )
    engine = create_database_engine(
        settings,
        database_url=database_url,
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


async def ensure_schema(session: AsyncSession) -> None:
    try:
        row = (
            await session.execute(
                text(
                    "SELECT to_regclass('admin_users'), "
                    "to_regclass('admin_totp_enrollments'), "
                    "to_regclass('client_users'), "
                    "to_regclass('client_totp_enrollments'), "
                    "to_regclass('security_audit_events'), "
                    "(SELECT array_agg(version_num ORDER BY version_num) "
                    "FROM alembic_version)"
                )
            )
        ).one()
    except SQLAlchemyError as exc:
        raise TOTPKeyCLISchemaError(
            "TOTP encryption schema is not ready. Set "
            "OTC_MIGRATION_ENVIRONMENT to the same value as --env, then "
            "run `poetry run alembic upgrade head`."
        ) from exc
    *tables, revisions = row
    if any(table is None for table in tables) or tuple(revisions or ()) != (
        EXPECTED_SCHEMA_REVISION,
    ):
        raise TOTPKeyCLISchemaError(
            "TOTP encryption schema is not ready. Set "
            "OTC_MIGRATION_ENVIRONMENT to the same value as --env, then "
            "run `poetry run alembic upgrade head`."
        )


async def execute(args: argparse.Namespace, *, correlation_id: str) -> None:
    operator_actor_ref = require_operator_actor_ref()
    settings = build_settings(args.env)
    session_factory, engine = build_session_factory(settings)
    try:
        async with session_factory() as session:
            async with session.begin():
                await ensure_schema(session)
                protector = SecretProtector(settings)
                service = TOTPSecretKeyRotationService(session, protector)
                if args.command == "status":
                    result = await service.inspect()
                elif args.command == "rotate":
                    result = await service.rotate()
                    await SecurityAuditEventWriter(session).write(
                        SecurityAuditEvent(
                            event_type="operator.totp_secrets.rotated",
                            metadata={
                                "actor_kind": "operator",
                                "actor_ref": operator_actor_ref,
                                "contour_scope": [
                                    PortalContour.ADMIN_PANEL.value,
                                    PortalContour.CLIENT_PANEL.value,
                                ],
                                "environment": args.env,
                                "active_encryption_id": protector.active_key_id,
                                "scanned": result.scanned,
                                "rotated": result.rotated,
                                "correlation_id": correlation_id,
                                "result": "succeeded",
                            },
                        )
                    )
                else:  # pragma: no cover - argparse owns this invariant
                    raise RuntimeError("Unsupported TOTP key operation.")
        _print_result(
            result,
            command=args.command,
            active_encryption_id=protector.active_key_id,
            correlation_id=correlation_id,
        )
    finally:
        await engine.dispose()


def _print_result(
    result: TOTPSecretRotationResult,
    *,
    command: str,
    active_encryption_id: str,
    correlation_id: str,
) -> None:
    print(
        f"operation={command} scanned={result.scanned} rotated={result.rotated} "
        f"active_encryption_id={active_encryption_id} correlation_id={correlation_id}"
    )
    for table in result.tables:
        print(
            f"table={table.table_name} scanned={table.scanned} rotated={table.rotated}"
        )


def _safe_error(*, code: str, correlation_id: str) -> None:
    print(f"error_code={code} correlation_id={correlation_id}", file=sys.stderr)


def main(argv: Sequence[str] | None = None) -> int:
    correlation_id = str(uuid4())
    try:
        args = build_parser().parse_args(argv)
        asyncio.run(execute(args, correlation_id=correlation_id))
    except (
        SettingsError,
        ValidationError,
        TOTPKeyCLIConfigurationError,
        OperatorIdentityError,
    ):
        _safe_error(code="configuration_error", correlation_id=correlation_id)
        return EXIT_CONFIGURATION
    except (PostgresError, SQLAlchemyError, TOTPKeyCLISchemaError, OSError):
        _safe_error(code="database_error", correlation_id=correlation_id)
        return EXIT_DATABASE
    except (SecretProtectionError, RuntimeError):
        _safe_error(code="operation_failed", correlation_id=correlation_id)
        return EXIT_OPERATION
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
