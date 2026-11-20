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
from uuid import UUID, uuid4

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
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

import app.infrastructure.db.models  # noqa: F401
from app.infrastructure.audit.security_events import SecurityAuditEventWriter
from app.infrastructure.config.settings import Settings
from app.infrastructure.db.engine import create_database_engine
from app.infrastructure.db.schema import EXPECTED_SCHEMA_REVISION
from app.infrastructure.db.uow import SQLAlchemyUnitOfWork
from app.modules.client_iam.application.dto import (
    AddClientUserCommand,
    CreateClientAccountCommand,
    OperatorContext,
    ReplaceClientPasswordCommand,
)
from app.modules.client_iam.application.errors import ClientIAMError
from app.modules.client_iam.application.service import ClientIAMService
from app.modules.client_iam.application.totp_service import ClientTOTPService
from app.modules.client_iam.infrastructure.db.repository import (
    SQLAlchemyClientIAMRepository,
)
from app.modules.client_iam.infrastructure.db.totp_repository import (
    SQLAlchemyClientTOTPRepository,
)


class ClientCLIInputError(ValueError):
    pass


class ClientCLISchemaError(RuntimeError):
    pass


class ClientCLIConfigurationError(RuntimeError):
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
        safe_message = (
            LEGACY_PASSWORD_ERROR
            if "--password" in message
            else "Invalid command arguments."
        )
        super().error(safe_message)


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
        help="Read one newline-terminated password from stdin.",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = SafeArgumentParser(
        description="Manage Client Portal accounts and users safely."
    )
    subparsers = parser.add_subparsers(
        dest="command",
        required=True,
        parser_class=SafeArgumentParser,
    )

    create_account = subparsers.add_parser(
        "create-account",
        help="Create a Client account and its first client_admin.",
    )
    _add_env_argument(create_account)
    create_account.add_argument("--email", required=True)
    _add_password_input_argument(create_account)

    add_user = subparsers.add_parser("add-user", help="Add a user to an active account.")
    _add_env_argument(add_user)
    add_user.add_argument("--account-id", type=UUID, required=True)
    add_user.add_argument("--email", required=True)
    add_user.add_argument(
        "--role",
        choices=("client_admin", "client_user"),
        required=True,
    )
    _add_password_input_argument(add_user)

    list_accounts = subparsers.add_parser("list-accounts", help="List Client accounts.")
    _add_env_argument(list_accounts)

    list_users = subparsers.add_parser("list-users", help="List users in one account.")
    _add_env_argument(list_users)
    list_users.add_argument("--account-id", type=UUID, required=True)

    set_password = subparsers.add_parser(
        "set-password",
        help="Replace one user's password and revoke all of their sessions.",
    )
    _add_env_argument(set_password)
    set_password.add_argument("--user-id", type=UUID, required=True)
    _add_password_input_argument(set_password)

    for resource in ("account", "user"):
        id_flag = f"--{resource}-id"
        id_dest = f"{resource}_id"
        for action in ("block", "unblock", "archive"):
            lifecycle = subparsers.add_parser(
                f"{action}-{resource}",
                help=f"{action.capitalize()} a Client {resource}.",
            )
            _add_env_argument(lifecycle)
            lifecycle.add_argument(id_flag, dest=id_dest, type=UUID, required=True)

    revoke = subparsers.add_parser(
        "revoke-sessions",
        help="Revoke all Client sessions for one account or user.",
    )
    _add_env_argument(revoke)
    revoke_target = revoke.add_mutually_exclusive_group(required=True)
    revoke_target.add_argument("--account-id", type=UUID)
    revoke_target.add_argument("--user-id", type=UUID)

    reset_totp = subparsers.add_parser(
        "reset-totp",
        help="Reset one user's Client TOTP state and revoke all sessions.",
    )
    _add_env_argument(reset_totp)
    reset_totp.add_argument("--user-id", type=UUID, required=True)

    return parser


def resolve_env_file(env_name: str) -> Path:
    return PROJECT_ROOT / {
        "dev": ".env",
        "test": ".env.test",
        "prod": ".env.prod",
    }[env_name]


def build_settings(env_name: str) -> Settings:
    return Settings(app_env=env_name, _env_file=str(resolve_env_file(env_name)))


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
        async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False),
        engine,
    )


def _validated_database_url(value: str) -> URL:
    try:
        database_url = make_url(value)
    except (ArgumentError, TypeError) as exc:
        raise ClientCLIConfigurationError(
            "The selected environment has an invalid database URL."
        ) from exc
    if database_url.drivername != "postgresql+asyncpg" or not database_url.database:
        raise ClientCLIConfigurationError(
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
        value = input_stream.readline()
        if not value.endswith("\n"):
            raise ClientCLIInputError(
                "Password stdin input must be one newline-terminated line."
            )
        return value[:-1].removesuffix("\r")
    if not input_stream.isatty():
        raise ClientCLIInputError(
            "Interactive password input requires a TTY; use --password-stdin."
        )
    return getpass.getpass("Password: ")


async def ensure_client_schema(session: AsyncSession) -> None:
    try:
        result = await session.execute(
            text(
                "SELECT to_regclass('client_accounts'), "
                "to_regclass('client_users'), "
                "to_regclass('client_totp_enrollments'), "
                "to_regclass('client_totp_login_challenges'), "
                "(SELECT array_agg(version_num ORDER BY version_num) "
                "FROM alembic_version)"
            )
        )
    except SQLAlchemyError as exc:
        raise ClientCLISchemaError(
            "Client IAM schema is not ready. Set "
            "OTC_MIGRATION_ENVIRONMENT to the same value as --env, then "
            "run `poetry run alembic upgrade head`."
        ) from exc
    account_table, user_table, enrollment_table, challenge_table, revisions = result.one()
    if (
        account_table is None
        or user_table is None
        or enrollment_table is None
        or challenge_table is None
        or tuple(revisions or ()) != (EXPECTED_SCHEMA_REVISION,)
    ):
        raise ClientCLISchemaError(
            "Client IAM schema is not ready. Set "
            "OTC_MIGRATION_ENVIRONMENT to the same value as --env, then "
            "run `poetry run alembic upgrade head`."
        )


async def execute(args: argparse.Namespace, *, correlation_id: str) -> None:
    session_factory, engine = build_session_factory(args.env)
    try:
        async with session_factory() as session:
            await ensure_client_schema(session)
            settings = build_settings(args.env)
            unit_of_work = SQLAlchemyUnitOfWork(session)
            audit_writer = SecurityAuditEventWriter(session)
            service = ClientIAMService(
                repository=SQLAlchemyClientIAMRepository(session),
                unit_of_work=unit_of_work,
                audit_writer=audit_writer,
            )
            totp_service = ClientTOTPService(
                settings=settings,
                repository=SQLAlchemyClientTOTPRepository(
                    session,
                    settings=settings,
                ),
                unit_of_work=unit_of_work,
                audit_writer=audit_writer,
            )
            await _dispatch(
                args,
                service=service,
                totp_service=totp_service,
                context=OperatorContext(env=args.env, correlation_id=correlation_id),
            )
    finally:
        await engine.dispose()


async def _dispatch(
    args: argparse.Namespace,
    *,
    service: ClientIAMService,
    context: OperatorContext,
    totp_service: ClientTOTPService | None = None,
) -> None:
    if args.command == "create-account":
        bootstrap = await service.create_account(
            CreateClientAccountCommand(
                email=args.email,
                password=read_password(password_stdin=args.password_stdin),
                context=context,
            )
        )
        print(
            f"account_id={bootstrap.account.id} user_id={bootstrap.first_user.id} "
            f"status={bootstrap.account.status}"
        )
        return
    if args.command == "add-user":
        user = await service.add_user(
            AddClientUserCommand(
                client_account_id=args.account_id,
                email=args.email,
                role_code=args.role,
                password=read_password(password_stdin=args.password_stdin),
                context=context,
            )
        )
        print(
            f"account_id={user.client_account_id} user_id={user.id} status={user.status}"
        )
        return
    if args.command == "list-accounts":
        for account in await service.list_accounts():
            print(
                f"account_id={account.id} status={account.status} "
                f"created_at={account.created_at.isoformat()} "
                f"updated_at={account.updated_at.isoformat()}"
            )
        return
    if args.command == "list-users":
        for user in await service.list_users(args.account_id):
            print(
                f"account_id={user.client_account_id} user_id={user.id} "
                f"email={user.email} role={user.role_code} status={user.status} "
                f"created_at={user.created_at.isoformat()} "
                f"updated_at={user.updated_at.isoformat()} "
                f"last_login_at={_format_optional_datetime(user.last_login_at)}"
            )
        return
    if args.command == "set-password":
        replacement = await service.replace_password(
            ReplaceClientPasswordCommand(
                client_user_id=args.user_id,
                password=read_password(password_stdin=args.password_stdin),
                context=context,
            )
        )
        print(
            f"user_id={replacement.user.id} status={replacement.user.status} "
            f"revoked_sessions={replacement.revoked_sessions}"
        )
        return
    if args.command in {
        "block-account",
        "unblock-account",
        "archive-account",
    }:
        action = args.command.removesuffix("-account")
        lifecycle = await service.transition_account(
            account_id=args.account_id,
            action=action,
            context=context,
        )
        print(
            f"account_id={lifecycle.target_id} status={lifecycle.status} "
            f"revoked_sessions={lifecycle.revoked_sessions}"
        )
        return
    if args.command in {"block-user", "unblock-user", "archive-user"}:
        action = args.command.removesuffix("-user")
        lifecycle = await service.transition_user(
            user_id=args.user_id,
            action=action,
            context=context,
        )
        print(
            f"user_id={lifecycle.target_id} status={lifecycle.status} "
            f"revoked_sessions={lifecycle.revoked_sessions}"
        )
        return
    if args.command == "revoke-sessions":
        if args.account_id is not None:
            revocation = await service.revoke_account_sessions(
                account_id=args.account_id,
                context=context,
            )
            print(
                f"account_id={revocation.target_id} "
                f"revoked_sessions={revocation.revoked_sessions}"
            )
        else:
            revocation = await service.revoke_user_sessions(
                user_id=args.user_id,
                context=context,
            )
            print(
                f"user_id={revocation.target_id} "
                f"revoked_sessions={revocation.revoked_sessions}"
            )
        return
    if args.command == "reset-totp":
        if totp_service is None:
            raise RuntimeError("Client TOTP service is unavailable.")
        reset = await totp_service.reset_by_operator(args.user_id)
        print(
            f"user_id={reset.client_user_id} status=disabled "
            f"revoked_sessions={reset.revoked_sessions}"
        )
        return
    raise ClientCLIInputError("Unsupported Client IAM command.")


def _format_optional_datetime(value: datetime | None) -> str:
    return value.isoformat() if value is not None else "none"


def _contains_legacy_password_option(arguments: Sequence[str]) -> bool:
    return any(
        argument == "--password" or argument.startswith("--password=")
        for argument in arguments
    )


def main(argv: Sequence[str] | None = None) -> int:
    arguments = list(argv) if argv is not None else sys.argv[1:]
    correlation_id = uuid4().hex
    if _contains_legacy_password_option(arguments):
        print(
            f"{LEGACY_PASSWORD_ERROR} correlation_id={correlation_id}",
            file=sys.stderr,
        )
        return 2
    args = build_parser().parse_args(arguments)
    try:
        asyncio.run(execute(args, correlation_id=correlation_id))
    except (
        ClientCLIInputError,
        ClientCLIConfigurationError,
        ClientCLISchemaError,
        ClientIAMError,
    ) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except (
        SQLAlchemyError,
        PostgresError,
        OSError,
        ValidationError,
        SettingsError,
        RuntimeError,
    ):
        print(
            "Client IAM database operation failed. "
            f"correlation_id={correlation_id}",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
