from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from app.infrastructure.audit.security_events import SecurityAuditEvent
from app.infrastructure.config.settings import Settings
from app.infrastructure.security.contours import PortalContour
from app.infrastructure.security.csrf import is_allowed_same_origin
from app.infrastructure.security.jwt_tokens import AccessTokenError, AccessTokenService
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
from app.modules.auth_hub.application.service import AuthHubTokenRecord, normalize_email
from app.modules.client_iam.application.auth_dto import (
    ClientAuthIdentity,
    ClientAuthSession,
    ClientPrincipal,
    ClientTOTPRequired,
    IssuedClientSession,
)
from app.modules.client_iam.application.auth_ports import (
    ClientAuthPasswordHasher,
    ClientAuthRepository,
    ClientAuthUnitOfWork,
)
from app.modules.client_iam.application.errors import ClientAuthError
from app.modules.client_iam.application.ports import ClientIAMAuditWriter
from app.modules.client_iam.application.totp_ports import ClientTOTPRepository
from app.modules.client_iam.infrastructure.security.refresh_tokens import (
    RefreshTokenLocatorError,
    RefreshTokenService,
)

CLIENT_CONTOUR = PortalContour.CLIENT_PANEL
_DUMMY_PASSWORD_HASH = (
    "scrypt$16384$8$1$cj4NbzzykZN8DuduY1JxCw==$"
    "VIC-f_LEMZ7FHtYUSMGFFIcVdygPtmYDy1AD4eDHQeZfI-3O619P2oUNodnLnghnMRUZuIoNL7QPL9uB8ydpVg=="
)


class ClientAuthService:
    def __init__(
        self,
        *,
        settings: Settings,
        repository: ClientAuthRepository,
        unit_of_work: ClientAuthUnitOfWork,
        audit_writer: ClientIAMAuditWriter,
        token_service: OpaqueTokenService | None = None,
        access_tokens: AccessTokenService | None = None,
        refresh_rotator: RefreshTokenRotator | None = None,
        refresh_tokens: RefreshTokenService | None = None,
        password_hasher: ClientAuthPasswordHasher | None = None,
        totp_repository: ClientTOTPRepository | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.settings = settings
        self.repository = repository
        self.unit_of_work = unit_of_work
        self.audit_writer = audit_writer
        self.token_service = token_service or OpaqueTokenService()
        self.access_tokens = access_tokens or AccessTokenService(settings)
        self.refresh_rotator = refresh_rotator or RefreshTokenRotator(self.token_service)
        self.refresh_tokens = refresh_tokens or RefreshTokenService(
            settings,
            opaque_tokens=self.token_service,
        )
        self.password_hasher = password_hasher or ScryptPasswordHasher()
        self.totp_repository = totp_repository
        self.clock = clock or (lambda: datetime.now(UTC))

    async def login(
        self,
        *,
        email: str,
        password: str,
        origin: str | None,
        referer: str | None,
        user_agent: str | None,
        ip_address: str | None,
    ) -> IssuedClientSession | ClientTOTPRequired:
        self._enforce_public_origin(origin=origin, referer=referer)
        committed = False
        try:
            now = self.clock()
            identity = await self.repository.get_identity_by_email_for_update(
                normalize_email(email)
            )
            if identity is None:
                self.password_hasher.verify(password, _DUMMY_PASSWORD_HASH)
                await self._audit(event_type="client.auth.login_failed")
                await self.unit_of_work.commit()
                committed = True
                raise _error("invalid_credentials")

            password_matches = bool(
                identity.password_hash
                and self.password_hasher.verify(password, identity.password_hash)
            )
            if identity.locked_until is not None and identity.locked_until > now:
                await self._audit(
                    event_type="client.auth.login_locked",
                    identity=identity,
                    metadata={"failed_attempts": identity.failed_login_attempts},
                )
                await self.unit_of_work.commit()
                committed = True
                raise _error(
                    "client_login_temporarily_locked"
                    if password_matches
                    else "invalid_credentials"
                )

            if not password_matches:
                failure = await self._record_login_failure(
                    identity=identity,
                    now=now,
                )
                committed = True
                raise failure

            if identity.account_status != "active":
                await self._audit(
                    event_type="client.auth.login_failed",
                    identity=identity,
                )
                await self.unit_of_work.commit()
                committed = True
                raise _error("client_account_inactive")
            if identity.user_status != "active":
                await self._audit(
                    event_type="client.auth.login_failed",
                    identity=identity,
                )
                await self.unit_of_work.commit()
                committed = True
                raise _error("client_user_inactive")
            if identity.auth_status != "active":
                await self._audit(event_type="client.auth.login_failed")
                await self.unit_of_work.commit()
                committed = True
                raise _error("invalid_credentials")

            if identity.totp_enabled:
                if self.totp_repository is None:
                    raise RuntimeError("Client TOTP identity invariant is broken.")
                challenge_token = self.token_service.generate()
                expires_at = now + timedelta(
                    seconds=self.settings.client_totp_login_challenge_ttl_seconds
                )
                await self.totp_repository.replace_totp_login_challenge(
                    user_id=identity.user_id,
                    token_hash=challenge_token.token_hash,
                    expires_at=expires_at,
                    max_attempts=(
                        self.settings.client_totp_login_challenge_max_attempts
                    ),
                    now=now,
                )
                await self.unit_of_work.commit()
                committed = True
                return ClientTOTPRequired(
                    auth_state="totp_required",
                    challenge_token=challenge_token.raw,
                    expires_at=expires_at,
                )

            identity = await self.repository.set_login_protection(
                user_id=identity.user_id,
                failed_login_attempts=0,
                locked_until=None,
                last_login_at=now,
                now=now,
            )
            session_id = uuid4()
            refresh = self.refresh_tokens.issue(
                contour=CLIENT_CONTOUR,
                session_id=session_id,
            )
            csrf = self.token_service.generate()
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
            await self._audit(
                event_type="client.auth.login_succeeded",
                identity=identity,
                session_id=session.id,
            )
            await self.unit_of_work.commit()
            committed = True
            return self._issued(
                identity=identity,
                session=session,
                refresh_token=refresh.raw,
                csrf_token=csrf.raw,
            )
        except Exception:
            if not committed:
                await self.unit_of_work.rollback()
            raise

    async def _record_login_failure(
        self,
        *,
        identity: ClientAuthIdentity,
        now: datetime,
    ) -> ClientAuthError:
        if not _identity_is_active(identity):
            await self._audit(event_type="client.auth.login_failed")
            await self.unit_of_work.commit()
            return _error("invalid_credentials")

        attempts = (
            1
            if identity.locked_until is not None and identity.locked_until <= now
            else identity.failed_login_attempts + 1
        )
        locked = attempts >= self.settings.client_login_max_failed_attempts
        locked_until = (
            now + timedelta(seconds=self.settings.client_login_lock_seconds)
            if locked
            else None
        )
        await self.repository.set_login_protection(
            user_id=identity.user_id,
            failed_login_attempts=attempts,
            locked_until=locked_until,
            last_login_at=None,
            now=now,
        )
        await self._audit(
            event_type=(
                "client.auth.login_locked" if locked else "client.auth.login_failed"
            ),
            identity=identity,
            metadata={"failed_attempts": attempts},
        )
        await self.unit_of_work.commit()
        return _error("invalid_credentials")

    async def current_principal(self, access_token: str | None) -> ClientPrincipal:
        if not access_token:
            raise _error("client_session_missing")
        try:
            claims = self.access_tokens.decode(
                access_token,
                expected_contour=CLIENT_CONTOUR,
            )
        except AccessTokenError as exc:
            raise _error("client_access_token_invalid") from exc
        session = await self.repository.get_session(claims.session_id)
        if session is None or session.subject_id != claims.subject_id:
            raise _error("client_session_invalid")
        identity = await self._resolve_session_identity(
            subject_id=claims.subject_id,
            invalid_code="client_session_invalid",
        )
        if session.revoked_at is not None or _client_session_is_expired(
            session,
            self.clock(),
        ):
            raise _error("client_session_expired")
        return ClientPrincipal(identity=identity, session=session)

    async def refresh(
        self,
        *,
        refresh_token: str | None,
        user_agent: str | None,
        ip_address: str | None,
    ) -> IssuedClientSession:
        del user_agent, ip_address
        if not refresh_token:
            raise _error("client_refresh_missing")
        try:
            session_id = self.refresh_tokens.locate(
                refresh_token,
                expected_contour=CLIENT_CONTOUR,
            )
        except RefreshTokenLocatorError as exc:
            raise _error("client_refresh_invalid") from exc
        session = await self.repository.get_session(session_id)
        if session is None:
            raise _error("client_refresh_invalid")
        identity = await self._resolve_session_identity(
            subject_id=session.subject_id,
            invalid_code="client_refresh_invalid",
        )
        now = self.clock()
        if _client_session_is_expired(session, now):
            raise _error("client_session_expired")

        committed = False
        try:
            replacement_refresh = self.refresh_tokens.issue(
                contour=CLIENT_CONTOUR,
                session_id=session.id,
            )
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
                await self._revoke_for_refresh_reuse(
                    session=session,
                    identity=identity,
                    now=now,
                )
                await self.unit_of_work.commit()
                committed = True
                raise _error("client_refresh_reuse_detected")

            csrf = self.token_service.generate()
            rotated = await self.repository.rotate_session_if_current(
                contour=CLIENT_CONTOUR,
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
            if rotated is None:
                await self._revoke_for_refresh_reuse(
                    session=session,
                    identity=identity,
                    now=now,
                )
                await self.unit_of_work.commit()
                committed = True
                raise _error("client_refresh_reuse_detected")
            await self._audit(
                event_type="client.auth.session_refreshed",
                identity=identity,
                session_id=rotated.id,
            )
            await self.unit_of_work.commit()
            committed = True
            return self._issued(
                identity=identity,
                session=rotated,
                refresh_token=replacement_refresh.raw,
                csrf_token=csrf.raw,
            )
        except Exception:
            if not committed:
                await self.unit_of_work.rollback()
            raise

    async def list_sessions(self, principal: ClientPrincipal) -> list[ClientAuthSession]:
        return await self.repository.list_sessions(
            subject_id=principal.identity.user_id,
            now=self.clock(),
        )

    async def revoke_session(
        self,
        principal: ClientPrincipal,
        session_id: UUID,
    ) -> int:
        committed = False
        try:
            target = await self.repository.get_session(session_id)
            if target is None or target.subject_id != principal.identity.user_id:
                raise _error("client_session_not_found")
            if target.id == principal.session.id:
                raise _error("client_current_session_revoke_forbidden")
            revoked = await self.repository.revoke_session(
                session_id=target.id,
                subject_id=principal.identity.user_id,
                now=self.clock(),
                reason=SessionRevocationReason.MANUAL_REVOKE,
            )
            await self._audit(
                event_type="client.auth.session_revoked",
                identity=principal.identity,
                session_id=target.id,
                metadata={"revoked_sessions": revoked},
            )
            await self.unit_of_work.commit()
            committed = True
            return revoked
        except Exception:
            if not committed:
                await self.unit_of_work.rollback()
            raise

    async def logout(self, principal: ClientPrincipal) -> None:
        committed = False
        try:
            revoked = await self.repository.revoke_session(
                session_id=principal.session.id,
                subject_id=principal.identity.user_id,
                now=self.clock(),
                reason=SessionRevocationReason.LOGOUT,
            )
            await self._audit(
                event_type="client.auth.session_revoked",
                identity=principal.identity,
                session_id=principal.session.id,
                metadata={"revoked_sessions": revoked},
            )
            await self.unit_of_work.commit()
            committed = True
        except Exception:
            if not committed:
                await self.unit_of_work.rollback()
            raise

    async def logout_all(self, principal: ClientPrincipal) -> int:
        committed = False
        try:
            revoked = await self.repository.revoke_subject_sessions(
                subject_id=principal.identity.user_id,
                now=self.clock(),
                reason=SessionRevocationReason.LOGOUT_ALL,
            )
            await self._audit(
                event_type="client.auth.logout_all",
                identity=principal.identity,
                metadata={"revoked_sessions": revoked},
            )
            await self.unit_of_work.commit()
            committed = True
            return revoked
        except Exception:
            if not committed:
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
        self._enforce_public_origin(origin=origin, referer=referer)
        _validate_password(new_password)
        await self._confirm_password(
            token=token,
            new_password=new_password,
            required_auth_status="pending_setup",
            purpose="setup",
            event_type="client.auth.password_setup_completed",
            revoke_sessions=False,
        )

    async def request_password_reset(
        self,
        *,
        email: str,
        origin: str | None,
        referer: str | None,
    ) -> None:
        self._enforce_public_origin(origin=origin, referer=referer)
        generated = self.token_service.generate()
        now = self.clock()
        try:
            await self.repository.create_password_reset_request(
                email_normalized=normalize_email(email),
                token_hash=generated.token_hash,
                raw_token=generated.raw,
                expires_at=now
                + timedelta(seconds=self.settings.password_setup_token_ttl_seconds),
                now=now,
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
        self._enforce_public_origin(origin=origin, referer=referer)
        _validate_password(new_password)
        return await self._confirm_password(
            token=token,
            new_password=new_password,
            required_auth_status="active",
            purpose="reset",
            event_type="client.auth.password_reset_completed",
            revoke_sessions=True,
        )

    async def _confirm_password(
        self,
        *,
        token: str,
        new_password: str,
        required_auth_status: str,
        purpose: str,
        event_type: str,
        revoke_sessions: bool,
    ) -> int:
        committed = False
        try:
            token_hash = self.token_service.hash(token)
            token_record = await self._get_password_token_for_confirmation(
                token_hash,
                purpose=purpose,
            )
            identity = await self.repository.get_identity_by_user_id(
                token_record.subject_id,
                for_update=True,
            )
            if identity is None:
                raise _error("client_password_token_invalid")
            if identity.account_status != "active":
                raise _error("client_account_inactive")
            if identity.user_status != "active":
                raise _error("client_user_inactive")
            if identity.auth_status != required_auth_status:
                raise _error("client_password_token_invalid")
            claimed = await self.repository.claim_password_token(
                token_hash=token_hash,
                purpose=purpose,
                now=self.clock(),
            )
            if claimed is None:
                raise _error("client_password_token_already_consumed")
            identity = await self.repository.replace_password(
                user_id=identity.user_id,
                password_hash=self.password_hasher.hash(new_password),
                now=self.clock(),
            )
            revoked = 0
            if revoke_sessions:
                revoked = await self.repository.revoke_subject_sessions(
                    subject_id=identity.user_id,
                    now=self.clock(),
                    reason=SessionRevocationReason.PASSWORD_REPLACED,
                )
            await self._audit(
                event_type=event_type,
                identity=identity,
                metadata={"revoked_sessions": revoked},
            )
            await self.unit_of_work.commit()
            committed = True
            return revoked
        except Exception:
            if not committed:
                await self.unit_of_work.rollback()
            raise

    async def _get_password_token_for_confirmation(
        self,
        token_hash: str,
        *,
        purpose: str,
    ) -> AuthHubTokenRecord:
        now = self.clock()
        existing = await self.repository.get_password_token(token_hash, for_update=True)
        if (
            existing is None
            or existing.contour != CLIENT_CONTOUR
            or existing.purpose != purpose
        ):
            raise _error("client_password_token_invalid")
        if existing.expires_at <= now:
            raise _error("client_password_token_expired")
        if existing.consumed_at is not None:
            raise _error("client_password_token_already_consumed")
        return existing

    async def _resolve_session_identity(
        self,
        *,
        subject_id: UUID,
        invalid_code: str,
    ) -> ClientAuthIdentity:
        try:
            identity = await self.repository.get_identity_by_user_id(subject_id)
        except RuntimeError as exc:
            raise _error(invalid_code) from exc
        if identity is None:
            raise _error(invalid_code)
        self._require_active_identity(identity)
        if identity.auth_status != "active":
            raise _error(invalid_code)
        return identity

    async def _revoke_for_refresh_reuse(
        self,
        *,
        session: ClientAuthSession,
        identity: ClientAuthIdentity,
        now: datetime,
    ) -> None:
        await self.repository.mark_session_reuse(
            contour=CLIENT_CONTOUR,
            session_id=session.id,
            now=now,
            reason=SessionRevocationReason.REFRESH_REUSE,
        )
        await self._audit(
            event_type="client.auth.session_revoked",
            identity=identity,
            session_id=session.id,
            metadata={"revoked_sessions": 1},
        )

    def _issued(
        self,
        *,
        identity: ClientAuthIdentity,
        session: ClientAuthSession,
        refresh_token: str,
        csrf_token: str,
    ) -> IssuedClientSession:
        return IssuedClientSession(
            identity=identity,
            session=session,
            access_token=self.access_tokens.issue(
                contour=CLIENT_CONTOUR,
                subject_id=identity.user_id,
                session_id=session.id,
                now=self.clock(),
            ),
            refresh_token=refresh_token,
            csrf_token=csrf_token,
        )

    def _require_active_identity(self, identity: ClientAuthIdentity) -> None:
        if identity.account_status != "active":
            raise _error("client_account_inactive")
        if identity.user_status != "active":
            raise _error("client_user_inactive")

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
        identity: ClientAuthIdentity | None = None,
        session_id: UUID | None = None,
        metadata: dict[str, object] | None = None,
    ) -> None:
        safe_metadata = dict(metadata or {})
        if identity is not None:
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
                subject_id=identity.user_id if identity else None,
                session_id=session_id,
                metadata=safe_metadata,
            )
        )


def _identity_is_active(identity: ClientAuthIdentity) -> bool:
    return (
        identity.account_status == "active"
        and identity.user_status == "active"
        and identity.auth_status == "active"
    )


def _client_session_is_expired(session: ClientAuthSession, now: datetime) -> bool:
    return session_is_expired(
        absolute_expires_at=session.expires_at,
        idle_expires_at=session.idle_expires_at or session.expires_at,
        now=now,
    )


def _validate_password(password: str) -> None:
    try:
        validate_password(password)
    except PasswordPolicyViolation as exc:
        raise _error("password_policy_failed") from exc


def _bounded(value: str | None, max_length: int) -> str | None:
    return value[:max_length] if value else None


def _error(code: str) -> ClientAuthError:
    return ClientAuthError(code)
