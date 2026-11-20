from __future__ import annotations

import asyncio
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.infrastructure.audit.security_events import (
    SecurityAuditEvent,
    SecurityAuditEventWriter,
)
from app.infrastructure.config.settings import Settings
from app.infrastructure.email.capability_protector import (
    PasswordDeliveryCapabilityProtector,
    PasswordDeliveryProtectionError,
)
from app.infrastructure.email.contracts import (
    ClaimedEmailDelivery,
    EmailProvider,
    EmailProviderError,
    OutgoingEmail,
)
from app.infrastructure.email.link_builder import build_password_delivery_link
from app.infrastructure.email.repository import (
    SQLAlchemyEmailDeliveryRepository,
    safe_delivery_error_code,
)
from app.infrastructure.observability.events import (
    log_password_delivery_batch,
    log_password_delivery_batch_failure,
)
from app.infrastructure.observability.metrics import portal_metrics
from app.infrastructure.security.opaque_tokens import OpaqueTokenService


@dataclass(frozen=True)
class PasswordDeliveryRunResult:
    claimed: int
    sent: int
    retried: int
    dead_lettered: int


class PasswordDeliveryBatchError(RuntimeError):
    """Safe process-boundary failure for an unexpected batch exception."""


class PasswordDeliveryRunner:
    def __init__(
        self,
        *,
        settings: Settings,
        session_factory: async_sessionmaker[AsyncSession],
        provider: EmailProvider,
        worker_id: str,
    ) -> None:
        self.settings = settings
        self.session_factory = session_factory
        self.provider = provider
        self.worker_id = worker_id
        self.protector = PasswordDeliveryCapabilityProtector(settings)
        self.token_service = OpaqueTokenService()

    async def run_once(self) -> PasswordDeliveryRunResult:
        async with self.session_factory() as session, session.begin():
            claimed = await SQLAlchemyEmailDeliveryRepository(session).claim_batch(
                worker_id=self.worker_id,
                batch_size=self.settings.email_delivery_batch_size,
                lease_seconds=self.settings.email_delivery_lease_seconds,
            )
        outcomes = await asyncio.gather(
            *(self._deliver(claim) for claim in claimed),
            return_exceptions=True,
        )
        failures = [outcome for outcome in outcomes if isinstance(outcome, BaseException)]
        if failures:
            portal_metrics.observe_delivery_failure()
            log_password_delivery_batch_failure()
            # Provider/runtime exception text can contain credentials, addresses
            # or payload fragments. Never let it cross the worker boundary.
            raise PasswordDeliveryBatchError(
                "Password delivery batch failed."
            ) from None
        result = PasswordDeliveryRunResult(
            claimed=len(claimed),
            sent=sum(outcome == "sent" for outcome in outcomes),
            retried=sum(outcome == "retry" for outcome in outcomes),
            dead_lettered=sum(outcome == "dead_letter" for outcome in outcomes),
        )
        portal_metrics.observe_delivery(
            claimed=result.claimed,
            sent=result.sent,
            retried=result.retried,
            dead_lettered=result.dead_lettered,
        )
        log_password_delivery_batch(
            claimed=result.claimed,
            sent=result.sent,
            retried=result.retried,
            dead_lettered=result.dead_lettered,
        )
        return result

    async def _deliver(self, claim: ClaimedEmailDelivery) -> str:
        if claim.token_expires_at <= datetime.now(UTC):
            return await self._record_failure(
                claim,
                error_code="TOKEN_UNAVAILABLE",
                retryable=False,
            )
        try:
            capability = self.protector.reveal(
                claim.protected_capability,
                outbox_id=claim.outbox_id,
                token_id=claim.token_id,
                contour=claim.contour,
                purpose=claim.purpose,
                template_key=claim.template_key,
            )
            if capability.recipient_email != claim.recipient_email:
                raise PasswordDeliveryProtectionError(
                    "Password-delivery recipient binding failed."
                )
            if not self.token_service.verify(capability.token, claim.token_hash):
                raise PasswordDeliveryProtectionError(
                    "Password-delivery token binding failed."
                )
            link = build_password_delivery_link(
                settings=self.settings,
                contour=claim.contour,
                purpose=claim.purpose,
                token=capability.token,
            )
            subject, body = _render_message(claim, link=link)
            await self.provider.send(
                OutgoingEmail(
                    message_id=claim.outbox_id,
                    recipient_email=claim.recipient_email,
                    subject=subject,
                    body_text=body,
                    idempotency_key=str(claim.outbox_id),
                )
            )
        except PasswordDeliveryProtectionError:
            return await self._record_failure(
                claim,
                error_code="CAPABILITY_INVALID",
                retryable=False,
            )
        except EmailProviderError as exc:
            return await self._record_failure(
                claim,
                error_code=exc.error_code,
                retryable=exc.retryable,
            )

        async with self.session_factory() as session, session.begin():
            await SQLAlchemyEmailDeliveryRepository(session).mark_sent(claim)
            await _audit_result(session, claim=claim, status="sent", error_code=None)
        return "sent"

    async def _record_failure(
        self,
        claim: ClaimedEmailDelivery,
        *,
        error_code: str,
        retryable: bool,
    ) -> str:
        safe_error_code = safe_delivery_error_code(error_code)
        retry_after = _retry_delay_seconds(
            attempt=claim.dispatch_attempts,
            base=self.settings.email_delivery_retry_base_seconds,
            maximum=self.settings.email_delivery_retry_max_seconds,
        )
        async with self.session_factory() as session, session.begin():
            status = await SQLAlchemyEmailDeliveryRepository(session).mark_failed(
                claim,
                error_code=safe_error_code,
                retryable=retryable,
                max_attempts=self.settings.email_delivery_max_attempts,
                retry_after_seconds=retry_after,
            )
            await _audit_result(
                session,
                claim=claim,
                status=status,
                error_code=safe_error_code,
            )
        return status


def _render_message(
    claim: ClaimedEmailDelivery,
    *,
    link: str,
) -> tuple[str, str]:
    portal = "Admin Portal" if claim.contour.value == "admin_panel" else "Client Portal"
    action = "set" if claim.purpose == "setup" else "reset"
    subject = f"{portal}: {action} your password"
    body = (
        f"Use the link below to {action} your {portal} password.\n\n"
        f"{link}\n\n"
        "If you did not request this action, ignore this message."
    )
    return subject, body


def _retry_delay_seconds(*, attempt: int, base: int, maximum: int) -> int:
    capped = min(maximum, base * (2 ** max(0, attempt - 1)))
    jitter_bound = max(1, min(base, capped // 4 or 1))
    return min(maximum, capped + secrets.randbelow(jitter_bound))


async def _audit_result(
    session: AsyncSession,
    *,
    claim: ClaimedEmailDelivery,
    status: str,
    error_code: str | None,
) -> None:
    metadata: dict[str, object] = {
        "outbox_id": str(claim.outbox_id),
        "purpose": claim.purpose,
        "attempt": claim.dispatch_attempts,
        "status": status,
    }
    if error_code is not None:
        metadata["failure_class"] = error_code
    await SecurityAuditEventWriter(session).write(
        SecurityAuditEvent(
            event_type=f"password_delivery.{status}",
            contour=claim.contour,
            metadata=metadata,
        )
    )
