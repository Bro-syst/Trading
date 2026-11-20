from __future__ import annotations

from typing import Protocol

from app.infrastructure.audit.security_events import SecurityAuditEvent


class AdminSecurityAuditWriter(Protocol):
    """Required transaction-local audit port for Admin security mutations."""

    async def write(self, event: SecurityAuditEvent) -> object: ...
