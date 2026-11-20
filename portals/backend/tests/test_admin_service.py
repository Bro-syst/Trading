from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from app.common.api_errors import APIError
from app.infrastructure.config.settings import Settings
from app.infrastructure.security.contours import PortalContour
from app.infrastructure.security.jwt_tokens import AccessTokenClaims
from app.infrastructure.security.opaque_tokens import OpaqueTokenService
from app.modules.admin.application.service import (
    AdminPrincipal,
    AdminService,
    AdminSession,
    AdminUser,
)
from app.modules.auth_hub.application.service import AuthHubTokenRecord

NOW = datetime(2026, 5, 23, tzinfo=UTC)


class FakeUnitOfWork:
    def __init__(self) -> None:
        self.committed = False
        self.commit_count = 0

    async def commit(self):
        self.committed = True
        self.commit_count += 1

    async def rollback(self):
        pass


class FakeAuditWriter:
    def __init__(self, *, fail: bool = False) -> None:
        self.events = []
        self.fail = fail

    async def write(self, event):
        if self.fail:
            raise RuntimeError("audit failure")
        self.events.append(event)
        return event


class PasswordTokenRepo:
    def __init__(self, *, admin_status: str) -> None:
        self.admin_id = uuid4()
        self.token_service = OpaqueTokenService()
        self.token_hash = self.token_service.hash("opaque-admin-password-token")
        self.admin_status = admin_status
        self.password_updated = False

    async def claim_admin_password_token(self, *, token_hash, purpose, now):
        if token_hash != self.token_hash:
            return None
        return AuthHubTokenRecord(
            id=uuid4(),
            token_hash=token_hash,
            contour=PortalContour.ADMIN_PANEL,
            subject_id=self.admin_id,
            email="admin@example.test",
            expires_at=now + timedelta(minutes=5),
            consumed_at=now,
            purpose=purpose,
        )

    async def get_admin_password_token(self, token_hash):
        return None

    async def get_admin(self, admin_id, **_kwargs):
        assert admin_id == self.admin_id
        return AdminUser(
            id=self.admin_id,
            email="admin@example.test",
            role="platform_admin",
            status=self.admin_status,
            created_at=NOW,
            updated_at=NOW,
            last_login_at=None,
        )

    async def update_admin_password(self, **kwargs):
        self.password_updated = True

    async def invalidate_totp_login_challenges(self, **kwargs):
        return 0


class SessionRepo:
    def __init__(
        self,
        *,
        expired_refresh: bool = False,
        idle_expired_refresh: bool = False,
        idle_expired_current: bool = False,
        cas_succeeds: bool = True,
        returned_refresh_hash: str | None = None,
    ) -> None:
        self.admin_id = uuid4()
        self.other_admin_id = uuid4()
        self.current_session_id = uuid4()
        self.target_session_id = uuid4()
        self.expired_session_id = uuid4()
        self.revoked_session_id = uuid4()
        self.token_service = OpaqueTokenService()
        self.refresh_token = "opaque-admin-refresh-token"
        self.refresh_hash = self.token_service.hash(self.refresh_token)
        self.expired_refresh = expired_refresh
        self.idle_expired_refresh = idle_expired_refresh
        self.idle_expired_current = idle_expired_current
        self.cas_succeeds = cas_succeeds
        self.returned_refresh_hash = returned_refresh_hash or self.refresh_hash
        self.rotated = False
        self.revoked = False
        self.rotation_kwargs = None

    async def get_session_by_refresh_hash(self, refresh_token_hash):
        if refresh_token_hash != self.refresh_hash:
            return None
        current_time = datetime.now(UTC)
        expires_at = (
            current_time - timedelta(seconds=1)
            if self.expired_refresh
            else current_time + timedelta(days=1)
        )
        return AdminSession(
            id=self.current_session_id,
            subject_id=self.admin_id,
            refresh_token_hash=self.returned_refresh_hash,
            csrf_token_hash="csrf_hash",
            token_version=1,
            created_at=NOW,
            last_seen_at=current_time - timedelta(minutes=5),
            expires_at=expires_at,
            idle_expires_at=(
                current_time - timedelta(seconds=1)
                if self.idle_expired_refresh
                else current_time + timedelta(hours=1)
            ),
            revoked_at=None,
        )

    async def get_session(self, session_id):
        if session_id == self.current_session_id:
            current_time = datetime.now(UTC)
            return AdminSession(
                id=self.current_session_id,
                subject_id=self.admin_id,
                refresh_token_hash=self.refresh_hash,
                csrf_token_hash="csrf_hash",
                token_version=1,
                created_at=NOW,
                last_seen_at=current_time - timedelta(minutes=5),
                expires_at=current_time + timedelta(days=1),
                idle_expires_at=(
                    current_time - timedelta(seconds=1)
                    if self.idle_expired_current
                    else current_time + timedelta(hours=1)
                ),
                revoked_at=None,
            )
        if session_id == self.target_session_id:
            return AdminSession(
                id=self.target_session_id,
                subject_id=self.other_admin_id,
                refresh_token_hash="other_hash",
                csrf_token_hash="other_csrf",
                token_version=1,
                created_at=NOW,
                expires_at=NOW + timedelta(days=1),
                revoked_at=None,
            )
        return None

    async def get_admin(self, admin_id, **_kwargs):
        return AdminUser(
            id=admin_id,
            email="admin@example.test",
            role="platform_admin",
            status="active",
            created_at=NOW,
            updated_at=NOW,
            last_login_at=None,
        )

    async def rotate_session_if_current(self, **kwargs):
        self.rotated = True
        self.rotation_kwargs = kwargs
        if not self.cas_succeeds:
            return None
        return AdminSession(
            id=kwargs["session_id"],
            subject_id=self.admin_id,
            refresh_token_hash=kwargs["new_refresh_token_hash"],
            csrf_token_hash=kwargs["new_csrf_token_hash"],
            token_version=kwargs["expected_token_version"] + 1,
            created_at=NOW,
            last_seen_at=kwargs["now"],
            expires_at=kwargs["expires_at"],
            idle_expires_at=kwargs["idle_expires_at"],
            revoked_at=None,
        )

    async def revoke_session(self, **kwargs):
        self.revoked = True
        return 1

    async def list_sessions(self, *, subject_id, now):
        assert subject_id == self.admin_id
        return [
            AdminSession(
                id=self.current_session_id,
                subject_id=self.admin_id,
                refresh_token_hash=self.refresh_hash,
                csrf_token_hash="csrf_hash",
                token_version=1,
                created_at=now,
                expires_at=now + timedelta(days=1),
                revoked_at=None,
            ),
            AdminSession(
                id=self.expired_session_id,
                subject_id=self.admin_id,
                refresh_token_hash="expired_hash",
                csrf_token_hash="expired_csrf",
                token_version=1,
                created_at=now - timedelta(days=3),
                expires_at=now - timedelta(days=1),
                revoked_at=None,
            ),
            AdminSession(
                id=self.revoked_session_id,
                subject_id=self.admin_id,
                refresh_token_hash="revoked_hash",
                csrf_token_hash="revoked_csrf",
                token_version=1,
                created_at=now,
                expires_at=now + timedelta(days=1),
                revoked_at=now,
            ),
        ]

    async def mark_session_reuse(self, **kwargs):
        self.revoked = True

    def principal(self) -> AdminPrincipal:
        admin = AdminUser(
            id=self.admin_id,
            email="admin@example.test",
            role="platform_admin",
            status="active",
            created_at=NOW,
            updated_at=NOW,
            last_login_at=None,
        )
        session = AdminSession(
            id=self.current_session_id,
            subject_id=self.admin_id,
            refresh_token_hash=self.refresh_hash,
            csrf_token_hash="csrf_hash",
            token_version=1,
            created_at=NOW,
            expires_at=NOW + timedelta(days=1),
            revoked_at=None,
        )
        return AdminPrincipal(
            admin=admin,
            session=session,
            claims=AccessTokenClaims(
                subject_id=admin.id,
                session_id=session.id,
                contour=PortalContour.ADMIN_PANEL,
                expires_at=NOW + timedelta(minutes=15),
                issued_at=NOW,
                jwt_id="jwt-id",
            ),
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("admin_status", ["blocked", "archived"])
async def test_password_setup_confirm_rejects_inactive_admin(admin_status: str) -> None:
    repo = PasswordTokenRepo(admin_status=admin_status)
    unit_of_work = FakeUnitOfWork()
    service = AdminService(
        settings=Settings(cookie_secure=False),
        repository=repo,
        unit_of_work=unit_of_work,
        auth_hub_service=object(),  # type: ignore[arg-type]
        audit_writer=FakeAuditWriter(),
    )

    with pytest.raises(APIError) as exc_info:
        await service.confirm_password_setup(
            token="opaque-admin-password-token",
            new_password="StrongPass1",
            origin="http://localhost:5173",
            referer=None,
        )

    assert exc_info.value.code == "admin_account_inactive"
    assert repo.password_updated is False
    assert unit_of_work.committed is False


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["confirm_password_setup", "confirm_password_reset"])
async def test_admin_password_mutations_enforce_shared_policy_before_token_claim(
    operation: str,
) -> None:
    repo = PasswordTokenRepo(admin_status="active")
    unit_of_work = FakeUnitOfWork()
    service = AdminService(
        settings=Settings(cookie_secure=False),
        repository=repo,
        unit_of_work=unit_of_work,
        auth_hub_service=object(),  # type: ignore[arg-type]
        audit_writer=FakeAuditWriter(),
    )

    with pytest.raises(APIError) as exc_info:
        await getattr(service, operation)(
            token="opaque-admin-password-token",
            new_password="alllowercase1",
            origin="http://localhost:5173",
            referer=None,
        )

    assert exc_info.value.code == "password_policy_failed"
    assert repo.password_updated is False
    assert unit_of_work.commit_count == 0


@pytest.mark.asyncio
async def test_refresh_rejects_expired_session_before_rotation() -> None:
    repo = SessionRepo(expired_refresh=True)
    unit_of_work = FakeUnitOfWork()
    service = AdminService(
        settings=Settings(cookie_secure=False),
        repository=repo,
        unit_of_work=unit_of_work,
        auth_hub_service=object(),  # type: ignore[arg-type]
        audit_writer=FakeAuditWriter(),
        token_service=repo.token_service,
    )

    with pytest.raises(APIError) as exc_info:
        await service.refresh(
            refresh_token=repo.refresh_token,
            user_agent=None,
            ip_address=None,
        )

    assert exc_info.value.code == "admin_session_expired"
    assert repo.rotated is False
    assert unit_of_work.committed is False


@pytest.mark.asyncio
async def test_refresh_rejects_idle_expired_session_before_rotation() -> None:
    repo = SessionRepo(idle_expired_refresh=True)
    unit_of_work = FakeUnitOfWork()
    service = AdminService(
        settings=Settings(cookie_secure=False),
        repository=repo,
        unit_of_work=unit_of_work,
        auth_hub_service=object(),  # type: ignore[arg-type]
        audit_writer=FakeAuditWriter(),
        token_service=repo.token_service,
    )

    with pytest.raises(APIError) as exc_info:
        await service.refresh(
            refresh_token=repo.refresh_token,
            user_agent=None,
            ip_address=None,
        )

    assert exc_info.value.code == "admin_session_expired"
    assert repo.rotated is False
    assert unit_of_work.committed is False


@pytest.mark.asyncio
async def test_current_principal_rejects_idle_expired_session() -> None:
    repo = SessionRepo(idle_expired_current=True)
    service = AdminService(
        settings=Settings(cookie_secure=False),
        repository=repo,
        unit_of_work=FakeUnitOfWork(),
        auth_hub_service=object(),  # type: ignore[arg-type]
        audit_writer=FakeAuditWriter(),
    )
    token = service.access_tokens.issue(
        contour=PortalContour.ADMIN_PANEL,
        subject_id=repo.admin_id,
        session_id=repo.current_session_id,
    )

    with pytest.raises(APIError) as exc_info:
        await service.current_principal(token)

    assert exc_info.value.code == "admin_session_expired"


@pytest.mark.asyncio
async def test_refresh_uses_expected_hash_and_version_for_atomic_rotation() -> None:
    repo = SessionRepo()
    unit_of_work = FakeUnitOfWork()
    audit = FakeAuditWriter()
    service = AdminService(
        settings=Settings(cookie_secure=False),
        repository=repo,
        unit_of_work=unit_of_work,
        auth_hub_service=object(),  # type: ignore[arg-type]
        audit_writer=audit,
        token_service=repo.token_service,
    )

    issued = await service.refresh(
        refresh_token=repo.refresh_token,
        user_agent=None,
        ip_address=None,
    )

    assert repo.rotation_kwargs["contour"] == PortalContour.ADMIN_PANEL
    assert repo.rotation_kwargs["session_id"] == repo.current_session_id
    assert repo.rotation_kwargs["expected_refresh_token_hash"] == repo.refresh_hash
    assert repo.rotation_kwargs["expected_token_version"] == 1
    assert repo.rotation_kwargs["idle_expires_at"] <= repo.rotation_kwargs["expires_at"]
    assert issued.session.expires_at == repo.rotation_kwargs["expires_at"]
    assert issued.session.token_version == 2
    assert unit_of_work.commit_count == 1
    assert repo.revoked is False
    assert [event.event_type for event in audit.events] == [
        "admin.auth.session_refreshed"
    ]
    assert audit.events[0].subject_id == repo.admin_id
    assert audit.events[0].session_id == repo.current_session_id
    assert audit.events[0].metadata == {
        "actor_id": str(repo.admin_id),
        "target_admin_id": str(repo.admin_id),
        "result": "succeeded",
        "session_version": 2,
    }
    assert repo.refresh_token not in repr(audit.events[0])


@pytest.mark.asyncio
async def test_refresh_cas_loser_revokes_winning_session_fail_closed() -> None:
    repo = SessionRepo(cas_succeeds=False)
    unit_of_work = FakeUnitOfWork()
    audit = FakeAuditWriter()
    service = AdminService(
        settings=Settings(cookie_secure=False),
        repository=repo,
        unit_of_work=unit_of_work,
        auth_hub_service=object(),  # type: ignore[arg-type]
        audit_writer=audit,
        token_service=repo.token_service,
    )

    with pytest.raises(APIError) as exc_info:
        await service.refresh(
            refresh_token=repo.refresh_token,
            user_agent=None,
            ip_address=None,
        )

    assert exc_info.value.code == "admin_refresh_reuse_detected"
    assert repo.rotated is True
    assert repo.revoked is True
    assert unit_of_work.commit_count == 1
    assert [event.event_type for event in audit.events] == [
        "admin.auth.refresh_reuse_detected"
    ]
    assert audit.events[0].metadata["result"] == "revoked"
    assert repo.refresh_token not in repr(audit.events[0])


@pytest.mark.asyncio
async def test_refresh_precheck_reuse_revokes_session_before_cas() -> None:
    repo = SessionRepo(returned_refresh_hash="stale-hash")
    unit_of_work = FakeUnitOfWork()
    service = AdminService(
        settings=Settings(cookie_secure=False),
        repository=repo,
        unit_of_work=unit_of_work,
        auth_hub_service=object(),  # type: ignore[arg-type]
        audit_writer=FakeAuditWriter(),
        token_service=repo.token_service,
    )

    with pytest.raises(APIError) as exc_info:
        await service.refresh(
            refresh_token=repo.refresh_token,
            user_agent=None,
            ip_address=None,
        )

    assert exc_info.value.code == "admin_refresh_reuse_detected"
    assert repo.rotated is False
    assert repo.revoked is True
    assert unit_of_work.commit_count == 1


@pytest.mark.asyncio
async def test_self_session_revoke_rejects_foreign_admin_session() -> None:
    repo = SessionRepo()
    unit_of_work = FakeUnitOfWork()
    service = AdminService(
        settings=Settings(cookie_secure=False),
        repository=repo,
        unit_of_work=unit_of_work,
        auth_hub_service=object(),  # type: ignore[arg-type]
        audit_writer=FakeAuditWriter(),
    )

    with pytest.raises(APIError) as exc_info:
        await service.revoke_session(repo.principal(), repo.target_session_id)

    assert exc_info.value.code == "admin_session_not_found"
    assert repo.revoked is False
    assert unit_of_work.committed is False


@pytest.mark.asyncio
async def test_list_sessions_returns_only_active_unrevoked_sessions() -> None:
    repo = SessionRepo()
    service = AdminService(
        settings=Settings(cookie_secure=False),
        repository=repo,
        unit_of_work=FakeUnitOfWork(),
        auth_hub_service=object(),  # type: ignore[arg-type]
        audit_writer=FakeAuditWriter(),
    )

    sessions = await service.list_sessions(repo.principal())

    assert [session.id for session in sessions] == [repo.current_session_id]


@pytest.mark.asyncio
async def test_password_reset_confirm_rejects_inactive_admin() -> None:
    repo = PasswordTokenRepo(admin_status="blocked")
    unit_of_work = FakeUnitOfWork()
    service = AdminService(
        settings=Settings(cookie_secure=False),
        repository=repo,
        unit_of_work=unit_of_work,
        auth_hub_service=object(),  # type: ignore[arg-type]
        audit_writer=FakeAuditWriter(),
    )

    with pytest.raises(APIError) as exc_info:
        await service.confirm_password_reset(
            token="opaque-admin-password-token",
            new_password="StrongPass1",
            origin="http://localhost:5173",
            referer=None,
        )

    assert exc_info.value.code == "admin_account_inactive"
    assert repo.password_updated is False
    assert unit_of_work.committed is False
