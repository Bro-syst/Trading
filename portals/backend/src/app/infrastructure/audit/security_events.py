from collections.abc import Mapping
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.infrastructure.db.models.security_audit_event import SecurityAuditEventModel
from app.infrastructure.observability.metrics import queue_auth_security_outcome
from app.infrastructure.security.contours import PortalContour
from app.infrastructure.security.safe_metadata import safe_metadata_copy


@dataclass(frozen=True)
class SecurityAuditEvent:
    event_type: str
    contour: PortalContour | None = None
    subject_id: UUID | None = None
    session_id: UUID | None = None
    ip_address: str | None = None
    user_agent: str | None = None
    metadata: Mapping[str, object] | None = None


class SecurityAuditEventWriter:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def write(self, event: SecurityAuditEvent) -> SecurityAuditEventModel:
        metadata = safe_metadata_copy(event.metadata, path="audit.metadata")
        model = SecurityAuditEventModel(
            event_type=event.event_type,
            contour=event.contour.value if event.contour else None,
            subject_id=event.subject_id,
            session_id=event.session_id,
            ip_address=event.ip_address,
            user_agent=event.user_agent,
            metadata_json=metadata,
        )
        self.session.add(model)
        await self.session.flush()
        result = metadata.get("result")
        queue_auth_security_outcome(
            self.session,
            event_type=event.event_type,
            contour=event.contour.value if event.contour else None,
            result=result if isinstance(result, str) else None,
        )
        return model
