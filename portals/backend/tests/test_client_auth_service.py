from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest

from app.infrastructure.config.settings import Settings
from app.infrastructure.security.contours import PortalContour
from app.infrastructure.security.jwt_tokens import AccessTokenService
from app.infrastructure.security.opaque_tokens import OpaqueTokenService
from app.modules.client_iam.application.auth_dto import (
    ClientAuthIdentity,
    ClientAuthSession,
    ClientPrincipal,
)
from app.modules.client_iam.application.auth_service import ClientAuthService
from app.modules.client_iam.application.errors import ClientAuthError
from app.modules.client_iam.infrastructure.security.refresh_tokens import RefreshTokenService

NOW = datetime.now(UTC)
ORIGIN = "http://localhost:5174"
_RAW_REFRESH_TOKENS: dict[UUID, str] = {}


class FakePasswordHasher:
    def hash(self, plain_password: str) -> str:
        return f"hashed:{plain_password}"

    def verify(self, plain_password: str, hashed_password: str) -> bool:
        return hashed_password == f"hashed:{plain_password}"


class FakeAuditWriter:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.events = []

    async def write(self, event):
        if self.fail:
            raise RuntimeError("audit unavailable")
        self.events.append(event)
        return object()


class FakeUnitOfWork:
    def __init__(self) -> None:
        self.commits = 0
        self.rollbacks = 0
        self.fail_commit = False

    async def commit(self) -> None:
        if self.fail_commit:
            raise RuntimeError("commit failed")
        self.commits += 1

    async def rollback(self) -> None:
        self.rollbacks += 1


def _identity(
    *,
    password: str = "StrongPass1",
    account_status: str = "active",
    user_status: str = "active",
    auth_status: str = "active",
    attempts: int = 0,
    locked_until: datetime | None = None,
) -> ClientAuthIdentity:
    return ClientAuthIdentity(
        user_id=uuid4(),
        client_account_id=uuid4(),
        email="client@example.test",
        email_normalized="client@example.test",
        role_code="client_admin",
        user_status=user_status,
        account_status=account_status,
        failed_login_attempts=attempts,
        locked_until=locked_until,
        password_hash=f"hashed:{password}" if password else None,
        auth_status=auth_status,
    )


def _session(
    identity: ClientAuthIdentity,
    *,
    expires_at: datetime | None = None,
    idle_expires_at: datetime | None = None,
    revoked_at: datetime | None = None,
) -> ClientAuthSession:
    token_service = OpaqueTokenService()
    session_id = uuid4()
    refresh = RefreshTokenService(
        Settings(cookie_secure=False),
        opaque_tokens=token_service,
    ).issue(contour=PortalContour.CLIENT_PANEL, session_id=session_id)
    session = ClientAuthSession(
        id=session_id,
        subject_id=identity.user_id,
        refresh_token_hash=refresh.token_hash,
        csrf_token_hash=token_service.hash("csrf-token"),
        token_version=1,
        created_at=NOW,
        last_seen_at=NOW,
        expires_at=expires_at or NOW + timedelta(days=1),
        idle_expires_at=idle_expires_at or expires_at or NOW + timedelta(hours=1),
        revoked_at=revoked_at,
    )
    _RAW_REFRESH_TOKENS[session.id] = refresh.raw
    return session


def _raw_refresh(session: ClientAuthSession) -> str:
    return _RAW_REFRESH_TOKENS[session.id]


class FakeClientAuthRepository:
    def __init__(self, identity: ClientAuthIdentity | None = None) -> None:
        self.identity = identity
        self.sessions: dict[UUID, ClientAuthSession] = {}
        self.cas_succeeds = True
        self.reuse_marked = False
        self.reset_requests: list[dict] = []
        self.token = None
        self.existing_token = None
        self.identity_error = False

    async def get_identity_by_email_for_update(self, email_normalized):
        if self.identity and self.identity.email_normalized == email_normalized:
            return self.identity
        return None

    async def get_identity_by_user_id(self, user_id, *, for_update=False):
        if self.identity_error:
            raise RuntimeError("identity invariant")
        if self.identity and self.identity.user_id == user_id:
            return self.identity
        return None

    async def set_login_protection(self, **kwargs):
        assert self.identity and kwargs["user_id"] == self.identity.user_id
        self.identity = replace(
            self.identity,
            failed_login_attempts=kwargs["failed_login_attempts"],
            locked_until=kwargs["locked_until"],
        )
        return self.identity

    async def create_session(self, **kwargs):
        assert kwargs["contour"] == PortalContour.CLIENT_PANEL
        assert self.identity
        created = ClientAuthSession(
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
        self.sessions[created.id] = created
        return created

    async def get_session(self, session_id):
        return self.sessions.get(session_id)

    async def list_sessions(self, *, subject_id, now):
        return [
            session
            for session in self.sessions.values()
            if session.subject_id == subject_id
            and session.revoked_at is None
            and session.expires_at > now
            and (session.idle_expires_at or session.expires_at) > now
        ]

    async def rotate_session_if_current(self, **kwargs):
        if not self.cas_succeeds:
            return None
        session = self.sessions[kwargs["session_id"]]
        if (
            session.refresh_token_hash != kwargs["expected_refresh_token_hash"]
            or session.token_version != kwargs["expected_token_version"]
        ):
            return None
        rotated = replace(
            session,
            refresh_token_hash=kwargs["new_refresh_token_hash"],
            csrf_token_hash=kwargs["new_csrf_token_hash"],
            token_version=session.token_version + 1,
            expires_at=kwargs["expires_at"],
            idle_expires_at=kwargs["idle_expires_at"],
            last_seen_at=kwargs["now"],
            rotated_at=kwargs["now"],
        )
        self.sessions[session.id] = rotated
        return rotated

    async def revoke_session(self, *, session_id, subject_id, now, reason):
        session = self.sessions.get(session_id)
        if not session or session.subject_id != subject_id or session.revoked_at:
            return 0
        self.sessions[session_id] = replace(
            session,
            revoked_at=now,
            revocation_reason=reason.value,
        )
        return 1

    async def revoke_subject_sessions(self, *, subject_id, now, reason):
        count = 0
        for session_id, session in list(self.sessions.items()):
            if session.subject_id == subject_id and session.revoked_at is None:
                self.sessions[session_id] = replace(
                    session,
                    revoked_at=now,
                    revocation_reason=reason.value,
                )
                count += 1
        return count

    async def mark_session_reuse(self, *, contour, session_id, now, reason):
        assert contour == PortalContour.CLIENT_PANEL
        self.reuse_marked = True
        session = self.sessions[session_id]
        self.sessions[session_id] = replace(
            session,
            revoked_at=now,
            revocation_reason=reason.value,
            reuse_detected_at=now,
        )

    async def create_password_reset_request(self, **kwargs):
        self.reset_requests.append(kwargs)
        return self.identity is not None

    async def claim_password_token(self, **kwargs):
        return self.token

    async def get_password_token(self, token_hash, *, for_update=False):
        del for_update
        return self.existing_token

    async def replace_password(self, *, user_id, password_hash, now):
        assert self.identity and user_id == self.identity.user_id
        self.identity = replace(
            self.identity,
            password_hash=password_hash,
            auth_status="active",
            failed_login_attempts=0,
            locked_until=None,
        )
        return self.identity


def _service(
    repository: FakeClientAuthRepository,
    *,
    audit: FakeAuditWriter | None = None,
    uow: FakeUnitOfWork | None = None,
    settings: Settings | None = None,
) -> tuple[ClientAuthService, FakeAuditWriter, FakeUnitOfWork]:
    audit = audit or FakeAuditWriter()
    uow = uow or FakeUnitOfWork()
    service = ClientAuthService(
        settings=settings
        or Settings(
            cookie_secure=False,
            client_login_max_failed_attempts=3,
            client_login_lock_seconds=60,
        ),
        repository=repository,
        unit_of_work=uow,
        audit_writer=audit,
        password_hasher=FakePasswordHasher(),
        clock=lambda: NOW,
    )
    return service, audit, uow


async def _login(service: ClientAuthService, **overrides):
    values = {
        "email": "client@example.test",
        "password": "StrongPass1",
        "origin": ORIGIN,
        "referer": None,
        "user_agent": "test-agent",
        "ip_address": "127.0.0.1",
    }
    values.update(overrides)
    return await service.login(**values)


@pytest.mark.asyncio
async def test_login_success_resets_protection_issues_client_session_and_safe_audit() -> None:
    identity = _identity(attempts=2, locked_until=NOW - timedelta(seconds=1))
    repo = FakeClientAuthRepository(identity)
    service, audit, uow = _service(repo)

    issued = await _login(service)

    assert issued.identity.failed_login_attempts == 0
    assert issued.identity.locked_until is None
    assert issued.session.subject_id == identity.user_id
    assert service.access_tokens.decode(
        issued.access_token,
        expected_contour=PortalContour.CLIENT_PANEL,
    ).subject_id == identity.user_id
    assert uow.commits == 1
    assert audit.events[0].event_type == "client.auth.login_succeeded"
    assert audit.events[0].metadata == {
        "client_account_id": str(identity.client_account_id),
        "client_user_id": str(identity.user_id),
    }
    assert "StrongPass1" not in repr(audit.events[0])


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("identity", "password"),
    [
        (None, "wrong"),
        (_identity(), "wrong"),
        (_identity(account_status="blocked"), "wrong"),
        (_identity(user_status="archived", auth_status="inactive"), "wrong"),
    ],
)
async def test_login_wrong_or_unknown_identity_is_generic(
    identity: ClientAuthIdentity | None,
    password: str,
) -> None:
    repo = FakeClientAuthRepository(identity)
    service, audit, uow = _service(repo)

    with pytest.raises(ClientAuthError) as exc_info:
        await _login(service, password=password)

    assert exc_info.value.code == "invalid_credentials"
    assert uow.commits == 1
    assert audit.events[0].event_type == "client.auth.login_failed"
    if identity is None or identity.account_status != "active" or identity.user_status != "active":
        assert audit.events[0].subject_id is None


@pytest.mark.asyncio
async def test_login_threshold_lock_expiry_and_locked_retry() -> None:
    identity = _identity(attempts=2)
    repo = FakeClientAuthRepository(identity)
    service, audit, _ = _service(repo)

    with pytest.raises(ClientAuthError) as threshold:
        await _login(service, password="wrong")
    assert threshold.value.code == "invalid_credentials"
    assert repo.identity and repo.identity.failed_login_attempts == 3
    assert repo.identity.locked_until == NOW + timedelta(seconds=60)
    assert audit.events[-1].event_type == "client.auth.login_locked"

    with pytest.raises(ClientAuthError) as still_locked:
        await _login(service, password="StrongPass1")
    assert still_locked.value.code == "client_login_temporarily_locked"

    with pytest.raises(ClientAuthError) as wrong_while_locked:
        await _login(service, password="wrong")
    assert wrong_while_locked.value.code == "invalid_credentials"

    repo.identity = replace(repo.identity, locked_until=NOW - timedelta(seconds=1))
    with pytest.raises(ClientAuthError) as after_expiry:
        await _login(service, password="wrong")
    assert after_expiry.value.code == "invalid_credentials"
    assert repo.identity.failed_login_attempts == 1


@pytest.mark.asyncio
async def test_known_and_unknown_wrong_password_sequences_are_indistinguishable() -> None:
    known, _, _ = _service(FakeClientAuthRepository(_identity()))
    unknown, _, _ = _service(FakeClientAuthRepository(None))

    async def failure_codes(service: ClientAuthService) -> list[str]:
        result = []
        for _ in range(5):
            with pytest.raises(ClientAuthError) as exc_info:
                await _login(service, password="wrong")
            result.append(exc_info.value.code)
        return result

    assert await failure_codes(known) == await failure_codes(unknown) == [
        "invalid_credentials"
    ] * 5


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("identity", "code"),
    [
        (_identity(account_status="blocked", auth_status="inactive"), "client_account_inactive"),
        (_identity(user_status="archived", auth_status="inactive"), "client_user_inactive"),
        (_identity(auth_status="inactive"), "invalid_credentials"),
    ],
)
async def test_login_correct_password_rejects_inactive_or_inconsistent_identity(
    identity: ClientAuthIdentity,
    code: str,
) -> None:
    service, _, _ = _service(FakeClientAuthRepository(identity))

    with pytest.raises(ClientAuthError) as exc_info:
        await _login(service)

    assert exc_info.value.code == code


@pytest.mark.asyncio
@pytest.mark.parametrize("origin", [None, "http://localhost:5173", "https://evil.test"])
async def test_public_login_rejects_missing_admin_or_foreign_origin(origin: str | None) -> None:
    service, _, uow = _service(FakeClientAuthRepository(_identity()))

    with pytest.raises(ClientAuthError) as exc_info:
        await _login(service, origin=origin)

    assert exc_info.value.code == "client_public_origin_forbidden"
    assert uow.commits == 0


@pytest.mark.asyncio
async def test_login_audit_and_commit_failures_rollback_without_success() -> None:
    for audit, fail_commit in ((FakeAuditWriter(fail=True), False), (FakeAuditWriter(), True)):
        repo = FakeClientAuthRepository(_identity())
        uow = FakeUnitOfWork()
        uow.fail_commit = fail_commit
        service, _, _ = _service(repo, audit=audit, uow=uow)

        with pytest.raises(RuntimeError):
            await _login(service)

        assert uow.rollbacks == 1


def _principal(
    service: ClientAuthService,
    repo: FakeClientAuthRepository,
    identity: ClientAuthIdentity,
    session: ClientAuthSession,
) -> tuple[ClientPrincipal, str]:
    repo.sessions[session.id] = session
    token = service.access_tokens.issue(
        contour=PortalContour.CLIENT_PANEL,
        subject_id=identity.user_id,
        session_id=session.id,
        now=NOW,
    )
    return ClientPrincipal(identity=identity, session=session), token


@pytest.mark.asyncio
async def test_current_principal_is_client_contour_session_and_identity_scoped() -> None:
    identity = _identity()
    repo = FakeClientAuthRepository(identity)
    service, _, _ = _service(repo)
    session = _session(identity)
    principal, token = _principal(service, repo, identity, session)

    resolved = await service.current_principal(token)

    assert resolved == principal
    admin_token = AccessTokenService(service.settings).issue(
        contour=PortalContour.ADMIN_PANEL,
        subject_id=identity.user_id,
        session_id=session.id,
        now=NOW,
    )
    with pytest.raises(ClientAuthError) as opposite:
        await service.current_principal(admin_token)
    assert opposite.value.code == "client_access_token_invalid"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("token_mode", "expected"),
    [
        ("missing", "client_session_missing"),
        ("invalid", "client_access_token_invalid"),
        ("missing_session", "client_session_invalid"),
        ("expired", "client_session_expired"),
        ("idle_expired", "client_session_expired"),
        ("unmapped_identity", "client_session_invalid"),
        ("corrupt_identity", "client_session_invalid"),
        ("blocked_account", "client_account_inactive"),
        ("archived_user", "client_user_inactive"),
    ],
)
async def test_current_principal_stable_failure_matrix(token_mode: str, expected: str) -> None:
    identity = _identity()
    if token_mode == "blocked_account":
        identity = replace(identity, account_status="blocked", auth_status="inactive")
    if token_mode == "archived_user":
        identity = replace(identity, user_status="archived", auth_status="inactive")
    repo = FakeClientAuthRepository(identity)
    service, _, _ = _service(repo)
    session = _session(
        identity,
        expires_at=NOW - timedelta(seconds=1) if token_mode == "expired" else None,
        idle_expires_at=(
            NOW - timedelta(seconds=1)
            if token_mode == "idle_expired"
            else None
        ),
        revoked_at=(
            NOW
            if token_mode in {"blocked_account", "archived_user"}
            else None
        ),
    )
    _, token = _principal(service, repo, identity, session)
    if token_mode == "missing":
        token = None
    elif token_mode == "invalid":
        token = "invalid"
    elif token_mode == "missing_session":
        repo.sessions.clear()
    elif token_mode == "unmapped_identity":
        repo.identity = None
    elif token_mode == "corrupt_identity":
        repo.identity_error = True

    with pytest.raises(ClientAuthError) as exc_info:
        await service.current_principal(token)

    assert exc_info.value.code == expected


@pytest.mark.asyncio
async def test_refresh_rotates_client_session_and_audits() -> None:
    identity = _identity()
    repo = FakeClientAuthRepository(identity)
    service, audit, uow = _service(repo)
    session = _session(identity)
    repo.sessions[session.id] = session

    issued = await service.refresh(
        refresh_token=_raw_refresh(session),
        user_agent=None,
        ip_address=None,
    )

    assert issued.session.token_version == 2
    assert issued.session.expires_at == session.expires_at
    assert issued.session.idle_expires_at == NOW + timedelta(hours=1)
    assert issued.session.last_seen_at == NOW
    assert issued.refresh_token != _raw_refresh(session)
    assert audit.events[-1].event_type == "client.auth.session_refreshed"
    assert uow.commits == 1


@pytest.mark.asyncio
async def test_committed_old_refresh_replay_revokes_current_family() -> None:
    identity = _identity()
    repo = FakeClientAuthRepository(identity)
    service, audit, uow = _service(repo)
    session = _session(identity)
    old_refresh = _raw_refresh(session)
    repo.sessions[session.id] = session

    winner = await service.refresh(
        refresh_token=old_refresh,
        user_agent=None,
        ip_address=None,
    )

    with pytest.raises(ClientAuthError) as replay:
        await service.refresh(
            refresh_token=old_refresh,
            user_agent=None,
            ip_address=None,
        )

    assert replay.value.code == "client_refresh_reuse_detected"
    assert repo.sessions[winner.session.id].revoked_at == NOW
    assert repo.sessions[winner.session.id].reuse_detected_at == NOW
    assert audit.events[-1].event_type == "client.auth.session_revoked"
    assert uow.commits == 2


@pytest.mark.asyncio
async def test_tampered_or_wrong_contour_refresh_locator_cannot_revoke_session() -> None:
    identity = _identity()
    repo = FakeClientAuthRepository(identity)
    service, _, uow = _service(repo)
    session = _session(identity)
    repo.sessions[session.id] = session
    authentic = _raw_refresh(session)
    tampered = f"{authentic[:-1]}{'A' if authentic[-1] != 'A' else 'B'}"
    wrong_contour = service.refresh_tokens.issue(
        contour=PortalContour.ADMIN_PANEL,
        session_id=session.id,
    ).raw
    unknown_family = service.refresh_tokens.issue(
        contour=PortalContour.CLIENT_PANEL,
        session_id=uuid4(),
    ).raw

    for token in (
        tampered,
        wrong_contour,
        unknown_family,
        f"spcr1.client_panel.{session.id}.forged.invalid",
    ):
        with pytest.raises(ClientAuthError) as exc_info:
            await service.refresh(refresh_token=token, user_agent=None, ip_address=None)
        assert exc_info.value.code == "client_refresh_invalid"

    assert repo.sessions[session.id].revoked_at is None
    assert repo.sessions[session.id].reuse_detected_at is None
    assert repo.reuse_marked is False
    assert uow.commits == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("reuse_mode", ["precheck", "cas"])
async def test_refresh_reuse_or_cas_loser_revokes_fail_closed(reuse_mode: str) -> None:
    identity = _identity()
    repo = FakeClientAuthRepository(identity)
    service, audit, uow = _service(repo)
    session = _session(identity)
    if reuse_mode == "precheck":
        session = replace(session, revoked_at=NOW)
    else:
        repo.cas_succeeds = False
    repo.sessions[session.id] = session

    with pytest.raises(ClientAuthError) as exc_info:
        await service.refresh(
            refresh_token=_raw_refresh(session),
            user_agent=None,
            ip_address=None,
        )

    assert exc_info.value.code == "client_refresh_reuse_detected"
    assert repo.reuse_marked is True
    assert repo.sessions[session.id].revoked_at == NOW
    assert audit.events[-1].event_type == "client.auth.session_revoked"
    assert uow.commits == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("mode", "code"),
    [
        ("missing", "client_refresh_missing"),
        ("invalid", "client_refresh_invalid"),
        ("expired", "client_session_expired"),
        ("idle_expired", "client_session_expired"),
        ("unmapped", "client_refresh_invalid"),
        ("corrupt", "client_refresh_invalid"),
        ("blocked", "client_account_inactive"),
        ("archived", "client_user_inactive"),
    ],
)
async def test_refresh_stable_failure_matrix(mode: str, code: str) -> None:
    identity = _identity()
    if mode == "blocked":
        identity = replace(identity, account_status="blocked", auth_status="inactive")
    if mode == "archived":
        identity = replace(identity, user_status="archived", auth_status="inactive")
    repo = FakeClientAuthRepository(identity)
    service, _, _ = _service(repo)
    if mode not in {"missing", "invalid"}:
        session = _session(
            identity,
            expires_at=NOW - timedelta(seconds=1) if mode == "expired" else None,
            idle_expires_at=(
                NOW - timedelta(seconds=1) if mode == "idle_expired" else None
            ),
            revoked_at=NOW if mode in {"blocked", "archived"} else None,
        )
        repo.sessions[session.id] = session
        if mode == "unmapped":
            repo.identity = None
        elif mode == "corrupt":
            repo.identity_error = True
    token = None if mode == "missing" else "wrong"
    if mode not in {"missing", "invalid"}:
        token = _raw_refresh(session)

    with pytest.raises(ClientAuthError) as exc_info:
        await service.refresh(refresh_token=token, user_agent=None, ip_address=None)

    assert exc_info.value.code == code


@pytest.mark.asyncio
async def test_sessions_are_own_scoped_current_revoke_forbidden_and_logout_paths_audited() -> None:
    identity = _identity()
    repo = FakeClientAuthRepository(identity)
    service, audit, uow = _service(repo)
    current = _session(identity)
    other = _session(identity)
    foreign = replace(_session(identity), subject_id=uuid4())
    repo.sessions = {item.id: item for item in (current, other, foreign)}
    principal = ClientPrincipal(identity=identity, session=current)

    listed = await service.list_sessions(principal)
    assert {item.id for item in listed} == {current.id, other.id}

    with pytest.raises(ClientAuthError) as current_error:
        await service.revoke_session(principal, current.id)
    assert current_error.value.code == "client_current_session_revoke_forbidden"

    with pytest.raises(ClientAuthError) as foreign_error:
        await service.revoke_session(principal, foreign.id)
    assert foreign_error.value.code == "client_session_not_found"

    assert await service.revoke_session(principal, other.id) == 1
    assert repo.sessions[other.id].revocation_reason == "manual_revoke"
    assert audit.events[-1].event_type == "client.auth.session_revoked"
    await service.logout(principal)
    assert repo.sessions[current.id].revoked_at == NOW
    assert repo.sessions[current.id].revocation_reason == "logout"
    assert uow.commits == 2


@pytest.mark.asyncio
async def test_logout_all_scoping_and_audit_failure_rollback() -> None:
    identity = _identity()
    repo = FakeClientAuthRepository(identity)
    service, audit, _ = _service(repo)
    current = _session(identity)
    other = _session(identity)
    foreign = replace(_session(identity), subject_id=uuid4())
    repo.sessions = {item.id: item for item in (current, other, foreign)}
    principal = ClientPrincipal(identity=identity, session=current)

    assert await service.logout_all(principal) == 2
    assert repo.sessions[foreign.id].revoked_at is None
    assert {
        repo.sessions[current.id].revocation_reason,
        repo.sessions[other.id].revocation_reason,
    } == {"logout_all"}
    assert audit.events[-1].event_type == "client.auth.logout_all"

    failing_uow = FakeUnitOfWork()
    failing_service, _, _ = _service(
        repo,
        audit=FakeAuditWriter(fail=True),
        uow=failing_uow,
    )
    with pytest.raises(RuntimeError):
        await failing_service.logout_all(principal)
    assert failing_uow.rollbacks == 1
