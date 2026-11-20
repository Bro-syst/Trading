from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
from sqlalchemy.exc import SQLAlchemyError

from app.infrastructure.security.operator_identity import (
    OPERATOR_ACTOR_ENVIRONMENT_NAME,
    OperatorIdentityError,
    require_operator_actor_ref,
)
from app.infrastructure.security.secret_protector import SecretProtectionError

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def test_operator_actor_ref_is_required_validated_and_not_taken_from_argv() -> None:
    with pytest.raises(OperatorIdentityError):
        require_operator_actor_ref({})
    with pytest.raises(OperatorIdentityError):
        require_operator_actor_ref(
            {OPERATOR_ACTOR_ENVIRONMENT_NAME: "unsafe\noperator"}
        )
    assert (
        require_operator_actor_ref(
            {OPERATOR_ACTOR_ENVIRONMENT_NAME: "operator:security-team"}
        )
        == "operator:security-team"
    )


def _load_script():
    script_path = PROJECT_ROOT / "scripts" / "totp_secret_key_cli.py"
    spec = importlib.util.spec_from_file_location("totp_secret_key_cli", script_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _SchemaResult:
    def __init__(self, row) -> None:
        self.row = row

    def one(self):
        return self.row


@pytest.mark.asyncio
async def test_schema_preflight_requires_every_table_and_exact_head() -> None:
    module = _load_script()

    class Session:
        def __init__(self, row=None, error=None) -> None:
            self.row = row
            self.error = error
            self.statements: list[str] = []

        async def execute(self, statement):
            self.statements.append(str(statement))
            if self.error:
                raise self.error
            return _SchemaResult(self.row)

    ready = Session(
        (
            "admin_users",
            "admin_totp_enrollments",
            "client_users",
            "client_totp_enrollments",
            "security_audit_events",
            ["0016_trading_workspace"],
        )
    )
    await module.ensure_schema(ready)
    assert "array_agg(version_num ORDER BY version_num)" in ready.statements[0]

    with pytest.raises(module.TOTPKeyCLISchemaError):
        await module.ensure_schema(
            Session(
                (
                    "admin_users",
                    "admin_totp_enrollments",
                    "client_users",
                    "client_totp_enrollments",
                    "security_audit_events",
                    ["0012_admin_totp_challenge"],
                )
            )
        )
    with pytest.raises(module.TOTPKeyCLISchemaError) as exc_info:
        await module.ensure_schema(
            Session(error=SQLAlchemyError("raw-database-secret-marker"))
        )
    assert "raw-database-secret-marker" not in str(exc_info.value)


def test_parser_requires_explicit_environment_and_disables_abbreviations() -> None:
    module = _load_script()

    with pytest.raises(SystemExit) as missing_env:
        module.build_parser().parse_args(["status"])
    assert missing_env.value.code == module.EXIT_INPUT

    with pytest.raises(SystemExit) as abbreviation:
        module.build_parser().parse_args(["rotate", "--en", "test"])
    assert abbreviation.value.code == module.EXIT_INPUT

    args = module.build_parser().parse_args(["rotate", "--env", "test"])
    assert args.command == "rotate"
    assert args.env == "test"


@pytest.mark.parametrize(
    "secret_arguments",
    [
        ["--key", "argv-secret-marker"],
        ["--key=argv-secret-marker"],
        ["--wrap-key", "argv-secret-marker"],
        ["--previous-key=argv-secret-marker"],
    ],
)
def test_parser_never_echoes_unknown_secret_arguments(
    secret_arguments: list[str],
    capsys: pytest.CaptureFixture[str],
) -> None:
    module = _load_script()

    with pytest.raises(SystemExit) as exc_info:
        module.build_parser().parse_args(
            ["status", "--env", "test", *secret_arguments]
        )

    captured = capsys.readouterr()
    assert exc_info.value.code == module.EXIT_INPUT
    assert "argv-secret-marker" not in captured.err
    assert "Invalid command arguments." in captured.err


def test_cli_redacts_secret_protection_failures(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    module = _load_script()
    marker = "secret-protection-failure-marker"

    async def fail_execute(args, *, correlation_id):
        raise SecretProtectionError(marker)

    monkeypatch.setattr(module, "execute", fail_execute)

    result = module.main(["status", "--env", "test"])

    captured = capsys.readouterr()
    assert result == module.EXIT_OPERATION
    assert captured.out == ""
    assert captured.err.startswith("error_code=operation_failed correlation_id=")
    assert marker not in captured.err


def test_cli_redacts_connection_failures_as_database_errors(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    module = _load_script()
    marker = "connection-failure-secret-marker"

    async def fail_execute(args, *, correlation_id):
        raise ConnectionRefusedError(marker)

    monkeypatch.setattr(module, "execute", fail_execute)

    result = module.main(["status", "--env", "test"])

    captured = capsys.readouterr()
    assert result == module.EXIT_DATABASE
    assert captured.out == ""
    assert captured.err.startswith("error_code=database_error correlation_id=")
    assert marker not in captured.err
    assert "Traceback" not in captured.err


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
    database_url: str,
) -> None:
    module = _load_script()

    with pytest.raises(module.TOTPKeyCLIConfigurationError):
        module.build_session_factory(
            module.Settings(database_url=database_url, cookie_secure=False)
        )
