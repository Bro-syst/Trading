from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from app.common.api_errors import APIError
from app.infrastructure.config.settings import Settings
from app.infrastructure.security.contours import PortalContour
from app.infrastructure.security.opaque_tokens import OpaqueTokenService
from app.modules.admin.application.service import (
    AdminService,
    AdminSession,
    AdminTOTPLoginChallenge,
    AdminTOTPRequired,
    AdminUser,
    IssuedAdminSession,
    TOTPEnrollment,
)
from app.modules.auth_hub.application.service import (
    AuthHubAccount,
    AuthHubTokenRecord,
    ConsumedHandoff,
)


class FakeUnitOfWork:
    def __init__(self) -> None:
        self.commit_count = 0
        self.rollback_count = 0

    async def commit(self) -> None:
        self.commit_count += 1

    async def rollback(self) -> None:
        self.rollback_count += 1


class FakeAuditWriter:
    def __init__(self, *, fail: bool = False) -> None:
        self.events = []
        self.fail = fail

    async def write(self, event):
        if self.fail:
            raise RuntimeError("audit failure")
        self.events.append(event)
        return event


class FakeAuthHub:
    def __init__(self, admin_id) -> None:
        self.admin_id = admin_id

    async def authenticate_for_contour(self, **kwargs) -> ConsumedHandoff:
        assert kwargs["expected_contour"] is PortalContour.ADMIN_PANEL
        assert kwargs["password"] == "StrongPass1"
        return ConsumedHandoff(
            target_contour=PortalContour.ADMIN_PANEL,
            subject_id=self.admin_id,
            email="admin@example.test",
        )


class FakeRejectedAuthHub:
    async def authenticate_for_contour(self, **_kwargs) -> ConsumedHandoff:
        raise APIError(
            status_code=401,
            code="invalid_credentials",
            message="Invalid credentials.",
        )


class FakeTOTP:
    digits = 6

    def verify_code(self, *, secret, code, at_time=None) -> bool:
        assert secret == "JBSWY3DPEHPK3PXP"
        assert at_time is not None
        return code == "123456"


class FakeAdminTOTPRepository:
    def __init__(self) -> None:
        now = datetime.now(UTC)
        self.admin = AdminUser(
            id=uuid4(),
            email="admin@example.test",
            role="platform_admin",
            status="active",
            created_at=now,
            updated_at=now,
            last_login_at=None,
            totp_enabled=True,
            totp_secret="JBSWY3DPEHPK3PXP",
        )
        self.tokens = OpaqueTokenService()
        self.challenge_hash: str | None = None
        self.challenge: AdminTOTPLoginChallenge | None = None
        self.created_sessions = 0
        self.updated_last_login = 0

    async def get_admin(self, admin_id, **_kwargs):
        return self.admin if admin_id == self.admin.id else None

    async def get_admin_by_email(self, email_normalized):
        if email_normalized == self.admin.email:
            return self.admin
        return None

    async def replace_totp_login_challenge(self, **kwargs) -> None:
        assert kwargs["admin_id"] == self.admin.id
        self.challenge_hash = kwargs["token_hash"]
        self.challenge = AdminTOTPLoginChallenge(
            id=uuid4(),
            admin_id=self.admin.id,
            expires_at=kwargs["expires_at"],
            attempt_count=0,
            max_attempts=kwargs["max_attempts"],
            consumed_at=None,
            invalidated_at=None,
            admin=self.admin,
        )

    async def get_totp_login_challenge_for_update(self, token_hash):
        return self.challenge if token_hash == self.challenge_hash else None

    async def record_totp_challenge_failure(self, **kwargs) -> bool:
        challenge = self.challenge
        if (
            challenge is None
            or challenge.id != kwargs["challenge_id"]
            or challenge.attempt_count != kwargs["expected_attempt_count"]
            or challenge.consumed_at is not None
            or challenge.invalidated_at is not None
        ):
            return False
        self.challenge = replace(
            challenge,
            attempt_count=kwargs["attempt_count"],
            invalidated_at=kwargs["invalidated_at"],
        )
        return True

    async def consume_totp_login_challenge(self, **kwargs) -> bool:
        challenge = self.challenge
        if (
            challenge is None
            or challenge.id != kwargs["challenge_id"]
            or challenge.consumed_at is not None
            or challenge.invalidated_at is not None
        ):
            return False
        self.challenge = replace(challenge, consumed_at=kwargs["now"])
        return True

    async def create_session(self, **kwargs) -> AdminSession:
        self.created_sessions += 1
        return AdminSession(
            id=uuid4(),
            subject_id=kwargs["subject_id"],
            refresh_token_hash=kwargs["refresh_token_hash"],
            csrf_token_hash=kwargs["csrf_token_hash"],
            token_version=1,
            created_at=datetime.now(UTC),
            last_seen_at=kwargs["now"],
            expires_at=kwargs["expires_at"],
            idle_expires_at=kwargs["idle_expires_at"],
            revoked_at=None,
        )

    async def update_admin_last_login(self, **kwargs) -> None:
        self.updated_last_login += 1


def _service(*, max_attempts: int = 3, audit_writer=None, auth_hub=None):
    repository = FakeAdminTOTPRepository()
    unit_of_work = FakeUnitOfWork()
    service = AdminService(
        settings=Settings(
            cookie_secure=False,
            admin_totp_login_challenge_max_attempts=max_attempts,
        ),
        repository=repository,  # type: ignore[arg-type]
        unit_of_work=unit_of_work,
        auth_hub_service=auth_hub or FakeAuthHub(repository.admin.id),  # type: ignore[arg-type]
        audit_writer=audit_writer or FakeAuditWriter(),
        token_service=repository.tokens,
        totp_service=FakeTOTP(),  # type: ignore[arg-type]
    )
    return service, repository, unit_of_work


async def _password_step(service: AdminService) -> AdminTOTPRequired:
    result = await service.login(
        email="admin@example.test",
        password="StrongPass1",
        origin="http://localhost:5173",
        referer=None,
        user_agent="test-agent",
        ip_address="127.0.0.1",
    )
    assert isinstance(result, AdminTOTPRequired)
    return result


@pytest.mark.asyncio
async def test_password_success_creates_only_hashed_admin_totp_challenge() -> None:
    service, repository, unit_of_work = _service()

    required = await _password_step(service)

    assert required.auth_state == "totp_required"
    assert required.expires_at > datetime.now(UTC)
    assert repository.challenge_hash == repository.tokens.hash(required.challenge_token)
    assert repository.challenge_hash != required.challenge_token
    assert repository.created_sessions == 0
    assert repository.updated_last_login == 0
    assert unit_of_work.commit_count == 1
    assert required.challenge_token not in repr(required)
    event = service.audit_writer.events[-1]
    assert event.event_type == "admin.auth.login_challenge_created"
    assert event.subject_id == repository.admin.id
    assert event.metadata == {
        "actor_id": None,
        "target_admin_id": str(repository.admin.id),
        "result": "challenge_required",
    }
    assert required.challenge_token not in repr(event)


@pytest.mark.asyncio
async def test_valid_code_consumes_challenge_and_only_then_issues_admin_session() -> None:
    service, repository, unit_of_work = _service()
    required = await _password_step(service)

    issued = await service.verify_totp_login_challenge(
        challenge_token=required.challenge_token,
        code="123456",
        origin="http://localhost:5173",
        referer=None,
        user_agent="test-agent",
        ip_address="127.0.0.1",
    )

    assert isinstance(issued, IssuedAdminSession)
    assert issued.admin.id == repository.admin.id
    assert issued.admin.last_login_at is not None
    assert repository.challenge is not None
    assert repository.challenge.consumed_at is not None
    assert repository.created_sessions == 1
    assert repository.updated_last_login == 1
    assert unit_of_work.commit_count == 2
    event = service.audit_writer.events[-1]
    assert event.event_type == "admin.auth.totp_login_succeeded"
    assert event.session_id == issued.session.id
    assert event.metadata["challenge_id"] == str(repository.challenge.id)
    assert required.challenge_token not in repr(event)
    assert "123456" not in repr(event)

    with pytest.raises(APIError) as replay:
        await service.verify_totp_login_challenge(
            challenge_token=required.challenge_token,
            code="123456",
            origin="http://localhost:5173",
            referer=None,
            user_agent=None,
            ip_address=None,
        )
    assert replay.value.code == "admin_login_challenge_consumed"
    assert repository.created_sessions == 1


@pytest.mark.asyncio
async def test_invalid_codes_are_bounded_and_exhausted_challenge_stays_terminal() -> None:
    service, repository, _ = _service(max_attempts=3)
    required = await _password_step(service)

    for expected_code in (
        "admin_totp_code_invalid",
        "admin_totp_code_invalid",
        "admin_login_challenge_attempts_exceeded",
    ):
        with pytest.raises(APIError) as failure:
            await service.verify_totp_login_challenge(
                challenge_token=required.challenge_token,
                code="000000",
                origin="http://localhost:5173",
                referer=None,
                user_agent=None,
                ip_address=None,
            )
        assert failure.value.code == expected_code

    assert repository.challenge is not None
    assert repository.challenge.attempt_count == 3
    assert repository.challenge.invalidated_at is not None
    assert repository.created_sessions == 0
    failures = [
        event
        for event in service.audit_writer.events
        if event.event_type == "admin.auth.login_challenge_failed"
    ]
    assert [event.metadata["failed_attempts"] for event in failures] == [1, 2, 3]
    assert failures[-1].metadata["result"] == "attempts_exceeded"
    assert all("000000" not in repr(event) for event in failures)

    with pytest.raises(APIError) as terminal:
        await service.verify_totp_login_challenge(
            challenge_token=required.challenge_token,
            code="123456",
            origin="http://localhost:5173",
            referer=None,
            user_agent=None,
            ip_address=None,
        )
    assert terminal.value.code == "admin_login_challenge_attempts_exceeded"


@pytest.mark.asyncio
async def test_invalid_expired_and_wrong_origin_challenges_fail_without_session() -> None:
    service, repository, _ = _service()
    required = await _password_step(service)

    with pytest.raises(APIError) as unknown:
        await service.verify_totp_login_challenge(
            challenge_token="not-the-issued-opaque-challenge",
            code="123456",
            origin="http://localhost:5173",
            referer=None,
            user_agent=None,
            ip_address=None,
        )
    assert unknown.value.code == "admin_login_challenge_invalid"

    assert repository.challenge is not None
    repository.challenge = replace(
        repository.challenge,
        expires_at=datetime.now(UTC) - timedelta(seconds=1),
    )
    with pytest.raises(APIError) as expired:
        await service.verify_totp_login_challenge(
            challenge_token=required.challenge_token,
            code="123456",
            origin="http://localhost:5173",
            referer=None,
            user_agent=None,
            ip_address=None,
        )
    assert expired.value.code == "admin_login_challenge_expired"

    with pytest.raises(APIError) as wrong_origin:
        await service.verify_totp_login_challenge(
            challenge_token=required.challenge_token,
            code="123456",
            origin="https://hostile.example",
            referer=None,
            user_agent=None,
            ip_address=None,
        )
    assert wrong_origin.value.code == "admin_public_origin_forbidden"
    assert repository.created_sessions == 0


@pytest.mark.asyncio
async def test_login_challenge_and_audit_failure_share_rollback_boundary() -> None:
    audit = FakeAuditWriter(fail=True)
    service, repository, unit_of_work = _service(audit_writer=audit)

    with pytest.raises(RuntimeError, match="audit failure"):
        await _password_step(service)

    assert repository.created_sessions == 0
    assert unit_of_work.commit_count == 0
    assert unit_of_work.rollback_count == 1


@pytest.mark.asyncio
async def test_failed_login_audit_failure_rolls_back_before_propagation() -> None:
    service, _, unit_of_work = _service(
        audit_writer=FakeAuditWriter(fail=True),
        auth_hub=FakeRejectedAuthHub(),
    )

    with pytest.raises(RuntimeError, match="audit failure"):
        await service.login(
            email="admin@example.test",
            password="WrongPass1",
            origin="http://localhost:5173",
            referer=None,
            user_agent="test-agent",
            ip_address="127.0.0.1",
        )

    assert unit_of_work.commit_count == 0
    assert unit_of_work.rollback_count == 1


def test_authentication_dtos_hide_secrets_and_hashes_from_repr() -> None:
    now = datetime.now(UTC)
    admin_id = uuid4()
    secret_markers = {
        "admin-password-hash-marker",
        "auth-token-hash-marker",
        "account-email-marker@example.test",
        "handoff-email-marker@example.test",
        "refresh-hash-marker",
        "csrf-hash-marker",
        "access-token-marker",
        "refresh-token-marker",
        "csrf-token-marker",
        "totp-secret-marker",
    }
    admin = AdminUser(
        id=admin_id,
        email="admin@example.test",
        role="platform_admin",
        status="active",
        created_at=now,
        updated_at=now,
        last_login_at=None,
    )
    session = AdminSession(
        id=uuid4(),
        subject_id=admin_id,
        refresh_token_hash="refresh-hash-marker",
        csrf_token_hash="csrf-hash-marker",
        token_version=1,
        created_at=now,
        expires_at=now + timedelta(hours=1),
        revoked_at=None,
    )
    values = (
        AuthHubAccount(
            id=uuid4(),
            email="admin@example.test",
            email_normalized="admin@example.test",
            contour=PortalContour.ADMIN_PANEL,
            subject_id=admin_id,
            password_hash="admin-password-hash-marker",
            status="active",
        ),
        AuthHubTokenRecord(
            id=uuid4(),
            token_hash="auth-token-hash-marker",
            contour=PortalContour.ADMIN_PANEL,
            subject_id=admin_id,
            email="account-email-marker@example.test",
            expires_at=now + timedelta(minutes=5),
            consumed_at=None,
        ),
        ConsumedHandoff(
            target_contour=PortalContour.ADMIN_PANEL,
            subject_id=admin_id,
            email="handoff-email-marker@example.test",
        ),
        session,
        IssuedAdminSession(
            admin=admin,
            session=session,
            access_token="access-token-marker",
            refresh_token="refresh-token-marker",
            csrf_token="csrf-token-marker",
        ),
        TOTPEnrollment(
            id=uuid4(),
            admin_id=admin_id,
            secret="totp-secret-marker",
            expires_at=now + timedelta(minutes=5),
            confirmed_at=None,
        ),
    )

    rendered = "\n".join(repr(value) for value in values)
    assert all(marker not in rendered for marker in secret_markers)
