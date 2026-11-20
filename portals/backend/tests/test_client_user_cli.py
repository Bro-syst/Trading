from __future__ import annotations

import importlib
import io
import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from asyncpg import PostgresError
from pydantic import ValidationError
from pydantic_settings import SettingsError
from sqlalchemy.engine import URL
from sqlalchemy.exc import SQLAlchemyError

from app.modules.client_iam.application.dto import (
    ClientAccount,
    ClientAccountBootstrap,
    ClientUser,
    LifecycleResult,
    PasswordReplacementResult,
    SessionRevocationResult,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 8, 27, tzinfo=UTC)

if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


def _load_script():
    return importlib.import_module("scripts.client_user_cli")


def _account():
    return ClientAccount(id=uuid4(), status="active", created_at=NOW, updated_at=NOW)


def _user(account_id):
    return ClientUser(
        id=uuid4(),
        client_account_id=account_id,
        email="client@example.test",
        email_normalized="client@example.test",
        role_code="client_admin",
        status="active",
        failed_login_attempts=0,
        locked_until=None,
        last_login_at=None,
        created_at=NOW,
        updated_at=NOW,
    )


class FakeService:
    def __init__(self) -> None:
        self.account = _account()
        self.user = _user(self.account.id)
        self.calls = []

    async def create_account(self, command):
        self.calls.append(("create_account", command))
        return ClientAccountBootstrap(self.account, self.user)

    async def add_user(self, command):
        self.calls.append(("add_user", command))
        return self.user

    async def list_accounts(self):
        self.calls.append(("list_accounts", None))
        return [self.account]

    async def list_users(self, account_id):
        self.calls.append(("list_users", account_id))
        return [self.user]

    async def replace_password(self, command):
        self.calls.append(("replace_password", command))
        return PasswordReplacementResult(self.user, 2)

    async def transition_account(self, **kwargs):
        self.calls.append(("transition_account", kwargs))
        return LifecycleResult(kwargs["account_id"], "blocked", 3, True)

    async def transition_user(self, **kwargs):
        self.calls.append(("transition_user", kwargs))
        return LifecycleResult(kwargs["user_id"], "blocked", 1, True)

    async def revoke_account_sessions(self, **kwargs):
        self.calls.append(("revoke_account_sessions", kwargs))
        return SessionRevocationResult(kwargs["account_id"], 4)

    async def revoke_user_sessions(self, **kwargs):
        self.calls.append(("revoke_user_sessions", kwargs))
        return SessionRevocationResult(kwargs["user_id"], 1)


class FakeTOTPService:
    def __init__(self) -> None:
        self.calls = []

    async def reset_by_operator(self, user_id):
        self.calls.append(user_id)
        return SimpleNamespace(client_user_id=user_id, revoked_sessions=5)


def test_parser_exposes_exact_s3_plus_s5_commands_and_requires_explicit_env() -> None:
    module = _load_script()
    parser = module.build_parser()
    account_id = str(uuid4())
    user_id = str(uuid4())
    valid = {
        "create-account": ["--env", "test", "--email", "owner@example.test"],
        "add-user": [
            "--env",
            "test",
            "--account-id",
            account_id,
            "--email",
            "staff@example.test",
            "--role",
            "client_user",
        ],
        "list-accounts": ["--env", "dev"],
        "list-users": ["--env", "test", "--account-id", account_id],
        "set-password": ["--env", "test", "--user-id", user_id],
        "block-account": ["--env", "test", "--account-id", account_id],
        "unblock-account": ["--env", "test", "--account-id", account_id],
        "archive-account": ["--env", "test", "--account-id", account_id],
        "block-user": ["--env", "test", "--user-id", user_id],
        "unblock-user": ["--env", "test", "--user-id", user_id],
        "archive-user": ["--env", "test", "--user-id", user_id],
        "revoke-sessions": ["--env", "test", "--user-id", user_id],
        "reset-totp": ["--env", "test", "--user-id", user_id],
    }

    for command, arguments in valid.items():
        assert parser.parse_args([command, *arguments]).command == command

    with pytest.raises(SystemExit) as missing_env:
        parser.parse_args(["list-accounts"])
    assert missing_env.value.code == 2
    with pytest.raises(SystemExit) as forbidden_password:
        parser.parse_args(
            [
                "create-account",
                "--env",
                "test",
                "--email",
                "owner@example.test",
                "--password",
                "leaked",
            ]
        )
    assert forbidden_password.value.code == 2


def test_legacy_password_and_abbreviated_arguments_are_rejected_without_echo(
    capsys: pytest.CaptureFixture[str],
) -> None:
    module = _load_script()
    parser = module.build_parser()
    marker = "client-cli-argv-secret-marker"

    assert parser.allow_abbrev is False
    for legacy_arguments in (
        ["--password", marker],
        [f"--password={marker}"],
    ):
        with pytest.raises(SystemExit) as exc_info:
            parser.parse_args(
                [
                    "create-account",
                    "--env",
                    "test",
                    "--email",
                    "owner@example.test",
                    *legacy_arguments,
                ]
            )
        assert exc_info.value.code == 2
        captured = capsys.readouterr()
        assert module.LEGACY_PASSWORD_ERROR in captured.err
        assert marker not in captured.err

    with pytest.raises(SystemExit) as abbreviated:
        parser.parse_args(
            [
                "create-account",
                "--env",
                "test",
                "--email",
                "owner@example.test",
                f"--pass={marker}",
            ]
        )
    assert abbreviated.value.code == 2
    captured = capsys.readouterr()
    assert "Invalid command arguments." in captured.err
    assert marker not in captured.err


def test_main_rejects_legacy_password_before_execution_without_echo(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    module = _load_script()
    marker = "client-cli-main-secret-marker"
    executed = False

    def forbidden_run(_coroutine):
        nonlocal executed
        executed = True
        raise AssertionError("legacy password input must not reach execution")

    monkeypatch.setattr(module.asyncio, "run", forbidden_run)
    for legacy_arguments in (
        ["--password", marker],
        [f"--password={marker}"],
    ):
        assert (
            module.main(
                [
                    "create-account",
                    "--env",
                    "test",
                    "--email",
                    "owner@example.test",
                    *legacy_arguments,
                ]
            )
            == 2
        )
        captured = capsys.readouterr()
        assert module.LEGACY_PASSWORD_ERROR in captured.err
        assert "correlation_id=" in captured.err
        assert marker not in captured.err

    assert executed is False


def test_revoke_parser_requires_exactly_one_target() -> None:
    module = _load_script()
    parser = module.build_parser()
    account_id = str(uuid4())
    user_id = str(uuid4())

    with pytest.raises(SystemExit) as missing:
        parser.parse_args(["revoke-sessions", "--env", "test"])
    assert missing.value.code == 2
    with pytest.raises(SystemExit) as both:
        parser.parse_args(
            [
                "revoke-sessions",
                "--env",
                "test",
                "--account-id",
                account_id,
                "--user-id",
                user_id,
            ]
        )
    assert both.value.code == 2


def test_password_input_is_newline_bounded_masked_and_non_tty_safe(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module = _load_script()

    assert (
        module.read_password(password_stdin=True, stdin=io.StringIO("StrongPass1\n"))
        == "StrongPass1"
    )
    with pytest.raises(module.ClientCLIInputError, match="newline-terminated"):
        module.read_password(password_stdin=True, stdin=io.StringIO("StrongPass1"))
    with pytest.raises(module.ClientCLIInputError, match="requires a TTY"):
        module.read_password(password_stdin=False, stdin=io.StringIO("StrongPass1\n"))

    tty = SimpleNamespace(isatty=lambda: True)
    monkeypatch.setattr(module.getpass, "getpass", lambda prompt: "MaskedPass1")
    assert module.read_password(password_stdin=False, stdin=tty) == "MaskedPass1"


@pytest.mark.asyncio
async def test_dispatch_covers_every_command_with_stable_safe_output(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    module = _load_script()
    parser = module.build_parser()
    service = FakeService()
    totp_service = FakeTOTPService()
    context = module.OperatorContext(env="test", correlation_id="cli-dispatch")
    account_id = str(service.account.id)
    user_id = str(service.user.id)
    command_lines = [
        [
            "create-account",
            "--env",
            "test",
            "--email",
            "owner@example.test",
            "--password-stdin",
        ],
        [
            "add-user",
            "--env",
            "test",
            "--account-id",
            account_id,
            "--email",
            "staff@example.test",
            "--role",
            "client_user",
            "--password-stdin",
        ],
        ["list-accounts", "--env", "test"],
        ["list-users", "--env", "test", "--account-id", account_id],
        [
            "set-password",
            "--env",
            "test",
            "--user-id",
            user_id,
            "--password-stdin",
        ],
        ["block-account", "--env", "test", "--account-id", account_id],
        ["unblock-account", "--env", "test", "--account-id", account_id],
        ["archive-account", "--env", "test", "--account-id", account_id],
        ["block-user", "--env", "test", "--user-id", user_id],
        ["unblock-user", "--env", "test", "--user-id", user_id],
        ["archive-user", "--env", "test", "--user-id", user_id],
        ["revoke-sessions", "--env", "test", "--account-id", account_id],
        ["revoke-sessions", "--env", "test", "--user-id", user_id],
        ["reset-totp", "--env", "test", "--user-id", user_id],
    ]
    monkeypatch.setattr(module.sys, "stdin", io.StringIO("StrongPass1\n" * 3))

    for command_line in command_lines:
        await module._dispatch(
            parser.parse_args(command_line),
            service=service,
            totp_service=totp_service,
            context=context,
        )

    output = capsys.readouterr().out
    assert "account_id=" in output
    assert "user_id=" in output
    assert "role=client_admin" in output
    assert "status=" in output
    assert "created_at=" in output and "updated_at=" in output
    assert "revoked_sessions=" in output
    assert "StrongPass1" not in output
    assert "hash" not in output
    assert "locked_until" not in output
    assert "failed_login_attempts" not in output
    assert totp_service.calls == [service.user.id]


class _SchemaResult:
    def __init__(self, row) -> None:
        self.row = row

    def one(self):
        return self.row


@pytest.mark.asyncio
async def test_schema_check_requires_one_exact_head_and_safely_maps_missing_schema() -> None:
    module = _load_script()

    class Session:
        def __init__(self, result=None, error=None) -> None:
            self.result = result
            self.error = error
            self.statements = []

        async def execute(self, statement):
            self.statements.append(str(statement))
            if self.error:
                raise self.error
            return _SchemaResult(self.result)

    ready = Session(
        (
            "client_accounts",
            "client_users",
            "client_totp_enrollments",
            "client_totp_login_challenges",
            ["0016_trading_workspace"],
        )
    )
    await module.ensure_client_schema(ready)
    assert "array_agg(version_num ORDER BY version_num)" in ready.statements[0]
    assert "LIMIT" not in ready.statements[0]

    invalid_revision_sets = (
        None,
        [],
        ["0010_client_totp_challenge"],
        ["0011_client_admin_idempotency"],
        ["0009_client_identity"],
        ["0013_totp_secret_aead", "orphan_parallel_head"],
        ["9999_arbitrary_head"],
    )
    for revisions in invalid_revision_sets:
        with pytest.raises(
            module.ClientCLISchemaError, match="alembic upgrade head"
        ) as exc_info:
            await module.ensure_client_schema(
                Session(
                    (
                        "client_accounts",
                        "client_users",
                        "client_totp_enrollments",
                        "client_totp_login_challenges",
                        revisions,
                    )
                )
            )
        assert "0010_client_totp_challenge" not in str(exc_info.value)
        assert "orphan_parallel_head" not in str(exc_info.value)
        assert "9999_arbitrary_head" not in str(exc_info.value)

    with pytest.raises(module.ClientCLISchemaError, match="alembic upgrade head"):
        await module.ensure_client_schema(
            Session(
                (
                    None,
                    "client_users",
                    "client_totp_enrollments",
                    "client_totp_login_challenges",
                    ["0016_trading_workspace"],
                )
            )
        )
    with pytest.raises(module.ClientCLISchemaError) as exc_info:
        await module.ensure_client_schema(
            Session(error=SQLAlchemyError("relation missing: raw-driver-secret"))
        )
    assert "raw-driver-secret" not in str(exc_info.value)


def test_settings_selection_is_explicit_and_has_no_default_env() -> None:
    module = _load_script()
    assert module.resolve_env_file("dev") == PROJECT_ROOT / ".env"
    assert module.resolve_env_file("test") == PROJECT_ROOT / ".env.test"
    assert module.resolve_env_file("prod") == PROJECT_ROOT / ".env.prod"
    assert module.build_settings("dev").app_env == "dev"
    assert module.build_settings("test").app_env == "test"


def test_prod_environment_is_explicitly_supported() -> None:
    module = _load_script()
    args = module.build_parser().parse_args(["list-accounts", "--env", "prod"])
    assert args.env == "prod"


@pytest.mark.parametrize(
    "database_url",
    [
        "not-a-url",
        "sqlite+aiosqlite:///tmp/test.db",
        "postgresql://user:password@localhost/database",
        "postgresql+asyncpg://user:password@localhost",
    ],
)
def test_database_url_validation_fails_before_engine_creation(
    monkeypatch: pytest.MonkeyPatch,
    database_url: str,
) -> None:
    module = _load_script()
    monkeypatch.setattr(
        module,
        "build_settings",
        lambda _env: module.Settings(
            app_env="dev",
            database_url=database_url,
            cookie_secure=False,
        ),
    )
    created = False

    def forbidden_engine(*_args, **_kwargs):
        nonlocal created
        created = True
        raise AssertionError("invalid URL must not reach engine creation")

    monkeypatch.setattr(module, "create_database_engine", forbidden_engine)
    with pytest.raises(module.ClientCLIConfigurationError):
        module.build_session_factory("prod")
    assert created is False


def test_session_factory_uses_validated_url_and_one_shot_pool(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module = _load_script()
    settings = module.Settings(
        app_env="dev",
        database_url="postgresql+asyncpg://user:password@localhost/database",
        cookie_secure=False,
    )
    engine = object()
    observed: dict[str, object] = {}
    monkeypatch.setattr(module, "build_settings", lambda _env: settings)

    def capture_engine(resolved_settings, *, database_url, use_null_pool):
        observed.update(
            settings=resolved_settings,
            database_url=database_url,
            use_null_pool=use_null_pool,
        )
        return engine

    monkeypatch.setattr(module, "create_database_engine", capture_engine)
    _factory, result_engine = module.build_session_factory("prod")
    assert result_engine is engine
    assert observed["settings"] is settings
    assert isinstance(observed["database_url"], URL)
    assert observed["use_null_pool"] is True


def test_main_sanitizes_supported_database_and_configuration_failures(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    module = _load_script()

    validation_marker = "validation-secret-marker"
    with pytest.raises(ValidationError) as validation_error:
        module.Settings(jwt_secret_key=validation_marker)
    failures = (
        SQLAlchemyError("sqlalchemy-secret-marker"),
        PostgresError("asyncpg-secret-marker"),
        OSError("driver-path-secret-marker"),
        validation_error.value,
        SettingsError("settings-secret-marker"),
        RuntimeError("runtime-secret-marker"),
    )

    for failure in failures:
        def fail_run(coroutine, *, _failure=failure):
            coroutine.close()
            raise _failure

        monkeypatch.setattr(module.asyncio, "run", fail_run)
        result = module.main(["list-accounts", "--env", "test"])
        captured = capsys.readouterr()
        assert result == 1
        assert captured.out == ""
        assert "Client IAM database operation failed." in captured.err
        assert "correlation_id=" in captured.err
        assert "Traceback" not in captured.err
        assert "secret-marker" not in captured.err


@pytest.mark.parametrize("failure", [KeyboardInterrupt(), SystemExit(73)])
def test_main_does_not_catch_process_control_exceptions(
    monkeypatch: pytest.MonkeyPatch,
    failure: BaseException,
) -> None:
    module = _load_script()

    def fail_run(coroutine):
        coroutine.close()
        raise failure

    monkeypatch.setattr(module.asyncio, "run", fail_run)
    with pytest.raises(type(failure)):
        module.main(["list-accounts", "--env", "test"])


@pytest.mark.parametrize(
    ("extra_env", "forbidden_markers"),
    [
        (
            {"OTC_JWT_SECRET_KEY": "cli-validation-secret-marker"},
            ("cli-validation-secret-marker", "input_value", "ValidationError"),
        ),
        (
            {
                "OTC_DATABASE_URL": (
                    "postgresql+asyncpg://cli_probe:cli-driver-secret-marker@"
                    "127.0.0.1:1/cli_probe"
                ),
                "OTC_JWT_SECRET_KEY": (
                    "valid-cli-jwt-secret-value-minimum-32-bytes"
                ),
                "OTC_TOTP_SECRET_WRAP_KEY": (
                    "valid-cli-totp-wrap-key-minimum-32-bytes"
                ),
            },
            (
                "cli-driver-secret-marker",
                "127.0.0.1:1",
                "PermissionError",
                "ConnectionRefusedError",
                "asyncpg",
            ),
        ),
    ],
)
def test_real_cli_subprocess_redacts_configuration_and_unreachable_driver_failures(
    extra_env: dict[str, str],
    forbidden_markers: tuple[str, ...],
) -> None:
    environment = os.environ.copy()
    environment.update(extra_env)
    result = subprocess.run(
        [
            sys.executable,
            "scripts/client_user_cli.py",
            "list-accounts",
            "--env",
            "test",
        ],
        cwd=PROJECT_ROOT,
        env=environment,
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )

    assert result.returncode == 1
    assert result.stdout == ""
    assert "Client IAM database operation failed." in result.stderr
    assert "correlation_id=" in result.stderr
    assert "Traceback" not in result.stderr
    for marker in forbidden_markers:
        assert marker not in result.stderr


@pytest.mark.asyncio
async def test_execute_disposes_engine_when_schema_check_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module = _load_script()

    class SessionContext:
        async def __aenter__(self):
            return object()

        async def __aexit__(self, exc_type, exc, traceback):
            return False

    class Factory:
        def __call__(self):
            return SessionContext()

    class Engine:
        disposed = False

        async def dispose(self):
            self.disposed = True

    engine = Engine()
    monkeypatch.setattr(module, "build_session_factory", lambda env: (Factory(), engine))

    async def fail_schema(session):
        raise module.ClientCLISchemaError("missing")

    monkeypatch.setattr(module, "ensure_client_schema", fail_schema)
    args = module.build_parser().parse_args(["list-accounts", "--env", "test"])
    with pytest.raises(module.ClientCLISchemaError):
        await module.execute(args, correlation_id="dispose-test")
    assert engine.disposed is True
