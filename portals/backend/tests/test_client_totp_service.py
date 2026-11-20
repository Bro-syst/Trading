from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest

from app.infrastructure.config.settings import Settings
from app.infrastructure.security.opaque_tokens import OpaqueTokenService
from app.infrastructure.security.totp import StandardTOTPService
from app.modules.client_iam.application.auth_dto import (
    ClientAuthIdentity,
    ClientAuthSession,
    ClientPrincipal,
    ClientTOTPRequired,
)
from app.modules.client_iam.application.auth_service import ClientAuthService
from app.modules.client_iam.application.errors import ClientAuthError, ClientIAMError
from app.modules.client_iam.application.totp_dto import (
    ClientTOTPEnrollment,
    ClientTOTPEnrollmentSummary,
    ClientTOTPFactor,
    ClientTOTPIdentity,
    ClientTOTPLoginChallenge,
)
from app.modules.client_iam.application.totp_service import ClientTOTPService

NOW = datetime(2026, 8, 27, 12, 0, tzinfo=UTC)
ORIGIN = "http://localhost:5174"
SECRET = "JBSWY3DPEHPK3PXP"


class UnitOfWork:
    def __init__(self) -> None:
        self.commits = 0
        self.rollbacks = 0

    async def commit(self) -> None:
        self.commits += 1

    async def rollback(self) -> None:
        self.rollbacks += 1


class AuditWriter:
    def __init__(self, *, fail: bool = False) -> None:
        self.events = []
        self.fail = fail

    async def write(self, event):
        if self.fail:
            raise RuntimeError("audit unavailable")
        self.events.append(event)
        return object()


class PasswordHasher:
    def hash(self, value: str) -> str:
        return f"hashed:{value}"

    def verify(self, value: str, hashed: str) -> bool:
        return hashed == f"hashed:{value}"


class FixedTOTP(StandardTOTPService):
    def generate_secret(self) -> str:
        return SECRET


def _identity(*, enabled: bool = False):
    return ClientAuthIdentity(
        user_id=uuid4(),
        client_account_id=uuid4(),
        email="client@example.test",
        email_normalized="client@example.test",
        role_code="client_admin",
        user_status="active",
        account_status="active",
        failed_login_attempts=2,
        locked_until=None,
        password_hash="hashed:StrongPass1",
        auth_status="active",
        totp_enabled=enabled,
    )


def _session(identity: ClientAuthIdentity) -> ClientAuthSession:
    return ClientAuthSession(
        id=uuid4(),
        subject_id=identity.user_id,
        refresh_token_hash="refresh-hash",
        csrf_token_hash="csrf-hash",
        token_version=1,
        created_at=NOW,
        expires_at=NOW + timedelta(days=1),
        revoked_at=None,
    )


class Repository:
    def __init__(self, identity: ClientAuthIdentity | None = None) -> None:
        self.identity = identity or _identity()
        self.enrollments: dict[UUID, ClientTOTPEnrollment] = {}
        self.challenges: dict[UUID, ClientTOTPLoginChallenge] = {}
        self.challenge_hashes: dict[UUID, str] = {}
        self.sessions: dict[UUID, ClientAuthSession] = {}
        self.revoked_sessions = 0
        self.factor_secret = SECRET if self.identity and self.identity.totp_enabled else None
        self.factor_reads = 0
        self.enrollment_secret_reads = 0

    def _totp_identity(self) -> ClientTOTPIdentity:
        assert self.identity is not None
        return ClientTOTPIdentity(
            user_id=self.identity.user_id,
            client_account_id=self.identity.client_account_id,
            email=self.identity.email,
            role_code=self.identity.role_code,
            user_status=self.identity.user_status,
            account_status=self.identity.account_status,
            auth_status=self.identity.auth_status,
            totp_enabled=self.identity.totp_enabled,
        )

    async def get_identity_by_email_for_update(self, email_normalized):
        if self.identity and self.identity.email_normalized == email_normalized:
            return self.identity
        return None

    async def get_totp_identity_by_user_id(self, user_id, *, for_update=False):
        del for_update
        if self.identity and self.identity.user_id == user_id:
            return self._totp_identity()
        return None

    async def get_pending_totp_enrollment_summary(self, *, user_id, for_update=False):
        del for_update
        enrollment = next(
            (
                item
                for item in reversed(list(self.enrollments.values()))
                if item.client_user_id == user_id
                and item.confirmed_at is None
                and item.invalidated_at is None
            ),
            None,
        )
        if enrollment is None:
            return None
        return ClientTOTPEnrollmentSummary(
            id=enrollment.id,
            client_user_id=enrollment.client_user_id,
            expires_at=enrollment.expires_at,
        )

    async def get_totp_factor_for_update(self, *, user_id):
        self.factor_reads += 1
        if (
            not self.identity
            or self.identity.user_id != user_id
            or self.factor_secret is None
        ):
            return None
        return ClientTOTPFactor(
            identity=self._totp_identity(),
            secret=self.factor_secret,
        )

    async def get_totp_enrollment_for_update(self, *, enrollment_id, user_id, now):
        item = self.enrollments.get(enrollment_id)
        if (
            item
            and item.client_user_id == user_id
            and item.confirmed_at is None
            and item.invalidated_at is None
            and item.expires_at > now
        ):
            self.enrollment_secret_reads += 1
            return item
        return None

    async def replace_pending_totp_enrollment(
        self, *, user_id, secret, expires_at, now
    ):
        await self.invalidate_totp_enrollments(user_id=user_id, now=now)
        item = ClientTOTPEnrollment(
            id=uuid4(),
            client_user_id=user_id,
            secret=secret,
            expires_at=expires_at,
            confirmed_at=None,
            invalidated_at=None,
        )
        self.enrollments[item.id] = item
        return ClientTOTPEnrollmentSummary(
            id=item.id,
            client_user_id=item.client_user_id,
            expires_at=item.expires_at,
        )

    async def enable_totp_from_enrollment(
        self, *, enrollment_id, user_id, secret, now
    ):
        item = self.enrollments.get(enrollment_id)
        if (
            item is None
            or item.client_user_id != user_id
            or item.confirmed_at
            or item.invalidated_at
            or item.expires_at <= now
        ):
            return False
        self.enrollments[item.id] = replace(item, confirmed_at=now)
        self.identity = replace(self.identity, totp_enabled=True)
        self.factor_secret = secret
        return True

    async def disable_totp(self, *, user_id, now):
        del now
        if not self.identity or self.identity.user_id != user_id:
            return False
        self.identity = replace(self.identity, totp_enabled=False)
        self.factor_secret = None
        return True

    async def invalidate_totp_enrollments(self, *, user_id, now):
        count = 0
        for key, item in list(self.enrollments.items()):
            if (
                item.client_user_id == user_id
                and item.confirmed_at is None
                and item.invalidated_at is None
            ):
                self.enrollments[key] = replace(item, invalidated_at=now)
                count += 1
        return count

    async def invalidate_totp_challenges(self, *, user_id, now):
        count = 0
        for key, item in list(self.challenges.items()):
            if (
                item.client_user_id == user_id
                and item.consumed_at is None
                and item.invalidated_at is None
            ):
                self.challenges[key] = replace(item, invalidated_at=now)
                count += 1
        return count

    async def replace_totp_login_challenge(
        self, *, user_id, token_hash, expires_at, max_attempts, now
    ):
        await self.invalidate_totp_challenges(user_id=user_id, now=now)
        item = ClientTOTPLoginChallenge(
            id=uuid4(),
            client_user_id=user_id,
            expires_at=expires_at,
            attempt_count=0,
            max_attempts=max_attempts,
            consumed_at=None,
            invalidated_at=None,
            identity=self._totp_identity(),
        )
        self.challenges[item.id] = item
        self.challenge_hashes[item.id] = token_hash

    async def get_totp_login_challenge_for_update(self, token_hash):
        return next(
            (
                item
                for item in self.challenges.values()
                if self.challenge_hashes[item.id] == token_hash
            ),
            None,
        )

    async def record_totp_challenge_failure(
        self,
        *,
        challenge_id,
        user_id,
        expected_attempt_count,
        attempt_count,
        invalidated_at,
        locked_until,
        now,
    ):
        del now
        item = self.challenges.get(challenge_id)
        if (
            not item
            or item.client_user_id != user_id
            or item.attempt_count != expected_attempt_count
            or item.consumed_at
            or item.invalidated_at
        ):
            return False
        self.challenges[item.id] = replace(
            item,
            attempt_count=attempt_count,
            invalidated_at=invalidated_at,
        )
        if locked_until:
            self.identity = replace(
                self.identity,
                failed_login_attempts=attempt_count,
                locked_until=locked_until,
            )
        return True

    async def consume_totp_login_challenge(
        self, *, challenge_id, user_id, token_hash, now
    ):
        item = self.challenges.get(challenge_id)
        if (
            not item
            or item.client_user_id != user_id
            or self.challenge_hashes[item.id] != token_hash
            or item.consumed_at
            or item.invalidated_at
            or item.expires_at <= now
        ):
            return False
        self.challenges[item.id] = replace(item, consumed_at=now)
        return True

    async def set_login_protection(self, **kwargs):
        self.identity = replace(
            self.identity,
            failed_login_attempts=kwargs["failed_login_attempts"],
            locked_until=kwargs["locked_until"],
        )
        return self.identity

    async def create_session(self, **kwargs):
        item = ClientAuthSession(
            id=kwargs["session_id"],
            subject_id=kwargs["subject_id"],
            refresh_token_hash=kwargs["refresh_token_hash"],
            csrf_token_hash=kwargs["csrf_token_hash"],
            token_version=1,
            created_at=NOW,
            last_seen_at=kwargs["now"],
            expires_at=kwargs["expires_at"],
            idle_expires_at=kwargs["idle_expires_at"],
            revoked_at=None,
        )
        self.sessions[item.id] = item
        return item

    async def revoke_subject_sessions(self, *, subject_id, now, reason):
        del subject_id, now, reason
        return self.revoked_sessions


def _service(
    repo: Repository,
    *,
    audit: AuditWriter | None = None,
    uow: UnitOfWork | None = None,
    now: datetime = NOW,
):
    settings = Settings(
        cookie_secure=False,
        client_totp_login_challenge_max_attempts=3,
        client_login_lock_seconds=60,
    )
    audit = audit or AuditWriter()
    uow = uow or UnitOfWork()
    totp = FixedTOTP(settings=settings)
    return (
        ClientTOTPService(
            settings=settings,
            repository=repo,
            unit_of_work=uow,
            audit_writer=audit,
            totp_service=totp,
            clock=lambda: now,
        ),
        totp,
        audit,
        uow,
    )


def _code(totp: StandardTOTPService, *, now: datetime = NOW) -> str:
    counter = int(now.timestamp()) // totp.period_seconds
    return totp._generate_code(secret=SECRET, counter=counter)


def _principal(repo: Repository) -> ClientPrincipal:
    return ClientPrincipal(identity=repo.identity, session=_session(repo.identity))


def _last_challenge(repo: Repository) -> ClientTOTPLoginChallenge:
    return next(reversed(repo.challenges.values()))


@pytest.mark.asyncio
async def test_enrollment_state_variants_replacement_and_raw_one_time_channel() -> None:
    repo = Repository()
    service, _, audit, uow = _service(repo)
    principal = _principal(repo)

    assert (await service.status(principal)).status == "disabled"
    first = await service.begin_enrollment(principal)
    assert first.status == "pending"
    assert first.manual_setup_key == SECRET
    assert first.otpauth_uri and f"secret={SECRET}" in first.otpauth_uri
    assert first.enrollment_id and first.expires_at and first.issuer
    summary = await service.status(principal)
    assert summary.status == "pending"
    assert summary.enrollment_id == first.enrollment_id
    assert summary.otpauth_uri is None and summary.manual_setup_key is None

    second = await service.begin_enrollment(principal)
    assert second.enrollment_id != first.enrollment_id
    assert repo.enrollments[first.enrollment_id].invalidated_at == NOW
    assert audit.events[-1].event_type == "client.auth.totp_enrollment_started"
    assert SECRET not in repr(audit.events)
    assert uow.commits == 2


@pytest.mark.asyncio
async def test_confirm_enrollment_rejects_wrong_user_expiry_and_code_then_enables() -> None:
    repo = Repository()
    service, totp, audit, _ = _service(repo)
    principal = _principal(repo)
    pending = await service.begin_enrollment(principal)

    with pytest.raises(ClientAuthError, match="totp_enrollment_invalid"):
        await service.confirm_enrollment(
            principal=principal,
            enrollment_id=uuid4(),
            code=_code(totp),
        )
    with pytest.raises(ClientAuthError, match="totp_code_invalid"):
        await service.confirm_enrollment(
            principal=principal,
            enrollment_id=pending.enrollment_id,
            code="000000",
        )
    repo.enrollments[pending.enrollment_id] = replace(
        repo.enrollments[pending.enrollment_id],
        expires_at=NOW,
    )
    with pytest.raises(ClientAuthError, match="totp_enrollment_invalid"):
        await service.confirm_enrollment(
            principal=principal,
            enrollment_id=pending.enrollment_id,
            code=_code(totp),
        )
    assert repo.enrollment_secret_reads == 1

    repo.enrollments[pending.enrollment_id] = replace(
        repo.enrollments[pending.enrollment_id],
        expires_at=NOW + timedelta(minutes=5),
    )
    repo.enrollment_secret_reads = 0
    result = await service.confirm_enrollment(
        principal=principal,
        enrollment_id=pending.enrollment_id,
        code=_code(totp),
    )
    assert repo.enrollment_secret_reads == 1
    assert result.status == "enabled"
    assert all(value is None for value in result.__dict__.values() if value != "enabled")
    assert repo.identity.totp_enabled and repo.factor_secret == SECRET
    assert audit.events[-1].event_type == "client.auth.totp_enabled"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "terminal_state",
    ["expired", "confirmed", "invalidated"],
)
async def test_confirm_terminal_enrollment_never_reads_secret(
    terminal_state: str,
) -> None:
    repo = Repository()
    service, totp, _, _ = _service(repo)
    principal = _principal(repo)
    pending = await service.begin_enrollment(principal)
    mutation = {
        "expired": {"expires_at": NOW},
        "confirmed": {"confirmed_at": NOW},
        "invalidated": {"invalidated_at": NOW},
    }[terminal_state]
    repo.enrollments[pending.enrollment_id] = replace(
        repo.enrollments[pending.enrollment_id],
        **mutation,
    )

    with pytest.raises(ClientAuthError) as error:
        await service.confirm_enrollment(
            principal=principal,
            enrollment_id=pending.enrollment_id,
            code=_code(totp),
        )

    assert error.value.code == "totp_enrollment_invalid"
    assert repo.enrollment_secret_reads == 0


@pytest.mark.asyncio
async def test_confirm_fails_closed_when_conditional_enable_loses_race() -> None:
    repo = Repository()
    service, totp, _, uow = _service(repo)
    principal = _principal(repo)
    pending = await service.begin_enrollment(principal)

    async def lose_race(**kwargs):
        del kwargs
        return False

    repo.enable_totp_from_enrollment = lose_race
    with pytest.raises(ClientAuthError, match="totp_enrollment_invalid"):
        await service.confirm_enrollment(
            principal=principal,
            enrollment_id=pending.enrollment_id,
            code=_code(totp),
        )
    assert uow.rollbacks == 1


@pytest.mark.asyncio
async def test_disable_requires_current_code_invalidates_pending_and_preserves_session() -> None:
    repo = Repository(_identity(enabled=True))
    service, totp, audit, _ = _service(repo)
    principal = _principal(repo)
    await repo.replace_pending_totp_enrollment(
        user_id=repo.identity.user_id,
        secret=SECRET,
        expires_at=NOW + timedelta(minutes=5),
        now=NOW,
    )
    await repo.replace_totp_login_challenge(
        user_id=repo.identity.user_id,
        token_hash="a" * 64,
        expires_at=NOW + timedelta(minutes=5),
        max_attempts=3,
        now=NOW,
    )

    with pytest.raises(ClientAuthError, match="totp_code_invalid"):
        await service.disable(principal=principal, code="bad")
    with pytest.raises(ClientAuthError, match="totp_code_invalid"):
        await service.disable(principal=principal, code="000000")
    result = await service.disable(principal=principal, code=_code(totp))
    assert result.status == "disabled"
    assert not repo.identity.totp_enabled and repo.factor_secret is None
    assert repo.revoked_sessions == 0
    assert all(item.invalidated_at for item in repo.enrollments.values())
    assert all(item.invalidated_at for item in repo.challenges.values())
    assert audit.events[-1].event_type == "client.auth.totp_disabled"

    disabled_repo = Repository()
    disabled_service, _, _, _ = _service(disabled_repo)
    with pytest.raises(ClientAuthError, match="totp_code_invalid"):
        await disabled_service.disable(
            principal=_principal(disabled_repo),
            code="123456",
        )

    missing_factor_repo = Repository(_identity(enabled=True))
    missing_factor_repo.factor_secret = None
    missing_factor_service, _, _, _ = _service(missing_factor_repo)
    with pytest.raises(ClientAuthError, match="totp_code_invalid"):
        await missing_factor_service.disable(
            principal=_principal(missing_factor_repo),
            code="123456",
        )


@pytest.mark.asyncio
async def test_enabled_password_login_returns_only_hash_persisted_challenge() -> None:
    repo = Repository(_identity(enabled=True))
    audit = AuditWriter()
    uow = UnitOfWork()
    service = ClientAuthService(
        settings=Settings(cookie_secure=False),
        repository=repo,
        totp_repository=repo,
        unit_of_work=uow,
        audit_writer=audit,
        password_hasher=PasswordHasher(),
        clock=lambda: NOW,
    )

    result = await service.login(
        email=repo.identity.email,
        password="StrongPass1",
        origin=ORIGIN,
        referer=None,
        user_agent="agent",
        ip_address="127.0.0.1",
    )

    assert isinstance(result, ClientTOTPRequired)
    assert result.auth_state == "totp_required"
    challenge = next(iter(repo.challenges.values()))
    assert repo.challenge_hashes[challenge.id] == OpaqueTokenService().hash(
        result.challenge_token
    )
    assert result.challenge_token not in repr(challenge)
    assert repo.sessions == {}
    assert audit.events == []
    assert uow.commits == 1


@pytest.mark.asyncio
async def test_enabled_factor_is_not_revealed_before_valid_password() -> None:
    repo = Repository(_identity(enabled=True))
    service = ClientAuthService(
        settings=Settings(cookie_secure=False),
        repository=repo,
        totp_repository=repo,
        unit_of_work=UnitOfWork(),
        audit_writer=AuditWriter(),
        password_hasher=PasswordHasher(),
        clock=lambda: NOW,
    )
    with pytest.raises(ClientAuthError) as error:
        await service.login(
            email=repo.identity.email,
            password="wrong-password",
            origin=ORIGIN,
            referer=None,
            user_agent=None,
            ip_address=None,
        )
    assert error.value.code == "invalid_credentials"
    assert repo.challenges == {} and repo.sessions == {}


@pytest.mark.asyncio
async def test_factor_material_is_loaded_only_at_totp_verification_boundaries() -> None:
    repo = Repository(_identity(enabled=True))
    totp_service, totp, _, _ = _service(repo)
    principal = _principal(repo)

    assert not hasattr(repo.identity, "totp_secret")
    assert (await totp_service.status(principal)).status == "enabled"
    assert repo.factor_reads == 0 and repo.enrollment_secret_reads == 0

    provisioning = await totp_service.begin_enrollment(principal)
    assert provisioning.manual_setup_key == SECRET
    assert (await totp_service.status(principal)).status == "pending"
    assert repo.factor_reads == 0 and repo.enrollment_secret_reads == 0
    with pytest.raises(ClientAuthError, match="totp_code_invalid"):
        await totp_service.confirm_enrollment(
            principal=principal,
            enrollment_id=provisioning.enrollment_id,
            code="malformed",
        )
    assert repo.enrollment_secret_reads == 0

    auth_service = ClientAuthService(
        settings=Settings(cookie_secure=False),
        repository=repo,
        totp_repository=repo,
        unit_of_work=UnitOfWork(),
        audit_writer=AuditWriter(),
        password_hasher=PasswordHasher(),
        clock=lambda: NOW,
    )
    required = await auth_service.login(
        email=repo.identity.email,
        password="StrongPass1",
        origin=ORIGIN,
        referer=None,
        user_agent=None,
        ip_address=None,
    )
    assert isinstance(required, ClientTOTPRequired)
    assert repo.factor_reads == 0
    with pytest.raises(ClientAuthError, match="totp_code_invalid"):
        await totp_service.verify_login_challenge(
            challenge_token=required.challenge_token,
            code="malformed",
            origin=ORIGIN,
            referer=None,
            user_agent=None,
            ip_address=None,
        )
    assert repo.factor_reads == 0

    await totp_service.verify_login_challenge(
        challenge_token=required.challenge_token,
        code=_code(totp),
        origin=ORIGIN,
        referer=None,
        user_agent=None,
        ip_address=None,
    )
    assert repo.factor_reads == 1


@pytest.mark.asyncio
async def test_verify_wrong_codes_increment_then_lock_and_never_create_session() -> None:
    repo = Repository(_identity(enabled=True))
    service, _, audit, _ = _service(repo)
    raw = "challenge-token-long-enough"
    await repo.replace_totp_login_challenge(
        user_id=repo.identity.user_id,
        token_hash=OpaqueTokenService().hash(raw),
        expires_at=NOW + timedelta(minutes=5),
        max_attempts=3,
        now=NOW,
    )
    challenge = _last_challenge(repo)

    for expected_code in (
        "totp_code_invalid",
        "totp_code_invalid",
        "client_login_challenge_attempts_exceeded",
    ):
        with pytest.raises(ClientAuthError) as error:
            await service.verify_login_challenge(
                challenge_token=raw,
                code="000000",
                origin=ORIGIN,
                referer=None,
                user_agent=None,
                ip_address=None,
            )
        assert error.value.code == expected_code

    stored = repo.challenges[challenge.id]
    assert stored.attempt_count == 3 and stored.invalidated_at == NOW
    assert repo.identity.locked_until == NOW + timedelta(seconds=60)
    assert repo.sessions == {}
    assert [event.event_type for event in audit.events] == [
        "client.auth.totp_challenge_failed"
    ] * 3


@pytest.mark.asyncio
async def test_verify_success_consumes_once_clears_lock_and_issues_one_session() -> None:
    repo = Repository(_identity(enabled=True))
    service, totp, audit, _ = _service(repo)
    raw = "challenge-token-long-enough"
    await repo.replace_totp_login_challenge(
        user_id=repo.identity.user_id,
        token_hash=OpaqueTokenService().hash(raw),
        expires_at=NOW + timedelta(minutes=5),
        max_attempts=3,
        now=NOW,
    )
    challenge = _last_challenge(repo)

    issued = await service.verify_login_challenge(
        challenge_token=raw,
        code=_code(totp),
        origin=ORIGIN,
        referer=None,
        user_agent="agent",
        ip_address="127.0.0.1",
    )
    assert issued.identity.failed_login_attempts == 0
    assert len(repo.sessions) == 1
    assert repo.challenges[challenge.id].consumed_at == NOW
    assert audit.events[-1].event_type == "client.auth.totp_login_succeeded"
    serialized = repr(audit.events)
    assert raw not in serialized and SECRET not in serialized and _code(totp) not in serialized

    with pytest.raises(ClientAuthError) as replay:
        await service.verify_login_challenge(
            challenge_token=raw,
            code=_code(totp),
            origin=ORIGIN,
            referer=None,
            user_agent=None,
            ip_address=None,
        )
    assert replay.value.code == "client_login_challenge_consumed"
    assert len(repo.sessions) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("mutation", "expected"),
    [
        ({"expires_at": NOW}, "client_login_challenge_expired"),
        ({"invalidated_at": NOW}, "client_login_challenge_invalid"),
        (
            {"invalidated_at": NOW, "attempt_count": 3},
            "client_login_challenge_attempts_exceeded",
        ),
    ],
)
async def test_verify_rejects_expired_and_terminal_challenge(mutation, expected) -> None:
    repo = Repository(_identity(enabled=True))
    service, totp, _, _ = _service(repo)
    raw = "challenge-token-long-enough"
    await repo.replace_totp_login_challenge(
        user_id=repo.identity.user_id,
        token_hash=OpaqueTokenService().hash(raw),
        expires_at=NOW + timedelta(minutes=5),
        max_attempts=3,
        now=NOW,
    )
    challenge = _last_challenge(repo)
    repo.challenges[challenge.id] = replace(challenge, **mutation)
    with pytest.raises(ClientAuthError) as error:
        await service.verify_login_challenge(
            challenge_token=raw,
            code=_code(totp),
            origin=ORIGIN,
            referer=None,
            user_agent=None,
            ip_address=None,
        )
    assert error.value.code == expected
    assert repo.sessions == {}


@pytest.mark.asyncio
async def test_verify_rejects_unknown_origin_inactive_factor_and_repository_race() -> None:
    repo = Repository(_identity(enabled=True))
    service, totp, _, _ = _service(repo)
    with pytest.raises(ClientAuthError, match="client_public_origin_forbidden"):
        await service.verify_login_challenge(
            challenge_token="unknown-token-long-enough",
            code=_code(totp),
            origin="http://localhost:5173",
            referer=None,
            user_agent=None,
            ip_address=None,
        )
    with pytest.raises(ClientAuthError, match="client_login_challenge_invalid"):
        await service.verify_login_challenge(
            challenge_token="unknown-token-long-enough",
            code=_code(totp),
            origin=ORIGIN,
            referer=None,
            user_agent=None,
            ip_address=None,
        )

    raw = "challenge-token-long-enough"
    await repo.replace_totp_login_challenge(
        user_id=repo.identity.user_id,
        token_hash=OpaqueTokenService().hash(raw),
        expires_at=NOW + timedelta(minutes=5),
        max_attempts=3,
        now=NOW,
    )
    challenge = _last_challenge(repo)
    repo.challenges[challenge.id] = replace(
        challenge,
        identity=replace(challenge.identity, account_status="blocked"),
    )
    with pytest.raises(ClientAuthError, match="client_login_challenge_invalid"):
        await service.verify_login_challenge(
            challenge_token=raw,
            code=_code(totp),
            origin=ORIGIN,
            referer=None,
            user_agent=None,
            ip_address=None,
        )


@pytest.mark.asyncio
async def test_operator_reset_is_atomic_safe_and_unknown_user_is_explicit() -> None:
    repo = Repository(_identity(enabled=True))
    repo.revoked_sessions = 4
    service, _, audit, _ = _service(repo)
    await repo.replace_pending_totp_enrollment(
        user_id=repo.identity.user_id,
        secret=SECRET,
        expires_at=NOW + timedelta(minutes=5),
        now=NOW,
    )
    await repo.replace_totp_login_challenge(
        user_id=repo.identity.user_id,
        token_hash="b" * 64,
        expires_at=NOW + timedelta(minutes=5),
        max_attempts=3,
        now=NOW,
    )

    result = await service.reset_by_operator(repo.identity.user_id)
    assert result.revoked_sessions == 4
    assert result.invalidated_enrollments == result.invalidated_challenges == 1
    assert audit.events[-1].event_type == "client.auth.totp_reset_by_operator"
    assert SECRET not in repr(audit.events[-1])

    repo.identity = None
    with pytest.raises(ClientIAMError, match="Client user not found"):
        await service.reset_by_operator(uuid4())


@pytest.mark.asyncio
async def test_audit_failure_rolls_back_application_uow() -> None:
    repo = Repository()
    uow = UnitOfWork()
    service, _, _, _ = _service(repo, audit=AuditWriter(fail=True), uow=uow)
    with pytest.raises(RuntimeError, match="audit unavailable"):
        await service.begin_enrollment(_principal(repo))
    assert uow.commits == 0 and uow.rollbacks == 1
