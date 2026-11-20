from app.infrastructure.db.readiness import ReadinessCheckResult


def test_healthcheck_returns_service_metadata(client) -> None:
    response = client.get("/api/v1/health")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "service": "OTC Desk Backend",
        "version": "0.1.0",
    }


def test_readiness_returns_503_without_sensitive_database_details(client, monkeypatch) -> None:
    async def fake_evaluate_runtime_readiness(_settings):
        return ReadinessCheckResult(
            ready=False,
            reason="database_unavailable",
            checks={"database": "fail", "schema": "unknown"},
        )

    monkeypatch.setattr(
        "app.api.routes_health.evaluate_runtime_readiness",
        fake_evaluate_runtime_readiness,
    )

    response = client.get("/api/v1/health/readiness")

    assert response.status_code == 503
    payload = response.json()
    assert payload["status"] == "not_ready"
    assert payload["reason"] == "database_unavailable"
    assert "postgresql+asyncpg" not in response.text
