from __future__ import annotations

import importlib.util
import inspect
import io
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy.exc import SQLAlchemyError

from app.modules.admin.application.management_dto import (
    CreatePlatformAdminCommand,
    OperatorContext,
    ReplacePlatformAdminPasswordCommand,
)
from app.modules.admin.application.management_errors import (
    PlatformAdminManagementError,
)
from app.modules.admin.application.management_service import (
    PlatformAdminManagementService,
)
from app.modules.admin.application.service import AdminUser
from app.modules.admin.infrastructure.db.repository import SQLAlchemyAdminRepository

PROJECT_ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 8, 28, tzinfo=UTC)
CONTEXT = OperatorContext(
    environment="test",
    correlation_id="cli-correlation-1",
    actor_ref="operator:test-suite",
)


def _load_script():
    script_path = PROJECT_ROOT / "scripts" / "platform_admin_cli.py"
    spec = importlib.util.spec_from_file_location("safe_platform_admin_cli", script_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _admin(*, status: str = "active", totp_enabled: bool = False) -> AdminUser:
    return AdminUser(
        id=uuid4(),
        email="admin@example.test",
        role="platform_admin",
        status=status,
        created_at=NOW,
        updated_at=NOW,
        last_login_at=None,
        totp_enabled=totp_enabled,
        totp_secret="protected-but-never-rendered" if totp_enabled else None,
    )


class FakeRepository:
    def __init__(self, admin: AdminUser | None = None) -> None:
        self.admin = admin
        self.calls: list[tuple[str, object]] = []

    async def get_admin_by_email(self, email_normalized, *, for_update=False):
        self.calls.append(("get_admin_by_email", (email_normalized, for_update)))
        return self.admin

    async def list_admins(self):
        self.calls.append(("list_admins", None))
        return [self.admin] if self.admin else []

    async def create_admin(self, **kwargs):
        self.calls.append(("create_admin", kwargs))
        self.admin = _admin()
        return self.admin

    async def set_admin_status(self, *, status, **kwargs):
        self.calls.append(("set_admin_status", status))
        assert self.admin is not None
        self.admin = replace(self.admin, status=status, updated_at=NOW)
        return self.admin

    async def replace_admin_password_for_management(self, **kwargs):
        self.calls.append(("replace_admin_password_for_management", kwargs))
        assert self.admin is not None
        return self.admin

    async def revoke_subject_sessions(self, **kwargs):
        self.calls.append(("revoke_subject_sessions", kwargs))
        return 3

    async def invalidate_totp_login_challenges(self, **kwargs):
        self.calls.append(("invalidate_totp_login_challenges", kwargs))
        return 2

    async def reset_admin_totp_state(self, **kwargs):
        self.calls.append(("reset_admin_totp_state", kwargs))
        assert self.admin is not None
        self.admin = replace(self.admin, totp_enabled=False, totp_secret=None)
        return self.admin, 1, 2


class FakeUnitOfWork:
    def __init__(self) -> None:
        self.commits = 0
        self.rollbacks = 0

    async def commit(self):
        self.commits += 1

    async def rollback(self):
        self.rollbacks += 1


class FakeAuditWriter:
    def __init__(self, error: Exception | None = None) -> None:
        self.events = []
        self.error = error

    async def write(self, event):
        if self.error:
            raise self.error
        self.events.append(event)
        return object()


class FastHasher:
    def __init__(self) -> None:
        self.values: list[str] = []

    def hash(self, value: str) -> str:
        self.values.append(value)
        return "safe-test-hash"


def _service(repo, uow, audit, hasher=None):
    return PlatformAdminManagementService(
        repository=repo,
        unit_of_work=uow,
        audit_writer=audit,
        password_hasher=hasher or FastHasher(),
    )


def test_platform_admin_repository_is_commit_free() -> None:
    source = inspect.getsource(SQLAlchemyAdminRepository)

    assert ".commit(" not in source
    assert ".rollback(" not in source


def test_legacy_password_option_is_rejected_without_echo_or_execution(
    capsys: pytest.CaptureFixture[str],
) -> None:
    module = _load_script()
    marker = "argv-secret-marker"

    result = module.main(
        [
            "create",
            "--env",
            "test",
            "--email",
            "admin@example.test",
            "--password",
            marker,
        ]
    )

    captured = capsys.readouterr()
    assert result == module.EXIT_INPUT
    assert captured.out == ""
    assert module.LEGACY_PASSWORD_ERROR in captured.err
    assert "correlation_id=" in captured.err
    assert marker not in captured.err


def test_direct_parser_legacy_error_is_redacted(
    capsys: pytest.CaptureFixture[str],
) -> None:
    module = _load_script()
    marker = "parser-secret-marker"
    parser = module.build_parser()

    assert parser.allow_abbrev is False

    for legacy_arguments in (
        ["--password", marker],
        [f"--password={marker}"],
    ):
        with pytest.raises(SystemExit) as exc_info:
            parser.parse_args(
                [
                    "create",
                    "--env",
                    "test",
                    "--email",
                    "admin@example.test",
                    *legacy_arguments,
                ]
            )

        assert exc_info.value.code == 2
    assert marker not in capsys.readouterr().err


def test_password_input_is_masked_non_tty_and_exactly_one_line(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module = _load_script()
    assert (
        module.read_password(
            password_stdin=True,
            stdin=io.StringIO("StrongPass1\n"),
        )
        == "StrongPass1"
    )
    assert (
        module.read_password(
            password_stdin=True,
            stdin=io.StringIO("StrongPass1\r\n"),
        )
        == "StrongPass1"
    )
    invalid_payloads = (
        "StrongPass1",
        "StrongPass1\nSecondPass1\n",
        f"{'x' * 1025}\n",
    )
    for payload in invalid_payloads:
        with pytest.raises(module.PlatformAdminCLIInputError):
            module.read_password(password_stdin=True, stdin=io.StringIO(payload))

    assert (
        module.read_password(
            password_stdin=True,
            stdin=io.StringIO(f"{'x' * 257}\n"),
        )
        == "x" * 257
    )
    assert (
        module.read_password(
            password_stdin=True,
            stdin=io.StringIO("Strong\rPass1\n"),
        )
        == "Strong\rPass1"
    )
    assert (
        module.read_password(
            password_stdin=True,
            stdin=io.StringIO("Strong\x00Pass1\n"),
        )
        == "Strong\x00Pass1"
    )

    tty = SimpleNamespace(isatty=lambda: True)
    with pytest.raises(module.PlatformAdminCLIInputError, match="non-TTY"):
        module.read_password(password_stdin=True, stdin=tty)
    with pytest.raises(module.PlatformAdminCLIInputError, match="requires a TTY"):
        module.read_password(password_stdin=False, stdin=io.StringIO("ignored\n"))
    monkeypatch.setattr(module.getpass, "getpass", lambda prompt: "MaskedPass1")
    assert module.read_password(password_stdin=False, stdin=tty) == "MaskedPass1"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "password",
    ["x" * 257, "Strong\rPass1", "Strong\x00Pass1"],
)
async def test_service_is_the_password_policy_authority(password: str) -> None:
    repo = FakeRepository()
    uow = FakeUnitOfWork()
    hasher = FastHasher()
    service = _service(repo, uow, FakeAuditWriter(), hasher)

    with pytest.raises(
        PlatformAdminManagementError,
        match="platform_admin_password_policy_failed",
    ):
        await service.create_admin(
            CreatePlatformAdminCommand(
                email="admin@example.test",
                password=password,
                role="platform_admin",
                context=CONTEXT,
            )
        )

    assert hasher.values == []
    assert repo.calls == []
    assert uow.commits == 0


class _SchemaResult:
    def __init__(self, row) -> None:
        self.row = row

    def one(self):
        return self.row


@pytest.mark.asyncio
async def test_schema_preflight_requires_all_tables_and_exact_single_head() -> None:
    module = _load_script()

    class Session:
        def __init__(self, row=None, error=None) -> None:
            self.row = row
            self.error = error

        async def execute(self, _statement):
            if self.error:
                raise self.error
            return _SchemaResult(self.row)

    tables = (
        "admin_users",
        "auth_hub_accounts",
        "auth_sessions",
        "security_audit_events",
        "admin_totp_enrollments",
        "admin_totp_login_challenges",
    )
    await module.ensure_admin_schema(
        Session((*tables, [module.EXPECTED_SCHEMA_REVISION]))
    )

    for revisions in (
        None,
        [],
        ["0011_client_admin_idempotency"],
        [module.EXPECTED_SCHEMA_REVISION, "parallel_head"],
    ):
        with pytest.raises(module.PlatformAdminCLISchemaError):
            await module.ensure_admin_schema(Session((*tables, revisions)))
    with pytest.raises(module.PlatformAdminCLISchemaError):
        await module.ensure_admin_schema(
            Session((None, *tables[1:], [module.EXPECTED_SCHEMA_REVISION]))
        )
    with pytest.raises(module.PlatformAdminCLISchemaError) as exc_info:
        await module.ensure_admin_schema(
            Session(error=SQLAlchemyError("raw-db-secret-marker"))
        )
    assert "raw-db-secret-marker" not in str(exc_info.value)


@pytest.mark.asyncio
async def test_execute_checks_schema_before_composition_and_always_disposes_engine(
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
    monkeypatch.setattr(
        module,
        "build_session_factory",
        lambda env: (Factory(), engine),
    )

    async def fail_schema(_session):
        raise module.PlatformAdminCLISchemaError("not ready")

    monkeypatch.setattr(module, "ensure_admin_schema", fail_schema)
    composed = False

    def forbidden_composition(*args, **kwargs):
        nonlocal composed
        composed = True
        raise AssertionError("service must not be composed before schema preflight")

    monkeypatch.setattr(
        module,
        "PlatformAdminManagementService",
        forbidden_composition,
    )
    args = module.build_parser().parse_args(["list", "--env", "test"])

    with pytest.raises(module.PlatformAdminCLISchemaError):
        await module.execute(args, correlation_id="schema-correlation")

    assert composed is False
    assert engine.disposed is True


@pytest.mark.parametrize(
    "database_url",
    (
        "not a database URL",
        "sqlite+aiosqlite:///tmp/otc.db",
        "postgresql://db_user@127.0.0.1/otc",
        "postgresql+asyncpg://db_user@127.0.0.1",
    ),
)
def test_database_url_configuration_is_rejected_before_engine_creation(
    monkeypatch: pytest.MonkeyPatch,
    database_url: str,
) -> None:
    module = _load_script()
    engine_created = False

    monkeypatch.setattr(
        module,
        "build_settings",
        lambda _env: SimpleNamespace(database_url=database_url),
    )

    def forbidden_engine_creation(*args, **kwargs):
        nonlocal engine_created
        engine_created = True
        raise AssertionError("invalid configuration must not create an engine")

    monkeypatch.setattr(module, "create_database_engine", forbidden_engine_creation)

    with pytest.raises(module.PlatformAdminCLIConfigurationError):
        module.build_session_factory("test")

    assert engine_created is False


@pytest.mark.asyncio
async def test_cli_dispatch_covers_management_surface_without_printing_password(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    module = _load_script()
    admin = _admin(totp_enabled=True)
    calls = []

    class Service:
        async def create_admin(self, command):
            calls.append(("create", command))
            return admin

        async def list_admins(self):
            calls.append(("list", None))
            return [admin]

        async def replace_password(self, command):
            calls.append(("set-password", command))
            return SimpleNamespace(admin=admin, revoked_sessions=2)

        async def transition_status(self, **kwargs):
            calls.append((kwargs["action"], kwargs))
            return SimpleNamespace(admin=admin, changed=True, revoked_sessions=2)

        async def revoke_sessions(self, **kwargs):
            calls.append(("revoke-sessions", kwargs))
            return SimpleNamespace(admin=admin, revoked_sessions=2)

        async def reset_totp(self, **kwargs):
            calls.append(("reset-totp", kwargs))
            return SimpleNamespace(admin=admin, revoked_sessions=2)

    password = "dispatch-secret-marker"
    monkeypatch.setattr(module, "read_password", lambda **kwargs: password)
    parser = module.build_parser()
    command_lines = (
        ["create", "--env", "test", "--email", admin.email],
        ["list", "--env", "test"],
        ["set-password", "--env", "test", "--email", admin.email],
        ["block", "--env", "test", "--email", admin.email],
        ["unblock", "--env", "test", "--email", admin.email],
        ["archive", "--env", "test", "--email", admin.email],
        ["revoke-sessions", "--env", "test", "--email", admin.email],
        ["reset-totp", "--env", "test", "--email", admin.email],
    )
    for command_line in command_lines:
        await module._dispatch(
            parser.parse_args(command_line),
            service=Service(),
            context=CONTEXT,
        )

    output = capsys.readouterr().out
    assert [name for name, _value in calls] == [
        "create",
        "list",
        "set-password",
        "block",
        "unblock",
        "archive",
        "revoke-sessions",
        "reset-totp",
    ]
    assert "admin_id=" in output
    assert "status=" in output
    assert "revoked_sessions=" in output
    assert "correlation_id=" in output
    assert password not in output
    assert "protected-but-never-rendered" not in output


@pytest.mark.asyncio
async def test_service_mutations_commit_with_safe_audit_and_never_audit_password() -> None:
    repo = FakeRepository()
    uow = FakeUnitOfWork()
    audit = FakeAuditWriter()
    hasher = FastHasher()
    service = _service(repo, uow, audit, hasher)
    command = CreatePlatformAdminCommand(
        email="Admin@Example.test",
        password="StrongPass1",
        role="platform_admin",
        context=CONTEXT,
    )

    admin = await service.create_admin(command)

    assert admin.status == "active"
    assert hasher.values == ["StrongPass1"]
    assert uow.commits == 1 and uow.rollbacks == 0
    assert len(audit.events) == 1
    event = audit.events[0]
    assert event.event_type == "operator.platform_admin.created"
    assert event.subject_id is None
    assert event.metadata == {
        "actor_kind": "operator",
        "actor_ref": CONTEXT.actor_ref,
        "correlation_id": CONTEXT.correlation_id,
        "environment": "test",
        "target_admin_id": str(admin.id),
        "result": "succeeded",
        "role": "platform_admin",
        "new_status": "active",
    }
    rendered = f"{command!r} {event!r} {event.metadata!r}"
    assert "StrongPass1" not in rendered
    assert "password" not in str(event.metadata).lower()


@pytest.mark.asyncio
async def test_service_covers_password_lifecycle_revoke_and_totp_reset() -> None:
    repo = FakeRepository(_admin(totp_enabled=True))
    uow = FakeUnitOfWork()
    audit = FakeAuditWriter()
    service = _service(repo, uow, audit)

    password_result = await service.replace_password(
        ReplacePlatformAdminPasswordCommand(
            email=repo.admin.email,
            password="NewStrongPass1",
            context=CONTEXT,
        )
    )
    assert password_result.revoked_sessions == 3
    blocked = await service.transition_status(
        email=repo.admin.email,
        action="block",
        context=CONTEXT,
    )
    assert blocked.admin.status == "blocked" and blocked.revoked_sessions == 3
    unblocked = await service.transition_status(
        email=repo.admin.email,
        action="unblock",
        context=CONTEXT,
    )
    assert unblocked.admin.status == "active"
    revoked = await service.revoke_sessions(email=repo.admin.email, context=CONTEXT)
    assert revoked.revoked_sessions == 3
    reset = await service.reset_totp(email=repo.admin.email, context=CONTEXT)
    assert reset.admin.totp_enabled is False
    assert reset.removed_enrollments == 1
    assert reset.invalidated_challenges == 2
    archived = await service.transition_status(
        email=repo.admin.email,
        action="archive",
        context=CONTEXT,
    )
    assert archived.admin.status == "archived"
    with pytest.raises(
        PlatformAdminManagementError,
        match="platform_admin_invalid_status_transition",
    ):
        await service.transition_status(
            email=repo.admin.email,
            action="unblock",
            context=CONTEXT,
        )
    assert uow.commits == 6
    assert uow.rollbacks == 1
    assert len(audit.events) == 6


@pytest.mark.asyncio
async def test_audit_failure_forces_rollback_and_never_commits() -> None:
    repo = FakeRepository()
    uow = FakeUnitOfWork()
    service = _service(
        repo,
        uow,
        FakeAuditWriter(RuntimeError("audit unavailable")),
    )

    with pytest.raises(RuntimeError, match="audit unavailable"):
        await service.create_admin(
            CreatePlatformAdminCommand(
                email="admin@example.test",
                password="StrongPass1",
                role="platform_admin",
                context=CONTEXT,
            )
        )

    assert uow.commits == 0
    assert uow.rollbacks == 1


def test_main_redacts_database_and_operation_failures(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    module = _load_script()
    failures = (
        (
            module.PlatformAdminCLIConfigurationError("url-secret-marker"),
            module.EXIT_CONFIGURATION,
            "configuration_error",
        ),
        (SQLAlchemyError("sql-secret-marker"), module.EXIT_DATABASE, "database_error"),
        (
            RuntimeError("runtime-secret-marker"),
            module.EXIT_OPERATION,
            "platform_admin_operation_failed",
        ),
        (
            PlatformAdminManagementError("platform_admin_not_found"),
            module.EXIT_OPERATION,
            "platform_admin_not_found",
        ),
    )

    for failure, expected_exit, expected_code in failures:
        def fail_run(coroutine, *, _failure=failure):
            coroutine.close()
            raise _failure

        monkeypatch.setattr(module.asyncio, "run", fail_run)
        result = module.main(["list", "--env", "test"])
        captured = capsys.readouterr()
        assert result == expected_exit
        assert captured.out == ""
        assert f"error_code={expected_code}" in captured.err
        assert "correlation_id=" in captured.err
        assert "secret-marker" not in captured.err
        assert "Traceback" not in captured.err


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
        module.main(["list", "--env", "test"])
