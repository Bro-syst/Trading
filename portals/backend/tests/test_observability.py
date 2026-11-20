from __future__ import annotations

import json
import logging

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.common.api_errors import REQUEST_ID_HEADER
from app.infrastructure.db.readiness import ReadinessCheckResult
from app.infrastructure.observability.events import (
    OPERATIONAL_LOGGER_NAME,
    log_password_delivery_batch,
)
from app.infrastructure.observability.metrics import (
    portal_metrics,
    queue_auth_security_outcome,
)
from app.main import create_app


def test_metrics_endpoint_uses_bounded_prometheus_contract() -> None:
    portal_metrics.reset()
    client = TestClient(create_app())

    assert client.get("/api/v1/health?token=raw-query-secret").status_code == 200
    response = client.get("/api/v1/metrics")

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["content-type"].startswith("text/plain; version=0.0.4")
    assert (
        'otc_http_requests_total{surface="health",method="GET",status_class="2xx"} 1'
        in response.text
    )
    assert "otc_http_request_duration_seconds_count" in response.text
    assert "otc_http_request_duration_seconds_sum" in response.text
    assert "raw-query-secret" not in response.text
    assert REQUEST_ID_HEADER.lower() not in response.text.lower()


def test_request_log_is_structured_correlated_and_redacted(
    caplog,
) -> None:
    marker = "raw-observability-secret"
    request_id = "c17d38c0-aefd-4ac7-bc43-7b4fcd40f15f"
    with caplog.at_level(logging.INFO, logger=OPERATIONAL_LOGGER_NAME):
        TestClient(create_app()).post(
            f"/api/client/v1/auth/login?token={marker}",
            headers={REQUEST_ID_HEADER: request_id},
            json={"email": "client@example.test", "password": {"raw": marker}},
        )

    record = next(
        json.loads(item.message)
        for item in caplog.records
        if '"event":"http.request.completed"' in item.message
    )
    assert record["request_id"] == request_id
    assert record["surface"] == "client"
    assert record["method"] == "POST"
    assert record["status_code"] == 422
    assert set(record) == {
        "duration_ms",
        "event",
        "level",
        "method",
        "request_id",
        "status_code",
        "surface",
        "timestamp",
    }
    assert marker not in caplog.text
    assert "client@example.test" not in caplog.text
    assert "?token=" not in caplog.text


def test_readiness_records_only_fixed_dependency_states(
    monkeypatch,
    caplog,
) -> None:
    async def not_ready(_settings):
        return ReadinessCheckResult(
            ready=False,
            reason="database_unavailable",
            checks={"database": "fail", "schema": "unknown"},
        )

    monkeypatch.setattr(
        "app.api.routes_health.evaluate_runtime_readiness",
        not_ready,
    )
    portal_metrics.reset()
    with caplog.at_level(logging.INFO, logger=OPERATIONAL_LOGGER_NAME):
        client = TestClient(create_app())
        response = client.get("/api/v1/health/readiness")
        metrics = client.get("/api/v1/metrics").text

    assert response.status_code == 503
    assert (
        'otc_dependency_readiness_checks_total{dependency="database",state="fail"} 1'
        in metrics
    )
    assert 'otc_dependency_ready{dependency="database"} 0' in metrics
    structured = [
        json.loads(item.message)
        for item in caplog.records
        if '"event":"dependency.readiness.completed"' in item.message
    ]
    assert structured[-1]["reason"] == "database_unavailable"


def test_auth_outcomes_publish_only_after_transaction_commit() -> None:
    portal_metrics.reset()
    committed = Session()
    committed.begin()
    queue_auth_security_outcome(
        committed,  # type: ignore[arg-type]
        event_type="client.auth.login_succeeded",
        contour="client_panel",
        result="succeeded",
    )
    assert "category=\"login\"" not in portal_metrics.render_prometheus()
    committed.commit()
    assert (
        'category="login",contour="client_panel",result="success"} 1'
        in portal_metrics.render_prometheus()
    )

    rolled_back = Session()
    rolled_back.begin()
    queue_auth_security_outcome(
        rolled_back,  # type: ignore[arg-type]
        event_type="admin.auth.login_failed",
        contour="admin_panel",
        result="failed",
    )
    rolled_back.rollback()
    assert 'contour="admin_panel"' not in portal_metrics.render_prometheus()


def test_nested_commit_does_not_publish_before_outer_commit() -> None:
    portal_metrics.reset()
    session = Session()
    outer = session.begin()
    nested = session.begin_nested()
    queue_auth_security_outcome(
        session,  # type: ignore[arg-type]
        event_type="client.auth.totp_enabled",
        contour="client_panel",
        result="enabled",
    )

    nested.commit()
    assert 'category="totp"' not in portal_metrics.render_prometheus()

    outer.rollback()
    assert 'category="totp"' not in portal_metrics.render_prometheus()


def test_password_delivery_uses_specific_bounded_category_and_safe_batch_log(
    caplog,
) -> None:
    marker = "recipient@example.test"
    portal_metrics.reset()
    portal_metrics.observe_auth(
        event_type="password_delivery.dead_lettered",
        contour="client_panel",
        result="dead_lettered",
    )
    portal_metrics.observe_delivery(
        claimed=4,
        sent=2,
        retried=1,
        dead_lettered=1,
    )
    with caplog.at_level(logging.INFO, logger=OPERATIONAL_LOGGER_NAME):
        log_password_delivery_batch(
            claimed=4,
            sent=2,
            retried=1,
            dead_lettered=1,
        )

    rendered = portal_metrics.render_prometheus()
    assert (
        'category="delivery",contour="client_panel",result="failure"} 1'
        in rendered
    )
    assert (
        'otc_password_delivery_batches_total{result="completed"} 1'
        in rendered
    )
    assert (
        'otc_password_delivery_messages_total{result="sent"} 2'
        in rendered
    )
    record = json.loads(caplog.records[-1].message)
    assert record["event"] == "password_delivery.batch.completed"
    assert record["claimed"] == 4
    assert set(record) == {
        "claimed",
        "dead_lettered",
        "event",
        "level",
        "retried",
        "sent",
        "timestamp",
    }
    assert marker not in caplog.text


def test_adversarial_metric_inputs_collapse_to_fixed_labels() -> None:
    marker = "metric-secret-marker"
    portal_metrics.reset()
    portal_metrics.observe_http(
        surface=marker,
        method=marker,
        status_code=999,
        duration_seconds=999,
    )
    portal_metrics.observe_auth(
        event_type=f"password.{marker}",
        contour=marker,
        result=marker,
    )
    portal_metrics.observe_readiness({"database": marker, "schema": marker})

    rendered = portal_metrics.render_prometheus()
    assert marker not in rendered
    assert 'surface="other",method="OTHER",status_class="unknown"' in rendered
    assert 'category="password",contour="shared",result="observed"' in rendered
    assert 'dependency="database",state="unknown"' in rendered
