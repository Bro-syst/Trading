from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

from app.infrastructure.security.contours import PortalContour

PasswordDeliveryPurpose = Literal["setup", "reset"]


@dataclass(frozen=True)
class PasswordDeliveryCapability:
    token: str = field(repr=False)
    recipient_email: str = field(repr=False)


@dataclass(frozen=True)
class ClaimedEmailDelivery:
    outbox_id: UUID
    token_id: UUID
    contour: PortalContour
    purpose: PasswordDeliveryPurpose
    recipient_email: str = field(repr=False)
    template_key: str
    protected_capability: str = field(repr=False)
    claim_token: UUID = field(repr=False)
    dispatch_attempts: int
    token_hash: str = field(repr=False)
    token_expires_at: datetime


@dataclass(frozen=True)
class OutgoingEmail:
    message_id: UUID
    recipient_email: str = field(repr=False)
    subject: str
    body_text: str = field(repr=False)
    idempotency_key: str


class EmailProvider(Protocol):
    async def send(self, message: OutgoingEmail) -> None: ...


class EmailProviderError(RuntimeError):
    def __init__(self, error_code: str, *, retryable: bool) -> None:
        super().__init__(error_code)
        self.error_code = error_code
        self.retryable = retryable
