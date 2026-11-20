import pytest
from sqlalchemy.pool import NullPool

from app.infrastructure.config.settings import Settings
from app.infrastructure.db import engine as engine_module


def test_runtime_engine_uses_bounded_pool_and_database_deadlines(monkeypatch) -> None:
    captured: dict[str, object] = {}
    sentinel = object()

    def fake_create_async_engine(url: str, **kwargs: object):
        captured["url"] = url
        captured.update(kwargs)
        return sentinel

    monkeypatch.setattr(engine_module, "create_async_engine", fake_create_async_engine)
    settings = Settings(
        app_env="dev",
        database_schema="auth",
        db_pool_size=7,
        db_max_overflow=3,
        db_pool_timeout_seconds=9,
        db_connect_timeout_seconds=4,
        db_statement_timeout_ms=12_000,
    )

    assert engine_module._build_engine(settings) is sentinel
    assert captured["url"] == settings.database_url
    assert captured["pool_size"] == 7
    assert captured["max_overflow"] == 3
    assert captured["pool_timeout"] == 9.0
    assert captured["pool_pre_ping"] is True
    assert captured["connect_args"] == {
        "statement_cache_size": 0,
        "timeout": 4.0,
        "command_timeout": 12.0,
        "server_settings": {"search_path": "auth", "statement_timeout": "12000ms"},
    }


def test_test_engine_keeps_deadlines_but_disables_connection_reuse(monkeypatch) -> None:
    captured: dict[str, object] = {}
    sentinel = object()

    def fake_create_async_engine(_url: str, **kwargs: object):
        captured.update(kwargs)
        return sentinel

    monkeypatch.setattr(engine_module, "create_async_engine", fake_create_async_engine)

    assert engine_module._build_engine(Settings(app_env="test")) is sentinel
    assert captured["poolclass"] is NullPool
    assert "pool_size" not in captured
    assert "max_overflow" not in captured
    assert "pool_timeout" not in captured
    assert captured["connect_args"] == {
        "statement_cache_size": 0,
        "timeout": 5.0,
        "command_timeout": 30.0,
        "server_settings": {"search_path": "public", "statement_timeout": "30000ms"},
    }


def test_database_runtime_settings_use_exact_environment_names(monkeypatch) -> None:
    monkeypatch.setenv("OTC_DATABASE_SCHEMA", "auth")
    monkeypatch.setenv("OTC_DB_POOL_SIZE", "6")
    monkeypatch.setenv("OTC_DB_MAX_OVERFLOW", "2")
    monkeypatch.setenv("OTC_DB_POOL_TIMEOUT_SECONDS", "8")
    monkeypatch.setenv("OTC_DB_CONNECT_TIMEOUT_SECONDS", "3")
    monkeypatch.setenv("OTC_DB_STATEMENT_TIMEOUT_MS", "15000")

    settings = Settings()

    assert settings.database_schema == "auth"
    assert settings.db_pool_size == 6
    assert settings.db_max_overflow == 2
    assert settings.db_pool_timeout_seconds == 8
    assert settings.db_connect_timeout_seconds == 3
    assert settings.db_statement_timeout_ms == 15_000


@pytest.mark.parametrize(
    ("field_name", "unsafe_value"),
    [
        ("database_schema", "auth,public"),
        ("db_pool_size", 0),
        ("db_pool_size", 101),
        ("db_max_overflow", -1),
        ("db_max_overflow", 101),
        ("db_pool_timeout_seconds", 0),
        ("db_connect_timeout_seconds", 0),
        ("db_statement_timeout_ms", 999),
        ("db_statement_timeout_ms", 300_001),
    ],
)
def test_database_runtime_settings_are_bounded(
    field_name: str,
    unsafe_value: int | str,
) -> None:
    with pytest.raises(ValueError):
        Settings(**{field_name: unsafe_value})
