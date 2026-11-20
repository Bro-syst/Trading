from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from app.infrastructure.audit.security_events import SecurityAuditEvent
from app.infrastructure.config.settings import Settings
from app.infrastructure.security.contours import PortalContour
from app.infrastructure.security.csrf import is_allowed_same_origin
from app.infrastructure.security.jwt_tokens import AccessTokenService
from app.infrastructure.security.opaque_tokens import OpaqueTokenService
from app.infrastructure.security.session_lifecycle import (
    SessionRevocationReason,
    next_idle_expiry,
)
from app.infrastructure.security.totp import StandardTOTPService
from app.modules.client_iam.application.auth_dto import (
    ClientAuthIdentity,
    ClientPrincipal,
    IssuedClientSession,
)
from app.modules.client_iam.application.auth_ports import ClientAuthUnitOfWork
from app.modules.client_iam.application.errors import ClientAuthError, client_error
from app.modules.client_iam.application.ports import ClientIAMAuditWriter
from app.modules.client_iam.application.totp_dto import (
    ClientTOTPDisabledState,
    ClientTOTPEnabledState,
    ClientTOTPEnrollmentSummary,
    ClientTOTPIdentity,
    ClientTOTPLoginChallenge,
    ClientTOTPOperatorResetResult,
    ClientTOTPPendingProvisioningState,
    ClientTOTPPendingSummaryState,
    ClientTOTPState,
)
from app.modules.client_iam.application.totp_ports import ClientTOTPRepository
from app.modules.client_iam.infrastructure.security.refresh_tokens import (
    RefreshTokenService,
)

CLIENT_CONTOUR = PortalContour.CLIENT_PANEL


class ClientTOTPService:
    def __init__(
        self,
        *,
        settings: Settings,
        repository: ClientTOTPRepository,
        unit_of_work: ClientAuthUnitOfWork,
        audit_writer: ClientIAMAuditWriter,
        totp_service: StandardTOTPService | None = None,
        token_service: OpaqueTokenService | None = None,
        access_tokens: AccessTokenService | None = None,
        refresh_tokens: RefreshTokenService | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.settings = settings
        self.repository = repository
        self.unit_of_work = unit_of_work
        self.audit_writer = audit_writer
        self.totp = totp_service or StandardTOTPService(settings=settings)
        self.tokens = token_service or OpaqueTokenService()
        self.access_tokens = access_tokens or AccessTokenService(settings)
        self.refresh_tokens = refresh_tokens or RefreshTokenService(
            settings,
            opaque_tokens=self.tokens,
        )
        self.clock = clock or (lambda: datetime.now(UTC))

    async def status(self, principal: ClientPrincipal) -> ClientTOTPState:
        identity = await self._active_identity(principal.identity.user_id)
        pending = await self.repository.get_pending_totp_enrollment_summary(
            user_id=identity.user_id
        )
        if pending is not None and pending.expires_at > self.clock():
            return self._pending_state(identity=identity, enrollment=pending)
        return self._terminal_state(enabled=identity.totp_enabled)

    async def begin_enrollment(self, principal: ClientPrincipal) -> ClientTOTPState:
        committed = False
        try:
            identity = await self._active_identity(
                principal.identity.user_id,
                for_update=True,
            )
            now = self.clock()
            secret = self.totp.generate_secret()
            enrollment = await self.repository.replace_pending_totp_enrollment(
                user_id=identity.user_id,
                secret=secret,
                expires_at=now
                + timedelta(seconds=self.settings.totp_pending_enrollment_ttl_seconds),
                now=now,
            )
            await self._audit(
                event_type="client.auth.totp_enrollment_started",
                identity=identity,
                metadata={"enrollment_id": str(enrollment.id)},
            )
            await self.unit_of_work.commit()
            committed = True
            provisioning = self.totp.build_provisioning_data(
                secret=secret,
                account_name=identity.email,
            )
            return ClientTOTPPendingProvisioningState(
                enrollment_id=enrollment.id,
                expires_at=enrollment.expires_at,
                issuer=provisioning.issuer,
                account_label=provisioning.account_label,
                otpauth_uri=provisioning.otpauth_uri,
                manual_setup_key=provisioning.manual_entry_key,
            )
        except Exception:
            if not committed:
                await self.unit_of_work.rollback()
            raise

    async def confirm_enrollment(
        self,
        *,
        principal: ClientPrincipal,
        enrollment_id: UUID,
        code: str,
    ) -> ClientTOTPState:
        committed = False
        try:
            now = self.clock()
            identity = await self._active_identity(
                principal.identity.user_id,
                for_update=True,
            )
            candidate = self._validated_code(code)
            if candidate is None:
                raise _error("totp_code_invalid")
            enrollment = await self.repository.get_totp_enrollment_for_update(
                enrollment_id=enrollment_id,
                user_id=identity.user_id,
                now=now,
            )
            if (
                enrollment is None
                or enrollment.confirmed_at is not None
                or enrollment.invalidated_at is not None
                or enrollment.expires_at <= now
            ):
                raise _error("totp_enrollment_invalid")
            enrollment_secret = enrollment.secret
            enrollment_key = enrollment.id
            if not self.totp.verify_code(
                secret=enrollment_secret,
                code=candidate,
                at_time=now,
            ):
                del enrollment_secret, enrollment
                raise _error("totp_code_invalid")
            enabled = await self.repository.enable_totp_from_enrollment(
                enrollment_id=enrollment_key,
                user_id=identity.user_id,
                secret=enrollment_secret,
                now=now,
            )
            del enrollment_secret, enrollment
            if not enabled:
                raise _error("totp_enrollment_invalid")
            await self.repository.invalidate_totp_challenges(
                user_id=identity.user_id,
                now=now,
            )
            await self._audit(
                event_type="client.auth.totp_enabled",
                identity=identity,
                metadata={"enrollment_id": str(enrollment_key)},
            )
            await self.unit_of_work.commit()
            committed = True
            return self._terminal_state(enabled=True)
        except Exception:
            if not committed:
                await self.unit_of_work.rollback()
            raise

    async def disable(
        self,
        *,
        principal: ClientPrincipal,
        code: str,
    ) -> ClientTOTPState:
        committed = False
        try:
            now = self.clock()
            candidate = self._validated_code(code)
            if candidate is None:
                raise _error("totp_code_invalid")
            identity = await self._active_identity(
                principal.identity.user_id,
                for_update=True,
            )
            if not identity.totp_enabled:
                raise _error("totp_code_invalid")
            factor = await self.repository.get_totp_factor_for_update(
                user_id=principal.identity.user_id,
            )
            if factor is None:
                raise _error("totp_code_invalid")
            identity = self._require_active_identity(factor.identity)
            code_matches = bool(
                identity.totp_enabled
                and self.totp.verify_code(
                    secret=factor.secret,
                    code=candidate,
                    at_time=now,
                )
            )
            del factor
            if not code_matches:
                raise _error("totp_code_invalid")
            await self.repository.invalidate_totp_enrollments(
                user_id=identity.user_id,
                now=now,
            )
            await self.repository.invalidate_totp_challenges(
                user_id=identity.user_id,
                now=now,
            )
            if not await self.repository.disable_totp(
                user_id=identity.user_id,
                now=now,
            ):
                raise RuntimeError("Client TOTP identity invariant is broken.")
            await self._audit(
                event_type="client.auth.totp_disabled",
                identity=identity,
            )
            await self.unit_of_work.commit()
            committed = True
            return self._terminal_state(enabled=False)
        except Exception:
            if not committed:
                await self.unit_of_work.rollback()
            raise

    async def verify_login_challenge(
        self,
        *,
        challenge_token: str,
        code: str,
        origin: str | None,
        referer: str | None,
        user_agent: str | None,
        ip_address: str | None,
    ) -> IssuedClientSession:
        self._enforce_public_origin(origin=origin, referer=referer)
        committed = False
        try:
            now = self.clock()
            token_hash = self.tokens.hash(challenge_token)
            try:
                challenge = await self.repository.get_totp_login_challenge_for_update(
                    token_hash
                )
            except RuntimeError as exc:
                raise _error("client_login_challenge_invalid") from exc
            if challenge is None:
                raise _error("client_login_challenge_invalid")
            if challenge.consumed_at is not None:
                raise _error("client_login_challenge_consumed")
            if challenge.invalidated_at is not None:
                code_name = (
                    "client_login_challenge_attempts_exceeded"
                    if challenge.attempt_count >= challenge.max_attempts
                    else "client_login_challenge_invalid"
                )
                raise _error(code_name)
            if challenge.expires_at <= now:
                raise _error("client_login_challenge_expired")

            identity = challenge.identity
            if (
                identity.account_status != "active"
                or identity.user_status != "active"
                or identity.auth_status != "active"
                or not identity.totp_enabled
            ):
                raise _error("client_login_challenge_invalid")

            candidate = self._validated_code(code)
            factor = (
                await self.repository.get_totp_factor_for_update(
                    user_id=identity.user_id,
                )
                if candidate is not None
                else None
            )
            code_matches = False
            if (
                factor is not None
                and candidate is not None
                and factor.identity == identity
            ):
                code_matches = self.totp.verify_code(
                    secret=factor.secret,
                    code=candidate,
                    at_time=now,
                )
            del factor
            if not code_matches:
                failure = await self._record_challenge_failure(
                    challenge=challenge,
                    now=now,
                )
                await self.unit_of_work.commit()
                committed = True
                raise failure

            consumed = await self.repository.consume_totp_login_challenge(
                challenge_id=challenge.id,
                user_id=identity.user_id,
                token_hash=token_hash,
                now=now,
            )
            if not consumed:
                raise _error("client_login_challenge_consumed")
            session_identity = await self.repository.set_login_protection(
                user_id=identity.user_id,
                failed_login_attempts=0,
                locked_until=None,
                last_login_at=now,
                now=now,
            )
            issued = await self._create_session(
                identity=session_identity,
                now=now,
                user_agent=user_agent,
                ip_address=ip_address,
            )
            await self._audit(
                event_type="client.auth.totp_login_succeeded",
                identity=session_identity,
                session_id=issued.session.id,
                metadata={"challenge_id": str(challenge.id)},
            )
            await self.unit_of_work.commit()
            committed = True
            return issued
        except Exception:
            if not committed:
                await self.unit_of_work.rollback()
            raise

    async def reset_by_operator(self, user_id: UUID) -> ClientTOTPOperatorResetResult:
        committed = False
        try:
            now = self.clock()
            identity = await self.repository.get_totp_identity_by_user_id(
                user_id,
                for_update=True,
            )
            if identity is None:
                raise client_error("client_user_not_found")
            invalidated_enrollments = (
                await self.repository.invalidate_totp_enrollments(
                    user_id=user_id,
                    now=now,
                )
            )
            invalidated_challenges = (
                await self.repository.invalidate_totp_challenges(
                    user_id=user_id,
                    now=now,
                )
            )
            if not await self.repository.disable_totp(user_id=user_id, now=now):
                raise RuntimeError("Client TOTP identity invariant is broken.")
            revoked = await self.repository.revoke_subject_sessions(
                subject_id=user_id,
                now=now,
                reason=SessionRevocationReason.TOTP_RESET,
            )
            await self._audit(
                event_type="client.auth.totp_reset_by_operator",
                identity=identity,
                metadata={
                    "revoked_sessions": revoked,
                    "invalidated_enrollments": invalidated_enrollments,
                    "invalidated_challenges": invalidated_challenges,
                },
            )
            await self.unit_of_work.commit()
            committed = True
            return ClientTOTPOperatorResetResult(
                client_user_id=user_id,
                revoked_sessions=revoked,
                invalidated_enrollments=invalidated_enrollments,
                invalidated_challenges=invalidated_challenges,
            )
        except Exception:
            if not committed:
                await self.unit_of_work.rollback()
            raise

    async def _record_challenge_failure(
        self,
        *,
        challenge: ClientTOTPLoginChallenge,
        now: datetime,
    ) -> ClientAuthError:
        attempts = challenge.attempt_count + 1
        exceeded = attempts >= challenge.max_attempts
        invalidated_at = now if exceeded else None
        locked_until = (
            now + timedelta(seconds=self.settings.client_login_lock_seconds)
            if exceeded
            else None
        )
        updated = await self.repository.record_totp_challenge_failure(
            challenge_id=challenge.id,
            user_id=challenge.identity.user_id,
            expected_attempt_count=challenge.attempt_count,
            attempt_count=attempts,
            invalidated_at=invalidated_at,
            locked_until=locked_until,
            now=now,
        )
        if not updated:
            return _error("client_login_challenge_invalid")
        await self._audit(
            event_type="client.auth.totp_challenge_failed",
            identity=challenge.identity,
            metadata={
                "challenge_id": str(challenge.id),
                "failed_attempts": attempts,
            },
        )
        return _error(
            "client_login_challenge_attempts_exceeded"
            if exceeded
            else "totp_code_invalid"
        )

    async def _create_session(
        self,
        *,
        identity: ClientAuthIdentity,
        now: datetime,
        user_agent: str | None,
        ip_address: str | None,
    ) -> IssuedClientSession:
        session_id = uuid4()
        refresh = self.refresh_tokens.issue(
            contour=CLIENT_CONTOUR,
            session_id=session_id,
        )
        csrf = self.tokens.generate()
        session = await self.repository.create_session(
            session_id=session_id,
            contour=CLIENT_CONTOUR,
            subject_id=identity.user_id,
            refresh_token_hash=refresh.token_hash,
            csrf_token_hash=csrf.token_hash,
            user_agent=_bounded(user_agent, 512),
            ip_address=_bounded(ip_address, 64),
            now=now,
            expires_at=now + timedelta(seconds=self.settings.refresh_token_ttl_seconds),
            idle_expires_at=next_idle_expiry(
                now=now,
                absolute_expires_at=now
                + timedelta(seconds=self.settings.refresh_token_ttl_seconds),
                idle_timeout_seconds=self.settings.session_idle_timeout_seconds,
            ),
        )
        return IssuedClientSession(
            identity=identity,
            session=session,
            access_token=self.access_tokens.issue(
                contour=CLIENT_CONTOUR,
                subject_id=identity.user_id,
                session_id=session.id,
                now=now,
            ),
            refresh_token=refresh.raw,
            csrf_token=csrf.raw,
        )

    async def _active_identity(
        self,
        user_id: UUID,
        *,
        for_update: bool = False,
    ) -> ClientTOTPIdentity:
        identity = await self.repository.get_totp_identity_by_user_id(
            user_id,
            for_update=for_update,
        )
        if identity is None:
            raise _error("client_session_invalid")
        return self._require_active_identity(identity)

    @staticmethod
    def _require_active_identity(identity: ClientTOTPIdentity) -> ClientTOTPIdentity:
        if identity.account_status != "active":
            raise _error("client_account_inactive")
        if identity.user_status != "active":
            raise _error("client_user_inactive")
        if identity.auth_status != "active":
            raise _error("client_session_invalid")
        return identity

    def _pending_state(
        self,
        *,
        identity: ClientTOTPIdentity,
        enrollment: ClientTOTPEnrollmentSummary,
    ) -> ClientTOTPPendingSummaryState:
        return ClientTOTPPendingSummaryState(
            enrollment_id=enrollment.id,
            expires_at=enrollment.expires_at,
            issuer=self.totp.issuer_name,
            account_label=identity.email,
        )

    @staticmethod
    def _terminal_state(*, enabled: bool) -> ClientTOTPEnabledState | ClientTOTPDisabledState:
        return ClientTOTPEnabledState() if enabled else ClientTOTPDisabledState()

    def _validated_code(self, code: str) -> str | None:
        candidate = code.strip()
        if len(candidate) != self.totp.digits or not candidate.isdigit():
            return None
        return candidate

    def _enforce_public_origin(
        self,
        *,
        origin: str | None,
        referer: str | None,
    ) -> None:
        if not is_allowed_same_origin(
            origin=origin,
            referer=referer,
            allowed_origins=(self.settings.client_panel_frontend_origin,),
        ):
            raise _error("client_public_origin_forbidden")

    async def _audit(
        self,
        *,
        event_type: str,
        identity: ClientAuthIdentity | ClientTOTPIdentity,
        session_id: UUID | None = None,
        metadata: dict[str, object] | None = None,
    ) -> None:
        safe_metadata = dict(metadata or {})
        safe_metadata.update(
            {
                "client_account_id": str(identity.client_account_id),
                "client_user_id": str(identity.user_id),
            }
        )
        await self.audit_writer.write(
            SecurityAuditEvent(
                event_type=event_type,
                contour=CLIENT_CONTOUR,
                subject_id=identity.user_id,
                session_id=session_id,
                metadata=safe_metadata,
            )
        )


def _bounded(value: str | None, max_length: int) -> str | None:
    return value[:max_length] if value else None


def _error(code: str) -> ClientAuthError:
    return ClientAuthError(code)
