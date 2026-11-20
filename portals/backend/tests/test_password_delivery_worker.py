from __future__ import annotations

import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy.exc import SQLAlchemyError

from app.infrastructure.email.contracts import EmailProviderError

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _load_script():
    script_path = PROJECT_ROOT / "scripts" / "password_delivery_worker.py"
    spec = importlib.util.spec_from_file_location("password_delivery_worker", script_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _ScalarResult:
    def __init__(self, value) -> None:
        self.value = value

    def scalar_one(self):
        return self.value


class _SessionContext:
    def __init__(self, value) -> None:
        self.value = value

    async def __aenter__(self):
        return self.value

    async def __aexit__(self, *_args):
        return False


class _Session:
    def __init__(self, revision) -> None:
        self.revision = revision
        self.statements = []

    async def execute(self, statement):
        self.statements.append(str(statement))
        return _ScalarResult(self.revision)


class _Factory:
    def __init__(self, session) -> None:
        self.session = session

    def __call__(self):
        return _SessionContext(self.session)


@pytest.mark.asyncio
async def test_schema_preflight_requires_exact_singleton_head() -> None:
    module = _load_script()
    ready = _Session(["0016_trading_workspace"])
    await module._ensure_schema(_Factory(ready))
    assert "array_agg(version_num ORDER BY version_num)" in ready.statements[0]

    for revision in (None, [], ["0013_totp_secret_aead"], ["a", "b"]):
        with pytest.raises(module.WorkerConfigurationError):
            await module._ensure_schema(_Factory(_Session(revision)))


def test_parser_requires_explicit_environment_and_never_echoes_unknown_values(
    capsys: pytest.CaptureFixture[str],
) -> None:
    module = _load_script()
    parser = module.build_parser()
    assert parser.allow_abbrev is False
    assert parser.parse_args(["run-once", "--env", "test"]).command == "run-once"

    marker = "worker-argv-secret-marker"
    for arguments in (
        ["run-once"],
        ["run-once", "--en", "test"],
        ["run-once", "--env", "test", "--smtp-password", marker],
        ["run-once", "--env", "test", f"--smtp-password={marker}"],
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
def test_database_url_validation_fails_before_engine_creation(database_url: str) -> None:
    module = _load_script()
    with pytest.raises(module.WorkerConfigurationError):
        module._session_factory(
            module.Settings(database_url=database_url, cookie_secure=False)
        )


def test_session_factory_forwards_explicit_pool_mode(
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

    def capture_engine(resolved_settings, *, database_url, use_null_pool):
        observed.update(
            settings=resolved_settings,
            database_url=database_url,
            use_null_pool=use_null_pool,
        )
        return engine

    monkeypatch.setattr(module, "create_database_engine", capture_engine)
    _factory, result_engine = module._session_factory(settings, use_null_pool=True)
    assert result_engine is engine
    assert observed["settings"] is settings
    assert observed["use_null_pool"] is True


@pytest.mark.parametrize(
    ("failure", "exit_code", "safe_code"),
    [
        (SQLAlchemyError("database-secret-marker"), 4, "database_error"),
        (OSError("network-secret-marker"), 4, "database_error"),
        (EmailProviderError("provider-secret-marker", retryable=False), 5, "provider_error"),
        (RuntimeError("unexpected-secret-marker"), 5, "internal_error"),
    ],
)
def test_main_maps_failures_without_echoing_details(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    failure: Exception,
    exit_code: int,
    safe_code: str,
) -> None:
    module = _load_script()

    async def fail_execute(_args):
        raise failure

    monkeypatch.setattr(module, "execute", fail_execute)
    result = module.main(["run-once", "--env", "test"])
    captured = capsys.readouterr()
    assert result == exit_code
    assert captured.out == ""
    assert captured.err == f"error_code={safe_code}\n"
    assert "secret-marker" not in captured.err
    assert "Traceback" not in captured.err


@pytest.mark.asyncio
async def test_execute_run_once_disposes_engine_and_prints_only_counts(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    module = _load_script()

    class Engine:
        disposed = False

        async def dispose(self):
            self.disposed = True

    class Runner:
        async def run_once(self):
            return SimpleNamespace(claimed=3, sent=1, retried=1, dead_lettered=1)

    engine = Engine()
    monkeypatch.setattr(
        module,
        "_settings",
        lambda _env: SimpleNamespace(log_level="INFO"),
    )
    observed_pool_mode = None

    def session_factory(_settings, *, use_null_pool=None):
        nonlocal observed_pool_mode
        observed_pool_mode = use_null_pool
        return object(), engine

    monkeypatch.setattr(module, "_session_factory", session_factory)

    async def ready(_factory):
        return None

    monkeypatch.setattr(module, "_ensure_schema", ready)
    monkeypatch.setattr(module, "SMTPEmailProvider", lambda _settings: object())
    monkeypatch.setattr(module, "PasswordDeliveryRunner", lambda **_kwargs: Runner())

    args = module.build_parser().parse_args(["run-once", "--env", "test"])
    await module.execute(args)
    captured = capsys.readouterr()
    assert captured.out == "claimed=3 sent=1 retried=1 dead_lettered=1\n"
    assert captured.err == ""
    assert engine.disposed is True
    assert observed_pool_mode is True
