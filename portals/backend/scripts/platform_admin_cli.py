# ruff: noqa: E402

from __future__ import annotations

import argparse
import asyncio
import getpass
import sys
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import Any, Never, TextIO
from uuid import uuid4

from asyncpg import PostgresError
from pydantic import ValidationError
from pydantic_settings import SettingsError
from sqlalchemy import text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC_ROOT = PROJECT_ROOT / "src"
LEGACY_PASSWORD_ERROR = (
    "The legacy --password option is disabled; use the masked prompt or "
    "--password-stdin."
)
PASSWORD_INPUT_TRANSPORT_MAX_LENGTH = 1024

EXIT_OK = 0
EXIT_INPUT = 2
EXIT_CONFIGURATION = 3
EXIT_DATABASE = 4
EXIT_OPERATION = 5

if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

import app.infrastructure.db.models  # noqa: F401
from app.common.api_errors import APIError
from app.infrastructure.audit.security_events import SecurityAuditEventWriter
from app.infrastructure.config.settings import Settings
from app.infrastructure.db.engine import create_database_engine
from app.infrastructure.db.schema import EXPECTED_SCHEMA_REVISION
from app.infrastructure.db.uow import SQLAlchemyUnitOfWork
from app.infrastructure.security.operator_identity import (
    OperatorIdentityError,
    require_operator_actor_ref,
)
from app.modules.admin.application.management_dto import (
    CreatePlatformAdminCommand,
    OperatorContext,
    ReplacePlatformAdminPasswordCommand,
)
from app.modules.admin.application.management_errors import (
    PlatformAdminIdentityInvariantError,
    PlatformAdminManagementError,
)
from app.modules.admin.application.management_service import (
    PlatformAdminManagementService,
)
from app.modules.admin.infrastructure.db.repository import SQLAlchemyAdminRepository


class PlatformAdminCLIInputError(ValueError):
    pass


class PlatformAdminCLISchemaError(RuntimeError):
    pass


class PlatformAdminCLIConfigurationError(RuntimeError):
    pass


class SafeArgumentParser(argparse.ArgumentParser):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        kwargs.setdefault("allow_abbrev", False)
        super().__init__(*args, **kwargs)

    def parse_args(
        self,
        args: Sequence[str] | None = None,
        namespace: Any = None,
    ) -> Any:
        arguments = list(args) if args is not None else sys.argv[1:]
        if _contains_legacy_password_option(arguments):
            self.error(LEGACY_PASSWORD_ERROR)
        return super().parse_args(arguments, namespace)

    def error(self, message: str) -> Never:
        if "--password" in message:
            message = LEGACY_PASSWORD_ERROR
        super().error(message)


def _add_env_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--env",
        choices=("dev", "test", "prod"),
        required=True,
        help=(
            "Required target environment: dev -> .env, test -> .env.test, "
            "prod -> .env.prod."
        ),
    )


def _add_password_input_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--password-stdin",
        action="store_true",
        help="Read exactly one newline-terminated password from non-TTY stdin.",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = SafeArgumentParser(
        description="Manage platform administrators through the application service."
    )
    subparsers = parser.add_subparsers(
        dest="command",
        required=True,
        parser_class=SafeArgumentParser,
    )

    create_parser = subparsers.add_parser("create", help="Create a platform admin.")
    _add_env_argument(create_parser)
    create_parser.add_argument("--email", required=True)
    create_parser.add_argument(
        "--role",
        choices=("platform_admin",),
        default="platform_admin",
    )
    _add_password_input_argument(create_parser)

    list_parser = subparsers.add_parser("list", help="List platform admins.")
    _add_env_argument(list_parser)

    set_password = subparsers.add_parser(
        "set-password",
        help="Replace a password and revoke all sessions.",
    )
    _add_env_argument(set_password)
    set_password.add_argument("--email", required=True)
    _add_password_input_argument(set_password)

    for action in ("block", "unblock", "archive"):
        lifecycle = subparsers.add_parser(
            action,
            help=f"{action.capitalize()} a platform admin.",
        )
        _add_env_argument(lifecycle)
        lifecycle.add_argument("--email", required=True)

    revoke = subparsers.add_parser(
        "revoke-sessions",
        help="Revoke every active session and login challenge for an admin.",
    )
    _add_env_argument(revoke)
    revoke.add_argument("--email", required=True)

    reset_totp = subparsers.add_parser(
        "reset-totp",
        help="Reset TOTP and revoke every active session for an admin.",
    )
    _add_env_argument(reset_totp)
    reset_totp.add_argument("--email", required=True)

    return parser


def resolve_env_file(env_name: str) -> Path:
    filenames = {"dev": ".env", "test": ".env.test", "prod": ".env.prod"}
    try:
        return PROJECT_ROOT / filenames[env_name]
    except KeyError as exc:
        raise PlatformAdminCLIInputError("Unsupported environment selection.") from exc


def build_settings(env_name: str) -> Settings:
    return Settings(
        app_env=env_name,
        _env_file=str(resolve_env_file(env_name)),
    )


def build_session_factory(
    env_name: str,
) -> tuple[async_sessionmaker[AsyncSession], AsyncEngine]:
    settings = build_settings(env_name)
    database_url = _validated_database_url(settings.database_url)
    engine = create_database_engine(
        settings,
        database_url=database_url,
        use_null_pool=True,
    )
    return (
        async_sessionmaker(
            bind=engine,
            class_=AsyncSession,
            expire_on_commit=False,
            autoflush=False,
        ),
        engine,
    )


def _validated_database_url(value: str) -> URL:
    try:
        database_url = make_url(value)
    except (ArgumentError, TypeError) as exc:
        raise PlatformAdminCLIConfigurationError(
            "The selected environment has an invalid database URL."
        ) from exc
    if database_url.drivername != "postgresql+asyncpg" or not database_url.database:
        raise PlatformAdminCLIConfigurationError(
            "The selected environment requires a postgresql+asyncpg database URL."
        )
    return database_url


def read_password(
    *,
    password_stdin: bool,
    stdin: TextIO | None = None,
) -> str:
    input_stream = stdin or sys.stdin
    if password_stdin:
        if input_stream.isatty():
            raise PlatformAdminCLIInputError(
                "--password-stdin requires redirected non-TTY stdin."
            )
        try:
            payload = input_stream.read(PASSWORD_INPUT_TRANSPORT_MAX_LENGTH + 3)
        except OSError as exc:
            raise PlatformAdminCLIInputError(
                "Password stdin input could not be read."
            ) from exc
        if len(payload) > PASSWORD_INPUT_TRANSPORT_MAX_LENGTH + 2:
            raise PlatformAdminCLIInputError("Password stdin input is invalid.")
        if not payload.endswith("\n") or payload.count("\n") != 1:
            raise PlatformAdminCLIInputError(
                "Password stdin input must be exactly one newline-terminated line."
            )
        password = payload[:-1]
        if password.endswith("\r"):
            password = password[:-1]
        if len(password) > PASSWORD_INPUT_TRANSPORT_MAX_LENGTH:
            raise PlatformAdminCLIInputError("Password stdin input is invalid.")
        return password
    if not input_stream.isatty():
        raise PlatformAdminCLIInputError(
            "Interactive password input requires a TTY; use --password-stdin."
        )
    try:
        password = getpass.getpass("Password: ")
    except (EOFError, OSError) as exc:
        raise PlatformAdminCLIInputError(
            "Interactive password input could not be read."
        ) from exc
    if len(password) > PASSWORD_INPUT_TRANSPORT_MAX_LENGTH:
        raise PlatformAdminCLIInputError("Password input is too large.")
    return password


async def ensure_admin_schema(session: AsyncSession) -> None:
    try:
        result = await session.execute(
            text(
                "SELECT to_regclass('admin_users'), "
                "to_regclass('auth_hub_accounts'), "
                "to_regclass('auth_sessions'), "
                "to_regclass('security_audit_events'), "
                "to_regclass('admin_totp_enrollments'), "
                "to_regclass('admin_totp_login_challenges'), "
                "(SELECT array_agg(version_num ORDER BY version_num) "
                "FROM alembic_version)"
            )
        )
    except SQLAlchemyError as exc:
        raise PlatformAdminCLISchemaError(
            "Platform Admin schema is not ready. Set "
            "OTC_MIGRATION_ENVIRONMENT to the same value as --env, then "
            "run `poetry run alembic upgrade head`."
        ) from exc
    *tables, revisions = result.one()
    if any(table is None for table in tables) or tuple(revisions or ()) != (
        EXPECTED_SCHEMA_REVISION,
    ):
        raise PlatformAdminCLISchemaError(
            "Platform Admin schema is not ready. Set "
            "OTC_MIGRATION_ENVIRONMENT to the same value as --env, then "
            "run `poetry run alembic upgrade head`."
        )


async def execute(args: argparse.Namespace, *, correlation_id: str) -> None:
    session_factory, engine = build_session_factory(args.env)
    try:
        async with session_factory() as session:
            await ensure_admin_schema(session)
            settings = build_settings(args.env)
            service = PlatformAdminManagementService(
                repository=SQLAlchemyAdminRepository(session, settings=settings),
                unit_of_work=SQLAlchemyUnitOfWork(session),
                audit_writer=SecurityAuditEventWriter(session),
            )
            await _dispatch(
                args,
                service=service,
                context=OperatorContext(
                    environment=args.env,
                    correlation_id=correlation_id,
                    actor_ref=require_operator_actor_ref(),
                ),
            )
    finally:
        await engine.dispose()


async def _dispatch(
    args: argparse.Namespace,
    *,
    service: PlatformAdminManagementService,
    context: OperatorContext,
) -> None:
    if args.command == "create":
        admin = await service.create_admin(
            CreatePlatformAdminCommand(
                email=args.email,
                password=read_password(password_stdin=args.password_stdin),
                role=args.role,
                context=context,
            )
        )
        print(
            f"admin_id={admin.id} role={admin.role} status={admin.status} "
            f"correlation_id={context.correlation_id}"
        )
        return
    if args.command == "list":
        for admin in await service.list_admins():
            print(
                f"admin_id={admin.id} email={admin.email} role={admin.role} "
                f"status={admin.status} "
                f"last_login_at={_format_optional_datetime(admin.last_login_at)}"
            )
        return
    if args.command == "set-password":
        replacement = await service.replace_password(
            ReplacePlatformAdminPasswordCommand(
                email=args.email,
                password=read_password(password_stdin=args.password_stdin),
                context=context,
            )
        )
        print(
            f"admin_id={replacement.admin.id} status={replacement.admin.status} "
            f"revoked_sessions={replacement.revoked_sessions} "
            f"correlation_id={context.correlation_id}"
        )
        return
    if args.command in {"block", "unblock", "archive"}:
        lifecycle = await service.transition_status(
            email=args.email,
            action=args.command,
            context=context,
        )
        print(
            f"admin_id={lifecycle.admin.id} status={lifecycle.admin.status} "
            f"changed={str(lifecycle.changed).lower()} "
            f"revoked_sessions={lifecycle.revoked_sessions} "
            f"correlation_id={context.correlation_id}"
        )
        return
    if args.command == "revoke-sessions":
        revocation = await service.revoke_sessions(
            email=args.email,
            context=context,
        )
        print(
            f"admin_id={revocation.admin.id} "
            f"revoked_sessions={revocation.revoked_sessions} "
            f"correlation_id={context.correlation_id}"
        )
        return
    if args.command == "reset-totp":
        reset = await service.reset_totp(
            email=args.email,
            context=context,
        )
        print(
            f"admin_id={reset.admin.id} status=disabled "
            f"revoked_sessions={reset.revoked_sessions} "
            f"correlation_id={context.correlation_id}"
        )
        return
    raise PlatformAdminCLIInputError("Unsupported platform admin command.")


def _format_optional_datetime(value: datetime | None) -> str:
    return value.isoformat() if value is not None else "none"


def _contains_legacy_password_option(arguments: Sequence[str]) -> bool:
    return any(
        argument == "--password" or argument.startswith("--password=")
        for argument in arguments
    )


def _safe_error(*, code: str, correlation_id: str) -> None:
    print(f"error_code={code} correlation_id={correlation_id}", file=sys.stderr)


def main(argv: Sequence[str] | None = None) -> int:
    arguments = list(argv) if argv is not None else sys.argv[1:]
    correlation_id = str(uuid4())
    if _contains_legacy_password_option(arguments):
        print(
            f"{LEGACY_PASSWORD_ERROR} correlation_id={correlation_id}",
            file=sys.stderr,
        )
        return EXIT_INPUT
    args = build_parser().parse_args(arguments)
    try:
        asyncio.run(execute(args, correlation_id=correlation_id))
    except PlatformAdminCLIInputError:
        _safe_error(code="cli_input_error", correlation_id=correlation_id)
        return EXIT_INPUT
    except (
        PlatformAdminCLIConfigurationError,
        OperatorIdentityError,
        ValidationError,
        SettingsError,
    ):
        _safe_error(code="configuration_error", correlation_id=correlation_id)
        return EXIT_CONFIGURATION
    except PlatformAdminCLISchemaError:
        _safe_error(code="schema_not_ready", correlation_id=correlation_id)
        return EXIT_DATABASE
    except (SQLAlchemyError, PostgresError, OSError):
        _safe_error(code="database_error", correlation_id=correlation_id)
        return EXIT_DATABASE
    except (
        PlatformAdminManagementError,
        PlatformAdminIdentityInvariantError,
        APIError,
        RuntimeError,
    ) as exc:
        code = (
            exc.code
            if isinstance(exc, PlatformAdminManagementError)
            else "platform_admin_operation_failed"
        )
        _safe_error(code=code, correlation_id=correlation_id)
        return EXIT_OPERATION
    except Exception:
        _safe_error(
            code="platform_admin_operation_failed",
            correlation_id=correlation_id,
        )
        return EXIT_OPERATION
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
