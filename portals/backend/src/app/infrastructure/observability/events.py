from __future__ import annotations

import json
import logging
from datetime import UTC, datetime

OPERATIONAL_LOGGER_NAME = "app.observability"

_operational_logger = logging.getLogger(OPERATIONAL_LOGGER_NAME)


def configure_operational_logging(level: str) -> None:
    resolved = getattr(logging, level.upper(), logging.INFO)
    _operational_logger.setLevel(resolved)
    logging.getLogger("app.common.api_errors").setLevel(resolved)


def log_http_outcome(
    *,
    request_id: str,
    surface: str,
    method: str,
    status_code: int,
    duration_seconds: float,
) -> None:
    normalized_method = method.upper()
    if normalized_method not in {
        "GET",
        "POST",
        "PUT",
        "PATCH",
        "DELETE",
        "OPTIONS",
        "HEAD",
    }:
        normalized_method = "OTHER"
    normalized_surface = (
        surface
        if surface in {"admin", "client", "health", "readiness", "metrics", "other"}
        else "other"
    )
    _emit(
        _operational_logger,
        logging.INFO,
        event="http.request.completed",
        request_id=request_id,
        surface=normalized_surface,
        method=normalized_method,
        status_code=status_code,
        duration_ms=round(max(0.0, min(duration_seconds, 60.0)) * 1000, 3),
    )


def log_unhandled_portal_failure(
    logger: logging.Logger,
    *,
    request_id: str,
    surface: str,
) -> None:
    _emit(
        logger,
        logging.ERROR,
        event="http.request.unhandled_failure",
        request_id=request_id,
        surface=surface,
    )


def log_readiness_outcome(
    *,
    request_id: str,
    ready: bool,
    reason: str | None,
) -> None:
    allowed_reasons = {
        None,
        "timeout",
        "database_unavailable",
        "runtime_check_failed",
        "schema_revision_unavailable",
        "schema_revision_mismatch",
    }
    _emit(
        _operational_logger,
        logging.INFO if ready else logging.WARNING,
        event="dependency.readiness.completed",
        request_id=request_id,
        ready=ready,
        reason=reason if reason in allowed_reasons else "unknown",
    )


def log_password_delivery_batch(
    *,
    claimed: int,
    sent: int,
    retried: int,
    dead_lettered: int,
) -> None:
    _emit(
        _operational_logger,
        logging.INFO,
        event="password_delivery.batch.completed",
        claimed=max(0, int(claimed)),
        sent=max(0, int(sent)),
        retried=max(0, int(retried)),
        dead_lettered=max(0, int(dead_lettered)),
    )


def log_password_delivery_batch_failure() -> None:
    _emit(
        _operational_logger,
        logging.ERROR,
        event="password_delivery.batch.failed",
    )


def _emit(
    logger: logging.Logger,
    level: int,
    *,
    event: str,
    **fields: str | int | float | bool | None,
) -> None:
    payload: dict[str, str | int | float | bool | None] = {
        "timestamp": datetime.now(UTC).isoformat(timespec="milliseconds"),
        "level": logging.getLevelName(level).lower(),
        "event": event,
        **fields,
    }
    logger.log(
        level,
        json.dumps(payload, sort_keys=True, separators=(",", ":")),
    )
