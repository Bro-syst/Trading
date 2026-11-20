from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Mapping
from threading import Lock
from typing import Final

from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

_AUTH_QUEUE_KEY: Final = "otc_pending_auth_metrics"
_HTTP_METHODS = frozenset(
    {"GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"}
)
_SURFACES = frozenset({"admin", "client", "health", "readiness", "metrics", "other"})
_DEPENDENCY_STATES = frozenset({"ok", "fail", "unknown"})
_DURATION_BUCKETS = (0.01, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0)


class PortalMetrics:
    """Process-local metrics with deliberately finite label domains."""

    def __init__(self) -> None:
        self._lock = Lock()
        self._http: Counter[tuple[str, str, str]] = Counter()
        self._http_duration: Counter[tuple[str, str]] = Counter()
        self._http_duration_count: Counter[str] = Counter()
        self._http_duration_sum: defaultdict[str, float] = defaultdict(float)
        self._auth: Counter[tuple[str, str, str]] = Counter()
        self._readiness: Counter[tuple[str, str]] = Counter()
        self._dependency_ready = {"database": 0, "schema": 0}
        self._delivery_batches: Counter[str] = Counter()
        self._delivery_messages: Counter[str] = Counter()

    def observe_http(
        self,
        *,
        surface: str,
        method: str,
        status_code: int,
        duration_seconds: float,
    ) -> None:
        normalized_surface = surface if surface in _SURFACES else "other"
        normalized_method = (
            method.upper() if method.upper() in _HTTP_METHODS else "OTHER"
        )
        status_class = (
            f"{status_code // 100}xx" if 100 <= status_code <= 599 else "unknown"
        )
        duration = max(0.0, min(float(duration_seconds), 60.0))
        with self._lock:
            self._http[(normalized_surface, normalized_method, status_class)] += 1
            for boundary in _DURATION_BUCKETS:
                if duration <= boundary:
                    key = (normalized_surface, _bucket_label(boundary))
                    self._http_duration[key] += 1
            self._http_duration[(normalized_surface, "+Inf")] += 1
            self._http_duration_count[normalized_surface] += 1
            self._http_duration_sum[normalized_surface] += duration

    def observe_auth(
        self,
        *,
        event_type: str,
        contour: str | None,
        result: str | None,
    ) -> None:
        with self._lock:
            self._auth[
                (
                    _auth_category(event_type),
                    contour if contour in {"admin_panel", "client_panel"} else "shared",
                    _auth_result(event_type, result),
                )
            ] += 1

    def observe_readiness(self, checks: Mapping[str, str]) -> None:
        with self._lock:
            for dependency in ("database", "schema"):
                state = checks.get(dependency, "unknown")
                normalized_state = state if state in _DEPENDENCY_STATES else "unknown"
                self._readiness[(dependency, normalized_state)] += 1
                self._dependency_ready[dependency] = int(normalized_state == "ok")

    def observe_delivery(
        self,
        *,
        claimed: int,
        sent: int,
        retried: int,
        dead_lettered: int,
    ) -> None:
        values = {
            "claimed": claimed,
            "sent": sent,
            "retried": retried,
            "dead_lettered": dead_lettered,
        }
        with self._lock:
            self._delivery_batches["completed"] += 1
            for result, value in values.items():
                self._delivery_messages[result] += max(0, int(value))

    def observe_delivery_failure(self) -> None:
        with self._lock:
            self._delivery_batches["failed"] += 1

    def render_prometheus(self) -> str:
        with self._lock:
            http = sorted(self._http.items())
            durations = sorted(self._http_duration.items())
            duration_counts = sorted(self._http_duration_count.items())
            duration_sums = sorted(self._http_duration_sum.items())
            auth = sorted(self._auth.items())
            readiness = sorted(self._readiness.items())
            dependency_ready = dict(self._dependency_ready)
            delivery_batches = sorted(self._delivery_batches.items())
            delivery_messages = sorted(self._delivery_messages.items())

        lines = [
            "# HELP otc_http_requests_total HTTP outcomes by bounded surface.",
            "# TYPE otc_http_requests_total counter",
        ]
        lines.extend(
            "otc_http_requests_total"
            f'{{surface="{surface}",method="{method}",status_class="{status}"}} {value}'
            for (surface, method, status), value in http
        )
        lines.extend(
            (
                "# HELP otc_http_request_duration_seconds "
                "Cumulative request-duration buckets by bounded surface.",
                "# TYPE otc_http_request_duration_seconds histogram",
            )
        )
        lines.extend(
            "otc_http_request_duration_seconds_bucket"
            f'{{surface="{surface}",le="{boundary}"}} {value}'
            for (surface, boundary), value in durations
        )
        lines.extend(
            "otc_http_request_duration_seconds_count"
            f'{{surface="{surface}"}} {value}'
            for surface, value in duration_counts
        )
        lines.extend(
            "otc_http_request_duration_seconds_sum"
            f'{{surface="{surface}"}} {value:.6f}'
            for surface, value in duration_sums
        )
        lines.extend(
            (
                "# HELP otc_auth_security_outcomes_total "
                "Committed security-audit outcomes by bounded category.",
                "# TYPE otc_auth_security_outcomes_total counter",
            )
        )
        lines.extend(
            "otc_auth_security_outcomes_total"
            f'{{category="{category}",contour="{contour}",result="{result}"}} {value}'
            for (category, contour, result), value in auth
        )
        lines.extend(
            (
                "# HELP otc_dependency_readiness_checks_total "
                "Readiness probe results by bounded dependency state.",
                "# TYPE otc_dependency_readiness_checks_total counter",
            )
        )
        lines.extend(
            "otc_dependency_readiness_checks_total"
            f'{{dependency="{dependency}",state="{state}"}} {value}'
            for (dependency, state), value in readiness
        )
        lines.extend(
            (
                "# HELP otc_dependency_ready Last dependency readiness state.",
                "# TYPE otc_dependency_ready gauge",
            )
        )
        lines.extend(
            f'otc_dependency_ready{{dependency="{dependency}"}} {value}'
            for dependency, value in sorted(dependency_ready.items())
        )
        lines.extend(
            (
                "# HELP otc_password_delivery_batches_total "
                "Password-delivery worker batch outcomes.",
                "# TYPE otc_password_delivery_batches_total counter",
            )
        )
        lines.extend(
            "otc_password_delivery_batches_total"
            f'{{result="{result}"}} {value}'
            for result, value in delivery_batches
        )
        lines.extend(
            (
                "# HELP otc_password_delivery_messages_total "
                "Password-delivery aggregate message outcomes.",
                "# TYPE otc_password_delivery_messages_total counter",
            )
        )
        lines.extend(
            f'otc_password_delivery_messages_total{{result="{result}"}} {value}'
            for result, value in delivery_messages
        )
        return "\n".join(lines) + "\n"

    def reset(self) -> None:
        with self._lock:
            self._http.clear()
            self._http_duration.clear()
            self._http_duration_count.clear()
            self._http_duration_sum.clear()
            self._auth.clear()
            self._readiness.clear()
            self._dependency_ready = {"database": 0, "schema": 0}
            self._delivery_batches.clear()
            self._delivery_messages.clear()


portal_metrics = PortalMetrics()


def queue_auth_security_outcome(
    session: AsyncSession,
    *,
    event_type: str,
    contour: str | None,
    result: str | None,
) -> None:
    info = getattr(session, "info", None)
    if not isinstance(info, dict):
        return
    info.setdefault(_AUTH_QUEUE_KEY, []).append((event_type, contour, result))


@event.listens_for(Session, "after_commit")
def _publish_committed_auth_outcomes(session: Session) -> None:
    # A released SAVEPOINT is not a durable commit. Keep the queued outcomes for
    # the enclosing transaction so a later outer rollback cannot publish them.
    if session.in_nested_transaction():
        return
    pending = session.info.pop(_AUTH_QUEUE_KEY, [])
    for event_type, contour, result in pending:
        portal_metrics.observe_auth(
            event_type=event_type,
            contour=contour,
            result=result,
        )


@event.listens_for(Session, "after_rollback")
def _discard_rolled_back_auth_outcomes(session: Session) -> None:
    session.info.pop(_AUTH_QUEUE_KEY, None)


@event.listens_for(Session, "after_soft_rollback")
def _discard_savepoint_rolled_back_auth_outcomes(
    session: Session,
    _previous_transaction: object,
) -> None:
    session.info.pop(_AUTH_QUEUE_KEY, None)


def _auth_category(event_type: str) -> str:
    candidate = event_type.lower()
    for needle, category in (
        ("login", "login"),
        ("session", "session"),
        ("logout", "session"),
        ("password_delivery", "delivery"),
        ("password", "password"),
        ("totp", "totp"),
        ("client_account", "identity"),
        ("client_user", "identity"),
        ("platform_admin", "identity"),
        ("admin.", "identity"),
    ):
        if needle in candidate:
            return category
    return "other"


def _auth_result(event_type: str, result: str | None) -> str:
    candidate = (result or "").lower()
    if candidate in {"succeeded", "success", "sent", "enabled", "disabled"}:
        return "success"
    if candidate in {
        "failed",
        "failure",
        "retry",
        "retried",
        "dead_letter",
        "dead_lettered",
    }:
        return "failure"
    if candidate in {"no_effect", "unchanged"}:
        return "no_effect"
    event_candidate = event_type.lower()
    if "failed" in event_candidate or "locked" in event_candidate:
        return "failure"
    if "revoked" in event_candidate or "logout" in event_candidate:
        return "revoked"
    if any(
        marker in event_candidate
        for marker in (
            "succeeded",
            "completed",
            "created",
            "enabled",
            "disabled",
            "sent",
        )
    ):
        return "success"
    return "observed"


def _bucket_label(value: float) -> str:
    return str(value).rstrip("0").rstrip(".")
