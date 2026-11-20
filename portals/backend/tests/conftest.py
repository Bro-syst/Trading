import pytest
from fastapi.testclient import TestClient

from app.infrastructure.config.settings import get_settings
from app.main import create_app


@pytest.fixture(autouse=True)
def clear_settings_cache(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("OTC_APP_ENV", "test")
    monkeypatch.setenv("OTC_MIGRATION_ENVIRONMENT", "test")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app())
