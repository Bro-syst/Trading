from __future__ import annotations

import importlib.util
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.infrastructure.db.auth_retention import AuthRetentionCounts

PROJECT_ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 8, 28, tzinfo=UTC)


def _load_script():
    script_path = PROJECT_ROOT / "scripts" / "auth_retention_cli.py"
    spec = importlib.util.spec_from_file_location("auth_retention_cli", script_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_parser_requires_explicit_environment_and_mode_without_echo(
    capsys: pytest.CaptureFixture[str],
) -> None:
    module = _load_script()
    parser = module.build_parser()
    assert parser.parse_args(["--env", "prod", "--dry-run"]).dry_run is True
    assert parser.parse_args(["--env", "test", "--apply"]).apply is True

    marker = "retention-argv-secret-marker"
    for arguments in (
        ["--env", "test"],
        ["--dry-run"],
        ["--env", "test", "--dry-run", "--apply"],
        ["--env", "test", "--dry-run", f"--unknown={marker}"],
    ):
        with pytest.raises(SystemExit) as exc_info:
            parser.parse_args(arguments)
        assert exc_info.value.code == module.EXIT_INPUT
        captured = capsys.readouterr()
        assert "Invalid command arguments." in captured.err
        assert marker not in captured.err


@pytest.mark.parametrize(
    "database_url",
    [
        "not-a-url",
        "sqlite+aiosqlite:///tmp/test.db",
        "postgresql://user:password@localhost/database",
        "postgresql+asyncpg://user:password@localhost",
    ],
)
def test_database_url_preflight_fails_closed(database_url: str) -> None:
    module = _load_script()
    with pytest.raises(module.AuthRetentionConfigurationError):
        module._validated_database_url(database_url)


@pytest.mark.asyncio
async def test_schema_preflight_requires_exact_singleton_head() -> None:
    module = _load_script()

    class Result:
        def __init__(self, value):
            self.value = value

        def scalar_one(self):
            return self.value

    class Session:
        def __init__(self, value):
            self.value = value

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

        async def execute(self, _statement):
            return Result(self.value)

    class Factory:
        def __init__(self, value):
            self.value = value

        def __call__(self):
            return Session(self.value)

    await module._ensure_schema(Factory(["0016_trading_workspace"]))
    for revisions in (None, [], ["0014_password_delivery"], ["a", "b"]):
        with pytest.raises(module.AuthRetentionConfigurationError):
            await module._ensure_schema(Factory(revisions))


def test_count_output_is_fixed_and_contains_no_record_data(
    capsys: pytest.CaptureFixture[str],
) -> None:
    module = _load_script()
    module._print_counts(
        mode="apply",
        counts=AuthRetentionCounts(auth_sessions=2, password_tokens=1),
        remaining=True,
    )
    output = capsys.readouterr().out
    assert output == (
        "mode=apply auth_sessions=2 password_tokens=1 "
        "admin_totp_enrollments=0 admin_totp_challenges=0 "
        "client_totp_enrollments=0 client_totp_challenges=0 total=3 "
        "remaining=true\n"
    )
    assert "email" not in output
    assert "token" not in output.replace("password_tokens", "")


@pytest.mark.asyncio
async def test_dry_run_counts_without_starting_a_mutation(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    module = _load_script()
    settings = SimpleNamespace(auth_retention_days=30)

    class Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

        def begin(self):
            raise AssertionError("dry-run must not start a transaction")

    class Factory:
        def __call__(self):
            return Session()

    class Engine:
        disposed = False

        async def dispose(self):
            self.disposed = True

    class Repository:
        def __init__(self, _session):
            pass

        async def database_now(self):
            return NOW

        async def count_eligible(self, *, cutoff):
            assert cutoff < NOW
            return AuthRetentionCounts(password_tokens=3)

        async def prune_batch(self, **_kwargs):
            raise AssertionError("dry-run must not prune")

    engine = Engine()
    monkeypatch.setattr(module, "_settings", lambda _env: settings)
    monkeypatch.setattr(module, "_session_factory", lambda _settings: (Factory(), engine))

    async def ready(_factory):
        return None

    monkeypatch.setattr(module, "_ensure_schema", ready)
    monkeypatch.setattr(module, "SQLAlchemyAuthRetentionRepository", Repository)
    args = module.build_parser().parse_args(["--env", "test", "--dry-run"])
    await module.execute(args)

    assert engine.disposed is True
    output = capsys.readouterr().out
    assert "password_tokens=3" in output
    assert "remaining=true" in output


@pytest.mark.asyncio
async def test_apply_loop_is_bounded_and_reports_remaining(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    module = _load_script()
    settings = SimpleNamespace(
        auth_retention_days=30,
        auth_prune_batch_size=5,
        auth_prune_max_batches=2,
    )

    class Transaction:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

    class Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

        def begin(self):
            return Transaction()

    class Factory:
        def __call__(self):
            return Session()

    class Engine:
        disposed = False

        async def dispose(self):
            self.disposed = True

    class Repository:
        calls = 0

        def __init__(self, _session):
            pass

        async def database_now(self):
            return NOW

        async def prune_batch(self, *, cutoff, batch_size):
            assert cutoff < NOW
            assert batch_size == 5
            Repository.calls += 1
            return AuthRetentionCounts(auth_sessions=1)

    engine = Engine()
    monkeypatch.setattr(module, "_settings", lambda _env: settings)
    monkeypatch.setattr(module, "_session_factory", lambda _settings: (Factory(), engine))

    async def ready(_factory):
        return None

    monkeypatch.setattr(module, "_ensure_schema", ready)
    monkeypatch.setattr(module, "SQLAlchemyAuthRetentionRepository", Repository)
    args = module.build_parser().parse_args(["--env", "test", "--apply"])
    await module.execute(args)

    assert Repository.calls == 2
    assert engine.disposed is True
    output = capsys.readouterr().out
    assert "auth_sessions=2" in output
    assert "total=2" in output
    assert "remaining=true" in output
