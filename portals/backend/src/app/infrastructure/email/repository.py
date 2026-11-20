from __future__ import annotations

from datetime import datetime, timedelta
from uuid import uuid4

from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.infrastructure.db.command_results import affected_row_count
from app.infrastructure.db.models.email_outbox import EmailOutboxMessageModel
from app.infrastructure.email.contracts import ClaimedEmailDelivery
from app.infrastructure.security.contours import PortalContour
from app.modules.auth_hub.infrastructure.db.models import (
    AuthHubPasswordSetupTokenModel,
)


class PasswordDeliveryClaimLostError(RuntimeError):
    pass


class SQLAlchemyEmailDeliveryRepository:
    """Transaction-neutral outbox repository; caller owns commit/rollback."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def claim_batch(
        self,
        *,
        worker_id: str,
        batch_size: int,
        lease_seconds: int,
    ) -> list[ClaimedEmailDelivery]:
        now = (await self.session.execute(select(func.now()))).scalar_one()
        await self._terminalize_invalid(now=now)
        rows = (
            await self.session.execute(
                select(EmailOutboxMessageModel, AuthHubPasswordSetupTokenModel)
                .join(
                    AuthHubPasswordSetupTokenModel,
                    AuthHubPasswordSetupTokenModel.id
                    == EmailOutboxMessageModel.password_token_id,
                )
                .where(
                    EmailOutboxMessageModel.status.in_(("pending", "retry")),
                    EmailOutboxMessageModel.next_attempt_at <= now,
                    or_(
                        EmailOutboxMessageModel.claim_until.is_(None),
                        EmailOutboxMessageModel.claim_until <= now,
                    ),
                    AuthHubPasswordSetupTokenModel.consumed_at.is_(None),
                    AuthHubPasswordSetupTokenModel.expires_at > now,
                    AuthHubPasswordSetupTokenModel.contour
                    == EmailOutboxMessageModel.contour,
                    AuthHubPasswordSetupTokenModel.purpose
                    == EmailOutboxMessageModel.purpose,
                    AuthHubPasswordSetupTokenModel.email
                    == EmailOutboxMessageModel.recipient_email,
                )
                .order_by(
                    EmailOutboxMessageModel.next_attempt_at,
                    EmailOutboxMessageModel.created_at,
                    EmailOutboxMessageModel.id,
                )
                .limit(batch_size)
                .with_for_update(skip_locked=True, of=EmailOutboxMessageModel)
            )
        ).all()
        claimed: list[ClaimedEmailDelivery] = []
        for model, token in rows:
            if (
                model.password_token_id is None
                or model.contour is None
                or model.purpose not in {"setup", "reset"}
                or model.template_key is None
                or model.protected_capability is None
            ):
                self._terminalize(model, now=now, error_code="DELIVERY_ROW_INVALID")
                continue
            claim_token = uuid4()
            model.claim_token = claim_token
            model.claimed_by = worker_id
            model.claimed_at = now
            model.claim_until = now + timedelta(seconds=lease_seconds)
            model.dispatch_attempts += 1
            model.updated_at = now
            claimed.append(
                ClaimedEmailDelivery(
                    outbox_id=model.id,
                    token_id=model.password_token_id,
                    contour=PortalContour(model.contour),
                    purpose=model.purpose,
                    recipient_email=model.recipient_email,
                    template_key=model.template_key,
                    protected_capability=model.protected_capability,
                    claim_token=claim_token,
                    dispatch_attempts=model.dispatch_attempts,
                    token_hash=token.token_hash,
                    token_expires_at=token.expires_at,
                )
            )
        await self.session.flush()
        return claimed

    async def mark_sent(self, claim: ClaimedEmailDelivery) -> None:
        now = (await self.session.execute(select(func.now()))).scalar_one()
        result = await self.session.execute(
            update(EmailOutboxMessageModel)
            .where(
                EmailOutboxMessageModel.id == claim.outbox_id,
                EmailOutboxMessageModel.claim_token == claim.claim_token,
                EmailOutboxMessageModel.status.in_(("pending", "retry")),
            )
            .values(
                status="sent",
                sent_at=now,
                last_error=None,
                last_error_code=None,
                claim_token=None,
                claimed_by=None,
                claimed_at=None,
                claim_until=None,
                updated_at=now,
            )
        )
        if affected_row_count(result) != 1:
            raise PasswordDeliveryClaimLostError("Password delivery claim was lost.")

    async def mark_failed(
        self,
        claim: ClaimedEmailDelivery,
        *,
        error_code: str,
        retryable: bool,
        max_attempts: int,
        retry_after_seconds: int,
    ) -> str:
        now = (await self.session.execute(select(func.now()))).scalar_one()
        terminal = not retryable or claim.dispatch_attempts >= max_attempts
        status = "dead_letter" if terminal else "retry"
        values = {
            "status": status,
            "last_error": None,
            "last_error_code": safe_delivery_error_code(error_code),
            "claim_token": None,
            "claimed_by": None,
            "claimed_at": None,
            "claim_until": None,
            "updated_at": now,
            "next_attempt_at": now + timedelta(seconds=retry_after_seconds),
            "dead_lettered_at": now if terminal else None,
        }
        result = await self.session.execute(
            update(EmailOutboxMessageModel)
            .where(
                EmailOutboxMessageModel.id == claim.outbox_id,
                EmailOutboxMessageModel.claim_token == claim.claim_token,
                EmailOutboxMessageModel.status.in_(("pending", "retry")),
            )
            .values(**values)
        )
        if affected_row_count(result) != 1:
            raise PasswordDeliveryClaimLostError("Password delivery claim was lost.")
        return status

    async def _terminalize_invalid(self, *, now: datetime) -> None:
        await self.session.execute(
            update(EmailOutboxMessageModel)
            .where(
                EmailOutboxMessageModel.status.in_(("pending", "retry")),
                EmailOutboxMessageModel.password_token_id
                == AuthHubPasswordSetupTokenModel.id,
                or_(
                    AuthHubPasswordSetupTokenModel.consumed_at.is_not(None),
                    AuthHubPasswordSetupTokenModel.expires_at <= now,
                    AuthHubPasswordSetupTokenModel.contour
                    != EmailOutboxMessageModel.contour,
                    AuthHubPasswordSetupTokenModel.purpose
                    != EmailOutboxMessageModel.purpose,
                    AuthHubPasswordSetupTokenModel.email
                    != EmailOutboxMessageModel.recipient_email,
                ),
            )
            .values(
                status="dead_letter",
                last_error=None,
                last_error_code="TOKEN_UNAVAILABLE",
                dead_lettered_at=now,
                claim_token=None,
                claimed_by=None,
                claimed_at=None,
                claim_until=None,
                updated_at=now,
            )
        )

    @staticmethod
    def _terminalize(
        model: EmailOutboxMessageModel,
        *,
        now: datetime,
        error_code: str,
    ) -> None:
        model.status = "dead_letter"
        model.last_error = None
        model.last_error_code = error_code
        model.dead_lettered_at = now
        model.claim_token = None
        model.claimed_by = None
        model.claimed_at = None
        model.claim_until = None
        model.updated_at = now


def safe_delivery_error_code(value: str) -> str:
    candidate = value.strip().upper()
    if not candidate or len(candidate) > 64 or any(
        character not in "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_" for character in candidate
    ):
        return "DELIVERY_FAILED"
    return candidate
