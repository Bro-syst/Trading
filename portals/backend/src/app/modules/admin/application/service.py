from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import Literal, Protocol
from uuid import UUID

from app.common.api_errors import APIError
from app.common.totp import validate_totp_code
from app.infrastructure.audit.security_events import SecurityAuditEvent
from app.infrastructure.config.settings import Settings
from app.infrastructure.security.contours import PortalContour
from app.infrastructure.security.csrf import is_allowed_same_origin
from app.infrastructure.security.jwt_tokens import (
    AccessTokenClaims,
    AccessTokenError,
    AccessTokenService,
)
from app.infrastructure.security.opaque_tokens import OpaqueTokenService
from app.infrastructure.security.password_hasher import ScryptPasswordHasher
from app.infrastructure.security.password_policy import (
    PasswordPolicyViolation,
    validate_password,
)
from app.infrastructure.security.refresh_rotation import RefreshSessionState, RefreshTokenRotator
from app.infrastructure.security.session_lifecycle import (
    SessionRevocationReason,
    next_idle_expiry,
    session_is_expired,
)
from app.infrastructure.security.totp import StandardTOTPService
from app.modules.admin.application.ports import AdminSecurityAuditWriter
from app.modules.auth_hub.application.service import (
    AuthHubService,
    AuthHubTokenRecord,
    ConsumedHandoff,
    normalize_email,
)

ADMIN_CONTOUR = PortalContour.ADMIN_PANEL


@dataclass(frozen=True)
class AdminUser:
    id: UUID
    email: str
    role: str
    status: str
    created_at: datetime
    updated_at: datetime | None
    last_login_at: datetime | None
    totp_enabled: bool = False
    totp_secret: str | None = field(default=None, repr=False)


@dataclass(frozen=True)
class AdminSession:
    id: UUID
    subject_id: UUID
    refresh_token_hash: str = field(repr=False)
    csrf_token_hash: str = field(repr=False)
    token_version: int
    created_at: datetime
    expires_at: datetime
    revoked_at: datetime | None
    last_seen_at: datetime | None = None
    idle_expires_at: datetime | None = None
    revocation_reason: str | None = None
    user_agent: str | None = None
    ip_address: str | None = None
    rotated_at: datetime | None = None
    reuse_detected_at: datetime | None = None


@dataclass(frozen=True)
class IssuedAdminSession:
    admin: AdminUser
    session: AdminSession
    access_token: str = field(repr=False)
    refresh_token: str = field(repr=False)
    csrf_token: str = field(repr=False)


@dataclass(frozen=True)
class AdminTOTPRequired:
    challenge_token: str = field(repr=False)
    expires_at: datetime
    auth_state: Literal["totp_required"] = field(default="totp_required", init=False)


@dataclass(frozen=True)
class AdminTOTPLoginChallenge:
    id: UUID
    admin_id: UUID
    expires_at: datetime
    attempt_count: int
    max_attempts: int
    consumed_at: datetime | None
    invalidated_at: datetime | None
    admin: AdminUser


@dataclass(frozen=True)
class TOTPEnrollment:
    id: UUID
    admin_id: UUID
    secret: str = field(repr=False)
    expires_at: datetime
    confirmed_at: datetime | None


class AdminRepository(Protocol):
    async def get_admin(
        self,
        admin_id: UUID,
        *,
        for_update: bool = False,
    ) -> AdminUser | None: ...

    async def get_admin_by_email(self, email_normalized: str) -> AdminUser | None: ...

    async def get_auth_account_status(
        self,
        *,
        email_normalized: str,
        contour: PortalContour,
    ) -> str | None: ...

    async def list_admins(self) -> list[AdminUser]: ...

    async def create_admin(
        self,
        *,
        email: str,
        email_normalized: str,
        role: str,
        password_hash: str,
        now: datetime,
    ) -> AdminUser: ...

    async def set_admin_status(
        self, *, admin_id: UUID, status: str, now: datetime
    ) -> AdminUser: ...

    async def set_admin_totp(
        self,
        *,
        admin_id: UUID,
        secret: str | None,
        enabled: bool,
        now: datetime,
    ) -> AdminUser: ...

    async def update_admin_last_login(self, *, admin_id: UUID, now: datetime) -> None: ...

    async def replace_totp_login_challenge(
        self,
        *,
        admin_id: UUID,
        token_hash: str,
        expires_at: datetime,
        max_attempts: int,
        now: datetime,
    ) -> None: ...

    async def get_totp_login_challenge_for_update(
        self,
        token_hash: str,
    ) -> AdminTOTPLoginChallenge | None: ...

    async def record_totp_challenge_failure(
        self,
        *,
        challenge_id: UUID,
        admin_id: UUID,
        expected_attempt_count: int,
        attempt_count: int,
        invalidated_at: datetime | None,
        now: datetime,
    ) -> bool: ...

    async def consume_totp_login_challenge(
        self,
        *,
        challenge_id: UUID,
        admin_id: UUID,
        token_hash: str,
        now: datetime,
    ) -> bool: ...

    async def invalidate_totp_login_challenges(
        self,
        *,
        admin_id: UUID,
        now: datetime,
    ) -> int: ...

    async def create_admin_password_reset_token(
        self,
        *,
        email_normalized: str,
        token_hash: str,
        raw_token: str,
        expires_at: datetime,
        now: datetime,
    ) -> UUID | None: ...

    async def claim_admin_password_token(
        self,
        *,
        token_hash: str,
        purpose: Literal["setup", "reset"],
        now: datetime,
    ) -> AuthHubTokenRecord | None: ...

    async def get_admin_password_token(self, token_hash: str) -> AuthHubTokenRecord | None: ...

    async def update_admin_password(
        self,
        *,
        admin_id: UUID,
        password_hash: str,
        now: datetime,
    ) -> None: ...

    async def create_session(
        self,
        *,
        contour: PortalContour,
        subject_id: UUID,
        refresh_token_hash: str,
        csrf_token_hash: str,
        user_agent: str | None,
        ip_address: str | None,
        now: datetime,
        expires_at: datetime,
        idle_expires_at: datetime,
    ) -> AdminSession: ...

    async def get_session(self, session_id: UUID) -> AdminSession | None: ...

    async def get_session_by_refresh_hash(self, refresh_token_hash: str) -> AdminSession | None: ...

    async def list_sessions(self, *, subject_id: UUID, now: datetime) -> list[AdminSession]: ...

    async def rotate_session_if_current(
        self,
        *,
        contour: PortalContour,
        session_id: UUID,
        expected_refresh_token_hash: str,
        expected_token_version: int,
        new_refresh_token_hash: str,
        new_csrf_token_hash: str,
        now: datetime,
        expires_at: datetime,
        idle_expires_at: datetime,
    ) -> AdminSession | None: ...

    async def revoke_session(
        self,
        *,
        session_id: UUID,
        subject_id: UUID,
        now: datetime,
        reason: SessionRevocationReason,
    ) -> int: ...

    async def revoke_subject_sessions(
        self,
        *,
        subject_id: UUID,
        now: datetime,
        reason: SessionRevocationReason,
        except_session_id: UUID | None = None,
    ) -> int: ...

    async def mark_session_reuse(
        self,
        *,
        contour: PortalContour,
        session_id: UUID,
        now: datetime,
        reason: SessionRevocationReason,
    ) -> None: ...

    async def create_totp_enrollment(
        self,
        *,
        admin_id: UUID,
        secret: str,
        expires_at: datetime,
    ) -> TOTPEnrollment: ...

    async def get_totp_enrollment(
        self,
        enrollment_id: UUID,
        *,
        for_update: bool = False,
    ) -> TOTPEnrollment | None: ...

    async def confirm_totp_enrollment(self, *, enrollment_id: UUID, now: datetime) -> None: ...


class AdminUnitOfWork(Protocol):
    async def commit(self) -> None: ...

    async def rollback(self) -> None: ...


@dataclass(frozen=True)
class AdminPrincipal:
    admin: AdminUser
    session: AdminSession
    claims: AccessTokenClaims


class AdminService:
    def __init__(
        self,
        *,
        settings: Settings,
        repository: AdminRepository,
        unit_of_work: AdminUnitOfWork,
        auth_hub_service: AuthHubService,
        audit_writer: AdminSecurityAuditWriter,
        token_service: OpaqueTokenService | None = None,
        access_tokens: AccessTokenService | None = None,
        refresh_rotator: RefreshTokenRotator | None = None,
        password_hasher: ScryptPasswordHasher | None = None,
        totp_service: StandardTOTPService | None = None,
    ) -> None:
        self.settings = settings
        self.repository = repository
        self.unit_of_work = unit_of_work
        self.auth_hub_service = auth_hub_service
        self.audit_writer = audit_writer
        self.token_service = token_service or OpaqueTokenService()
        self.access_tokens = access_tokens or AccessTokenService(settings)
        self.refresh_rotator = refresh_rotator or RefreshTokenRotator(self.token_service)
        self.password_hasher = password_hasher or ScryptPasswordHasher()
        self.totp_service = totp_service or StandardTOTPService(settings=settings)

    async def login(
        self,
        *,
        email: str,
        password: str,
        origin: str | None,
        referer: str | None,
        user_agent: str | None,
        ip_address: str | None,
    ) -> IssuedAdminSession | AdminTOTPRequired:
        self._enforce_admin_public_origin(origin=origin, referer=referer)
        committed = False
        try:
            consumed = await self.auth_hub_service.authenticate_for_contour(
                email=email,
                password=password,
                expected_contour=ADMIN_CONTOUR,
            )
            admin = await self._require_active_admin(
                consumed.subject_id,
                for_update=True,
            )
            if admin.totp_enabled:
                if not admin.totp_secret:
                    raise RuntimeError("Admin TOTP identity invariant is broken.")
                now = datetime.now(UTC)
                challenge_token = self.token_service.generate()
                expires_at = now + timedelta(
                    seconds=self.settings.admin_totp_login_challenge_ttl_seconds
                )
                await self.repository.replace_totp_login_challenge(
                    admin_id=admin.id,
                    token_hash=challenge_token.token_hash,
                    expires_at=expires_at,
                    max_attempts=self.settings.admin_totp_login_challenge_max_attempts,
                    now=now,
                )
                await self._audit(
                    event_type="admin.auth.login_challenge_created",
                    actor_id=None,
                    target_admin_id=admin.id,
                    result="challenge_required",
                    ip_address=ip_address,
                    user_agent=user_agent,
                )
                await self.unit_of_work.commit()
                committed = True
                return AdminTOTPRequired(
                    challenge_token=challenge_token.raw,
                    expires_at=expires_at,
                )
            issued = await self._issue_session_for_authenticated_account(
                consumed=consumed,
                user_agent=user_agent,
                ip_address=ip_address,
                event_type="admin.auth.login_succeeded",
            )
            committed = True
            return issued
        except APIError as exc:
            if not committed:
                try:
                    target = await self.repository.get_admin_by_email(
                        normalize_email(email)
                    )
                    await self._audit(
                        event_type="admin.auth.login_failed",
                        actor_id=None,
                        target_admin_id=target.id if target else None,
                        result="failed",
                        ip_address=ip_address,
                        user_agent=user_agent,
                        metadata={"reason": exc.code},
                    )
                    await self.unit_of_work.commit()
                    committed = True
                except Exception:
                    await self.unit_of_work.rollback()
                    raise
            raise
        except Exception:
            if not committed:
                await self.unit_of_work.rollback()
            raise

    async def verify_totp_login_challenge(
        self,
        *,
        challenge_token: str,
        code: str,
        origin: str | None,
        referer: str | None,
        user_agent: str | None,
        ip_address: str | None,
    ) -> IssuedAdminSession:
        self._enforce_admin_public_origin(origin=origin, referer=referer)
        committed = False
        try:
            now = datetime.now(UTC)
            token_hash = self.token_service.hash(challenge_token)
            challenge = await self.repository.get_totp_login_challenge_for_update(
                token_hash
            )
            if challenge is None:
                raise self._challenge_error("admin_login_challenge_invalid")
            if challenge.consumed_at is not None:
                raise self._challenge_error(
                    "admin_login_challenge_consumed",
                    status_code=409,
                )
            if challenge.invalidated_at is not None:
                reason = (
                    "admin_login_challenge_attempts_exceeded"
                    if challenge.attempt_count >= challenge.max_attempts
                    else "admin_login_challenge_invalid"
                )
                raise self._challenge_error(reason)
            if challenge.expires_at <= now:
                raise self._challenge_error("admin_login_challenge_expired")

            admin = challenge.admin
            if (
                admin.status != "active"
                or not admin.totp_enabled
                or not admin.totp_secret
            ):
                raise self._challenge_error("admin_login_challenge_invalid")

            try:
                candidate = validate_totp_code(
                    code=code,
                    digits=self.totp_service.digits,
                )
            except APIError:
                candidate = None
            code_matches = bool(
                candidate
                and self.totp_service.verify_code(
                    secret=admin.totp_secret,
                    code=candidate,
                    at_time=now,
                )
            )
            if not code_matches:
                attempts = challenge.attempt_count + 1
                exhausted = attempts >= challenge.max_attempts
                updated = await self.repository.record_totp_challenge_failure(
                    challenge_id=challenge.id,
                    admin_id=admin.id,
                    expected_attempt_count=challenge.attempt_count,
                    attempt_count=attempts,
                    invalidated_at=now if exhausted else None,
                    now=now,
                )
                if not updated:
                    raise self._challenge_error("admin_login_challenge_invalid")
                await self._audit(
                    event_type="admin.auth.login_challenge_failed",
                    actor_id=None,
                    target_admin_id=admin.id,
                    result="attempts_exceeded" if exhausted else "failed",
                    ip_address=ip_address,
                    user_agent=user_agent,
                    metadata={
                        "challenge_id": str(challenge.id),
                        "failed_attempts": attempts,
                    },
                )
                await self.unit_of_work.commit()
                committed = True
                if exhausted:
                    raise self._challenge_error(
                        "admin_login_challenge_attempts_exceeded"
                    )
                raise APIError(
                    status_code=400,
                    code="admin_totp_code_invalid",
                    message="Authenticator code is invalid.",
                )

            consumed = await self.repository.consume_totp_login_challenge(
                challenge_id=challenge.id,
                admin_id=admin.id,
                token_hash=token_hash,
                now=now,
            )
            if not consumed:
                raise self._challenge_error(
                    "admin_login_challenge_consumed",
                    status_code=409,
                )
            issued = await self._issue_session_for_authenticated_account(
                consumed=ConsumedHandoff(
                    target_contour=ADMIN_CONTOUR,
                    subject_id=admin.id,
                    email=admin.email,
                ),
                user_agent=user_agent,
                ip_address=ip_address,
                event_type="admin.auth.totp_login_succeeded",
                metadata={"challenge_id": str(challenge.id)},
            )
            committed = True
            return issued
        except Exception:
            if not committed:
                await self.unit_of_work.rollback()
            raise

    async def current_principal(self, access_token: str | None) -> AdminPrincipal:
        if not access_token:
            raise APIError(
                status_code=401, code="admin_session_missing", message="Not authenticated."
            )
        try:
            claims = self.access_tokens.decode(access_token, expected_contour=ADMIN_CONTOUR)
        except AccessTokenError as exc:
            raise APIError(
                status_code=401,
                code="admin_access_token_invalid",
                message="Access token is invalid.",
            ) from exc

        now = datetime.now(UTC)
        session = await self.repository.get_session(claims.session_id)
        if session is None or session.subject_id != claims.subject_id:
            raise APIError(
                status_code=401, code="admin_session_invalid", message="Session is invalid."
            )
        if session.revoked_at is not None or _admin_session_is_expired(session, now):
            raise APIError(
                status_code=401, code="admin_session_expired", message="Session is expired."
            )
        admin = await self._require_active_admin(claims.subject_id)
        return AdminPrincipal(admin=admin, session=session, claims=claims)

    async def refresh(
        self,
        *,
        refresh_token: str | None,
        user_agent: str | None,
        ip_address: str | None,
    ) -> IssuedAdminSession:
        if not refresh_token:
            raise APIError(
                status_code=401, code="admin_refresh_missing", message="Refresh token is missing."
            )
        refresh_hash = self.token_service.hash(refresh_token)
        session = await self.repository.get_session_by_refresh_hash(refresh_hash)
        if session is None:
            raise APIError(
                status_code=401, code="admin_refresh_invalid", message="Refresh token is invalid."
            )
        now = datetime.now(UTC)
        if _admin_session_is_expired(session, now):
            raise APIError(
                status_code=401,
                code="admin_session_expired",
                message="Session is expired.",
            )
        committed = False
        try:
            admin = await self._require_active_admin(
                session.subject_id,
                for_update=True,
            )
            replacement_refresh = self.token_service.generate()
            rotation = self.refresh_rotator.rotate(
                session=RefreshSessionState(
                    id=session.id,
                    refresh_token_hash=session.refresh_token_hash,
                    token_version=session.token_version,
                    revoked_at=session.revoked_at,
                    reuse_detected_at=session.reuse_detected_at,
                ),
                presented_refresh_token=refresh_token,
                replacement_refresh_token=replacement_refresh.raw,
                now=now,
            )
            if not rotation.accepted or rotation.new_refresh_token_hash is None:
                await self._record_refresh_reuse(
                    admin=admin,
                    session=session,
                    now=now,
                    ip_address=ip_address,
                    user_agent=user_agent,
                )
                await self.unit_of_work.commit()
                committed = True
                raise APIError(
                    status_code=401,
                    code="admin_refresh_reuse_detected",
                    message="Session revoked.",
                )

            csrf = self.token_service.generate()
            rotated_session = await self.repository.rotate_session_if_current(
                contour=ADMIN_CONTOUR,
                session_id=session.id,
                expected_refresh_token_hash=session.refresh_token_hash,
                expected_token_version=session.token_version,
                new_refresh_token_hash=rotation.new_refresh_token_hash,
                new_csrf_token_hash=csrf.token_hash,
                now=now,
                expires_at=session.expires_at,
                idle_expires_at=next_idle_expiry(
                    now=now,
                    absolute_expires_at=session.expires_at,
                    idle_timeout_seconds=self.settings.session_idle_timeout_seconds,
                ),
            )
            if rotated_session is None:
                await self._record_refresh_reuse(
                    admin=admin,
                    session=session,
                    now=now,
                    ip_address=ip_address,
                    user_agent=user_agent,
                )
                await self.unit_of_work.commit()
                committed = True
                raise APIError(
                    status_code=401,
                    code="admin_refresh_reuse_detected",
                    message="Session revoked.",
                )
            await self._audit(
                event_type="admin.auth.session_refreshed",
                actor_id=admin.id,
                target_admin_id=admin.id,
                result="succeeded",
                session_id=rotated_session.id,
                ip_address=ip_address,
                user_agent=user_agent,
                metadata={"session_version": rotated_session.token_version},
            )
            issued = self._issued(
                admin=admin,
                session=rotated_session,
                refresh_token=replacement_refresh.raw,
                csrf_token=csrf.raw,
            )
            await self.unit_of_work.commit()
            committed = True
            return issued
        except Exception:
            if not committed:
                await self.unit_of_work.rollback()
            raise

    async def list_sessions(self, principal: AdminPrincipal) -> list[AdminSession]:
        now = datetime.now(UTC)
        sessions = await self.repository.list_sessions(subject_id=principal.admin.id, now=now)
        return [
            session
            for session in sessions
            if session.revoked_at is None
            and not _admin_session_is_expired(session, now)
        ]

    async def revoke_session(self, principal: AdminPrincipal, session_id: UUID) -> int:
        try:
            target_session = await self.repository.get_session(session_id)
            if target_session is None or target_session.subject_id != principal.admin.id:
                raise APIError(
                    status_code=404,
                    code="admin_session_not_found",
                    message="Session not found.",
                )
            if session_id == principal.session.id:
                raise APIError(
                    status_code=400,
                    code="admin_current_session_revoke_forbidden",
                    message="Use logout.",
                )
            count = await self.repository.revoke_session(
                session_id=session_id,
                subject_id=principal.admin.id,
                now=datetime.now(UTC),
                reason=SessionRevocationReason.MANUAL_REVOKE,
            )
            await self._audit(
                event_type="admin.auth.session_revoked",
                actor_id=principal.admin.id,
                target_admin_id=principal.admin.id,
                result="succeeded",
                session_id=principal.session.id,
                metadata={
                    "target_session_id": str(session_id),
                    "revoked_sessions": count,
                },
            )
            await self.unit_of_work.commit()
            return count
        except Exception:
            await self.unit_of_work.rollback()
            raise

    async def logout(self, principal: AdminPrincipal) -> None:
        try:
            revoked = await self.repository.revoke_session(
                session_id=principal.session.id,
                subject_id=principal.admin.id,
                now=datetime.now(UTC),
                reason=SessionRevocationReason.LOGOUT,
            )
            await self._audit(
                event_type="admin.auth.session_revoked",
                actor_id=principal.admin.id,
                target_admin_id=principal.admin.id,
                result="succeeded",
                session_id=principal.session.id,
                metadata={
                    "target_session_id": str(principal.session.id),
                    "revoked_sessions": revoked,
                },
            )
            await self.unit_of_work.commit()
        except Exception:
            await self.unit_of_work.rollback()
            raise

    async def logout_all(self, principal: AdminPrincipal) -> int:
        try:
            count = await self.repository.revoke_subject_sessions(
                subject_id=principal.admin.id,
                now=datetime.now(UTC),
                reason=SessionRevocationReason.LOGOUT_ALL,
                except_session_id=None,
            )
            await self._audit(
                event_type="admin.auth.logout_all",
                actor_id=principal.admin.id,
                target_admin_id=principal.admin.id,
                result="succeeded",
                session_id=principal.session.id,
                metadata={"revoked_sessions": count},
            )
            await self.unit_of_work.commit()
            return count
        except Exception:
            await self.unit_of_work.rollback()
            raise

    async def confirm_password_setup(
        self,
        *,
        token: str,
        new_password: str,
        origin: str | None,
        referer: str | None,
    ) -> None:
        self._enforce_admin_public_origin(origin=origin, referer=referer)
        password = _validate_admin_password(new_password)
        try:
            token_record = await self._claim_admin_password_token(
                token,
                purpose="setup",
            )
            await self._require_active_admin(
                token_record.subject_id,
                for_update=True,
            )
            now = datetime.now(UTC)
            await self.repository.update_admin_password(
                admin_id=token_record.subject_id,
                password_hash=self.password_hasher.hash(password),
                now=now,
            )
            invalidated = await self.repository.invalidate_totp_login_challenges(
                admin_id=token_record.subject_id,
                now=now,
            )
            await self._audit(
                event_type="admin.auth.password_setup_completed",
                actor_id=None,
                target_admin_id=token_record.subject_id,
                result="succeeded",
                metadata={"invalidated_challenges": invalidated},
            )
            await self.unit_of_work.commit()
        except Exception:
            await self.unit_of_work.rollback()
            raise

    async def request_password_reset(
        self,
        *,
        email: str,
        origin: str | None,
        referer: str | None,
    ) -> None:
        self._enforce_admin_public_origin(origin=origin, referer=referer)
        token = self.token_service.generate()
        now = datetime.now(UTC)
        try:
            target_admin_id = await self.repository.create_admin_password_reset_token(
                email_normalized=normalize_email(email),
                token_hash=token.token_hash,
                raw_token=token.raw,
                expires_at=now
                + timedelta(seconds=self.settings.password_setup_token_ttl_seconds),
                now=now,
            )
            if target_admin_id is not None:
                await self._audit(
                    event_type="admin.auth.password_reset_enqueued",
                    actor_id=None,
                    target_admin_id=target_admin_id,
                    result="accepted",
                )
            await self.unit_of_work.commit()
        except Exception:
            await self.unit_of_work.rollback()
            raise

    async def confirm_password_reset(
        self,
        *,
        token: str,
        new_password: str,
        origin: str | None,
        referer: str | None,
    ) -> int:
        self._enforce_admin_public_origin(origin=origin, referer=referer)
        password = _validate_admin_password(new_password)
        try:
            token_record = await self._claim_admin_password_token(
                token,
                purpose="reset",
            )
            await self._require_active_admin(
                token_record.subject_id,
                for_update=True,
            )
            now = datetime.now(UTC)
            await self.repository.update_admin_password(
                admin_id=token_record.subject_id,
                password_hash=self.password_hasher.hash(password),
                now=now,
            )
            invalidated = await self.repository.invalidate_totp_login_challenges(
                admin_id=token_record.subject_id,
                now=now,
            )
            revoked = await self.repository.revoke_subject_sessions(
                subject_id=token_record.subject_id,
                now=now,
                reason=SessionRevocationReason.PASSWORD_REPLACED,
                except_session_id=None,
            )
            await self._audit(
                event_type="admin.auth.password_reset_completed",
                actor_id=None,
                target_admin_id=token_record.subject_id,
                result="succeeded",
                metadata={
                    "invalidated_challenges": invalidated,
                    "revoked_sessions": revoked,
                },
            )
            await self.unit_of_work.commit()
            return revoked
        except Exception:
            await self.unit_of_work.rollback()
            raise

    async def list_admins(self) -> list[AdminUser]:
        return await self.repository.list_admins()

    async def get_admin(self, admin_id: UUID) -> AdminUser:
        admin = await self.repository.get_admin(admin_id)
        if admin is None:
            raise APIError(status_code=404, code="admin_not_found", message="Admin not found.")
        return admin

    async def create_admin(
        self,
        *,
        principal: AdminPrincipal,
        email: str,
        password: str,
        role: str | None,
    ) -> AdminUser:
        validated_password = _validate_admin_password(password)
        try:
            now = datetime.now(UTC)
            email_normalized = normalize_email(email)
            if await self.repository.get_admin_by_email(email_normalized):
                raise APIError(
                    status_code=409,
                    code="admin_email_exists",
                    message="Admin e-mail already exists.",
                )
            admin = await self.repository.create_admin(
                email=email.strip(),
                email_normalized=email_normalized,
                role=role or "platform_admin",
                password_hash=self.password_hasher.hash(validated_password),
                now=now,
            )
            await self._audit(
                event_type="admin.platform_admin.created",
                actor_id=principal.admin.id,
                target_admin_id=admin.id,
                result="succeeded",
                session_id=principal.session.id,
                metadata={"new_status": admin.status, "role": admin.role},
            )
            await self.unit_of_work.commit()
            return admin
        except Exception:
            await self.unit_of_work.rollback()
            raise

    async def block_admin(self, *, principal: AdminPrincipal, admin_id: UUID) -> AdminUser:
        self._reject_self_management(principal=principal, admin_id=admin_id)
        return await self._set_admin_status(
            principal=principal,
            admin_id=admin_id,
            status="blocked",
        )

    async def archive_admin(self, *, principal: AdminPrincipal, admin_id: UUID) -> AdminUser:
        self._reject_self_management(principal=principal, admin_id=admin_id)
        return await self._set_admin_status(
            principal=principal,
            admin_id=admin_id,
            status="archived",
        )

    async def revoke_admin_sessions(self, *, principal: AdminPrincipal, admin_id: UUID) -> int:
        self._reject_self_management(principal=principal, admin_id=admin_id)
        try:
            target = await self.repository.get_admin(admin_id, for_update=True)
            if target is None:
                raise APIError(
                    status_code=404,
                    code="admin_not_found",
                    message="Admin not found.",
                )
            count = await self.repository.revoke_subject_sessions(
                subject_id=admin_id,
                now=datetime.now(UTC),
                reason=SessionRevocationReason.MANUAL_REVOKE,
                except_session_id=None,
            )
            await self._audit(
                event_type="admin.platform_admin.sessions_revoked",
                actor_id=principal.admin.id,
                target_admin_id=target.id,
                result="succeeded",
                session_id=principal.session.id,
                metadata={"revoked_sessions": count},
            )
            await self.unit_of_work.commit()
            return count
        except Exception:
            await self.unit_of_work.rollback()
            raise

    async def totp_status(self, principal: AdminPrincipal) -> str:
        return "enabled" if principal.admin.totp_enabled else "disabled"

    async def begin_totp_enrollment(self, principal: AdminPrincipal) -> tuple[str, TOTPEnrollment]:
        try:
            await self._require_active_admin(
                principal.admin.id,
                for_update=True,
            )
            secret = self.totp_service.generate_secret()
            expires_at = datetime.now(UTC) + timedelta(
                seconds=self.settings.totp_pending_enrollment_ttl_seconds
            )
            enrollment = await self.repository.create_totp_enrollment(
                admin_id=principal.admin.id,
                secret=secret,
                expires_at=expires_at,
            )
            await self._audit(
                event_type="admin.auth.totp_enrollment_started",
                actor_id=principal.admin.id,
                target_admin_id=principal.admin.id,
                result="started",
                session_id=principal.session.id,
                metadata={"enrollment_id": str(enrollment.id)},
            )
            await self.unit_of_work.commit()
            return secret, enrollment
        except Exception:
            await self.unit_of_work.rollback()
            raise

    async def confirm_totp_enrollment(
        self,
        *,
        principal: AdminPrincipal,
        enrollment_id: UUID,
        code: str,
    ) -> str:
        try:
            await self._require_active_admin(
                principal.admin.id,
                for_update=True,
            )
            candidate = validate_totp_code(
                code=code,
                digits=self.totp_service.digits,
            )
            enrollment = await self.repository.get_totp_enrollment(
                enrollment_id,
                for_update=True,
            )
            now = datetime.now(UTC)
            if (
                enrollment is None
                or enrollment.admin_id != principal.admin.id
                or enrollment.confirmed_at is not None
                or enrollment.expires_at <= now
            ):
                raise APIError(
                    status_code=400,
                    code="totp_enrollment_invalid",
                    message="TOTP enrollment is invalid.",
                )
            if not self.totp_service.verify_code(
                secret=enrollment.secret,
                code=candidate,
                at_time=now,
            ):
                raise APIError(
                    status_code=400,
                    code="totp_code_invalid",
                    message="Invalid TOTP code.",
                )
            await self.repository.set_admin_totp(
                admin_id=principal.admin.id,
                secret=enrollment.secret,
                enabled=True,
                now=now,
            )
            await self.repository.confirm_totp_enrollment(
                enrollment_id=enrollment.id,
                now=now,
            )
            await self._audit(
                event_type="admin.auth.totp_enabled",
                actor_id=principal.admin.id,
                target_admin_id=principal.admin.id,
                result="succeeded",
                session_id=principal.session.id,
                metadata={"enrollment_id": str(enrollment.id)},
            )
            await self.unit_of_work.commit()
            return "enabled"
        except Exception:
            await self.unit_of_work.rollback()
            raise

    async def disable_totp(self, *, principal: AdminPrincipal, code: str) -> str:
        try:
            admin = await self.repository.get_admin(
                principal.admin.id,
                for_update=True,
            )
            if admin is None or admin.status != "active":
                raise APIError(
                    status_code=403,
                    code="admin_account_inactive",
                    message="Admin account is inactive.",
                )
            if not admin.totp_enabled or not admin.totp_secret:
                await self._audit(
                    event_type="admin.auth.totp_disabled",
                    actor_id=principal.admin.id,
                    target_admin_id=principal.admin.id,
                    result="no_effect",
                    session_id=principal.session.id,
                    metadata={"invalidated_challenges": 0},
                )
                await self.unit_of_work.commit()
                return "disabled"
            candidate = validate_totp_code(
                code=code,
                digits=self.totp_service.digits,
            )
            if not self.totp_service.verify_code(
                secret=admin.totp_secret,
                code=candidate,
            ):
                raise APIError(
                    status_code=400,
                    code="totp_code_invalid",
                    message="Invalid TOTP code.",
                )
            now = datetime.now(UTC)
            await self.repository.set_admin_totp(
                admin_id=principal.admin.id,
                secret=None,
                enabled=False,
                now=now,
            )
            invalidated = await self.repository.invalidate_totp_login_challenges(
                admin_id=principal.admin.id,
                now=now,
            )
            await self._audit(
                event_type="admin.auth.totp_disabled",
                actor_id=principal.admin.id,
                target_admin_id=principal.admin.id,
                result="succeeded",
                session_id=principal.session.id,
                metadata={"invalidated_challenges": invalidated},
            )
            await self.unit_of_work.commit()
            return "disabled"
        except Exception:
            await self.unit_of_work.rollback()
            raise

    async def _issue_session_for_authenticated_account(
        self,
        *,
        consumed: ConsumedHandoff,
        user_agent: str | None,
        ip_address: str | None,
        event_type: str,
        metadata: dict[str, object] | None = None,
    ) -> IssuedAdminSession:
        admin = await self._require_active_admin(
            consumed.subject_id,
            for_update=True,
        )
        now = datetime.now(UTC)
        refresh = self.token_service.generate()
        csrf = self.token_service.generate()
        session = await self.repository.create_session(
            contour=ADMIN_CONTOUR,
            subject_id=admin.id,
            refresh_token_hash=refresh.token_hash,
            csrf_token_hash=csrf.token_hash,
            user_agent=user_agent,
            ip_address=ip_address,
            expires_at=now + timedelta(seconds=self.settings.refresh_token_ttl_seconds),
            idle_expires_at=next_idle_expiry(
                now=now,
                absolute_expires_at=now
                + timedelta(seconds=self.settings.refresh_token_ttl_seconds),
                idle_timeout_seconds=self.settings.session_idle_timeout_seconds,
            ),
            now=now,
        )
        await self.repository.update_admin_last_login(admin_id=admin.id, now=now)
        admin = replace(admin, last_login_at=now, updated_at=now)
        await self._audit(
            event_type=event_type,
            actor_id=None,
            target_admin_id=admin.id,
            result="succeeded",
            session_id=session.id,
            ip_address=ip_address,
            user_agent=user_agent,
            metadata=metadata,
        )
        issued = self._issued(
            admin=admin, session=session, refresh_token=refresh.raw, csrf_token=csrf.raw
        )
        await self.unit_of_work.commit()
        return issued

    def _issued(
        self,
        *,
        admin: AdminUser,
        session: AdminSession,
        refresh_token: str,
        csrf_token: str,
    ) -> IssuedAdminSession:
        return IssuedAdminSession(
            admin=admin,
            session=session,
            access_token=self.access_tokens.issue(
                contour=ADMIN_CONTOUR,
                subject_id=admin.id,
                session_id=session.id,
            ),
            refresh_token=refresh_token,
            csrf_token=csrf_token,
        )

    async def _require_active_admin(
        self,
        admin_id: UUID,
        *,
        for_update: bool = False,
    ) -> AdminUser:
        admin = await self.repository.get_admin(admin_id, for_update=for_update)
        if admin is None or admin.status != "active":
            raise APIError(
                status_code=403, code="admin_account_inactive", message="Admin account is inactive."
            )
        return admin

    async def _set_admin_status(
        self,
        *,
        principal: AdminPrincipal,
        admin_id: UUID,
        status: str,
    ) -> AdminUser:
        try:
            current = await self.repository.get_admin(admin_id, for_update=True)
            if current is None:
                raise APIError(
                    status_code=404,
                    code="admin_not_found",
                    message="Admin not found.",
                )
            now = datetime.now(UTC)
            admin = await self.repository.set_admin_status(
                admin_id=admin_id,
                status=status,
                now=now,
            )
            revoked = await self.repository.revoke_subject_sessions(
                subject_id=admin_id,
                now=now,
                reason=(
                    SessionRevocationReason.IDENTITY_BLOCKED
                    if status == "blocked"
                    else SessionRevocationReason.IDENTITY_ARCHIVED
                ),
                except_session_id=None,
            )
            invalidated = await self.repository.invalidate_totp_login_challenges(
                admin_id=admin_id,
                now=now,
            )
            await self._audit(
                event_type=(
                    "admin.platform_admin.blocked"
                    if status == "blocked"
                    else "admin.platform_admin.archived"
                ),
                actor_id=principal.admin.id,
                target_admin_id=admin.id,
                result="succeeded",
                session_id=principal.session.id,
                metadata={
                    "previous_status": current.status,
                    "new_status": admin.status,
                    "revoked_sessions": revoked,
                    "invalidated_challenges": invalidated,
                },
            )
            await self.unit_of_work.commit()
            return admin
        except Exception:
            await self.unit_of_work.rollback()
            raise

    async def _record_refresh_reuse(
        self,
        *,
        admin: AdminUser,
        session: AdminSession,
        now: datetime,
        ip_address: str | None,
        user_agent: str | None,
    ) -> None:
        await self.repository.mark_session_reuse(
            contour=ADMIN_CONTOUR,
            session_id=session.id,
            now=now,
            reason=SessionRevocationReason.REFRESH_REUSE,
        )
        await self._audit(
            event_type="admin.auth.refresh_reuse_detected",
            actor_id=admin.id,
            target_admin_id=admin.id,
            result="revoked",
            session_id=session.id,
            ip_address=ip_address,
            user_agent=user_agent,
        )

    async def _audit(
        self,
        *,
        event_type: str,
        actor_id: UUID | None,
        target_admin_id: UUID | None,
        result: str,
        session_id: UUID | None = None,
        ip_address: str | None = None,
        user_agent: str | None = None,
        metadata: dict[str, object] | None = None,
    ) -> None:
        safe_metadata: dict[str, object] = {
            "actor_id": str(actor_id) if actor_id is not None else None,
            "target_admin_id": (
                str(target_admin_id) if target_admin_id is not None else None
            ),
            "result": result,
            **(metadata or {}),
        }
        await self.audit_writer.write(
            SecurityAuditEvent(
                event_type=event_type,
                contour=ADMIN_CONTOUR,
                subject_id=actor_id or target_admin_id,
                session_id=session_id,
                ip_address=_bounded(ip_address, 64),
                user_agent=_bounded(user_agent, 512),
                metadata=safe_metadata,
            )
        )

    def _reject_self_management(self, *, principal: AdminPrincipal, admin_id: UUID) -> None:
        if principal.admin.id == admin_id:
            raise APIError(
                status_code=400,
                code="admin_self_action_forbidden",
                message="Self-management is forbidden.",
            )

    async def _claim_admin_password_token(
        self,
        token: str,
        *,
        purpose: Literal["setup", "reset"],
    ) -> AuthHubTokenRecord:
        token_hash = self.token_service.hash(token)
        now = datetime.now(UTC)
        token_record = await self.repository.claim_admin_password_token(
            token_hash=token_hash,
            purpose=purpose,
            now=now,
        )
        if token_record is not None:
            return token_record

        existing = await self.repository.get_admin_password_token(token_hash)
        if (
            existing is None
            or existing.contour != ADMIN_CONTOUR
            or existing.purpose != purpose
        ):
            raise APIError(
                status_code=401,
                code="admin_password_token_invalid",
                message="Password token is invalid.",
            )
        if existing.expires_at <= now:
            raise APIError(
                status_code=401,
                code="admin_password_token_expired",
                message="Password token has expired.",
            )
        if existing.consumed_at is not None:
            raise APIError(
                status_code=409,
                code="admin_password_token_already_consumed",
                message="Password token was already consumed.",
            )
        raise APIError(
            status_code=409,
            code="admin_password_token_already_consumed",
            message="Password token was already consumed.",
        )

    def _enforce_admin_public_origin(self, *, origin: str | None, referer: str | None) -> None:
        if not is_allowed_same_origin(
            origin=origin,
            referer=referer,
            allowed_origins=(self.settings.admin_panel_frontend_origin,),
        ):
            raise APIError(
                status_code=403,
                code="admin_public_origin_forbidden",
                message="Admin public auth origin is not allowed.",
            )

    @staticmethod
    def _challenge_error(code: str, *, status_code: int = 401) -> APIError:
        messages = {
            "admin_login_challenge_invalid": "Login challenge is invalid.",
            "admin_login_challenge_expired": "Login challenge has expired.",
            "admin_login_challenge_attempts_exceeded": (
                "Login challenge attempts were exceeded."
            ),
            "admin_login_challenge_consumed": "Login challenge was already consumed.",
        }
        return APIError(status_code=status_code, code=code, message=messages[code])


def _bounded(value: str | None, max_length: int) -> str | None:
    return value[:max_length] if value else None


def _admin_session_is_expired(session: AdminSession, now: datetime) -> bool:
    return session_is_expired(
        absolute_expires_at=session.expires_at,
        idle_expires_at=session.idle_expires_at or session.expires_at,
        now=now,
    )


def _validate_admin_password(password: str) -> str:
    try:
        return validate_password(password)
    except PasswordPolicyViolation as exc:
        raise APIError(
            status_code=400,
            code="password_policy_failed",
            message="Password policy validation failed.",
        ) from exc
