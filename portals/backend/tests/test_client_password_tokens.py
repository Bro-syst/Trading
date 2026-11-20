from __future__ import annotations

import asyncio
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from alembic.config import Config
from sqlalchemy import select, text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from alembic import command
from app.infrastructure.audit.security_events import SecurityAuditEventWriter
from app.infrastructure.config.settings import Settings
from app.infrastructure.db.models.auth_session import AuthSessionModel
from app.infrastructure.db.models.email_outbox import EmailOutboxMessageModel
from app.infrastructure.db.models.security_audit_event import SecurityAuditEventModel
from app.infrastructure.db.uow import SQLAlchemyUnitOfWork
from app.infrastructure.security.contours import PortalContour
from app.infrastructure.security.opaque_tokens import GeneratedOpaqueToken, OpaqueTokenService
from app.infrastructure.security.password_hasher import ScryptPasswordHasher
from app.infrastructure.security.session_lifecycle import SessionRevocationReason
from app.modules.auth_hub.application.service import AuthHubTokenRecord
from app.modules.auth_hub.infrastructure.db.models import (
    AuthHubAccountModel,
    AuthHubPasswordSetupTokenModel,
)
from app.modules.client_iam.application.auth_dto import ClientAuthIdentity
from app.modules.client_iam.application.auth_service import ClientAuthService
from app.modules.client_iam.application.dto import (
    CreateClientAccountCommand,
    OperatorContext,
)
from app.modules.client_iam.application.errors import ClientAuthError
from app.modules.client_iam.application.service import ClientIAMService
from app.modules.client_iam.infrastructure.db.auth_repository import (
    SQLAlchemyClientAuthRepository,
)
from app.modules.client_iam.infrastructure.db.models import ClientUserModel
from app.modules.client_iam.infrastructure.db.repository import SQLAlchemyClientIAMRepository
from app.modules.client_iam.infrastructure.security.refresh_tokens import RefreshTokenService

NOW = datetime.now(UTC)
ORIGIN = "http://localhost:5174"
RAW_TOKEN = "opaque-client-password-token"
PROJECT_ROOT = Path(__file__).resolve().parents[1]


class PasswordHasher:
    def hash(self, plain_password: str) -> str:
        return f"hashed:{plain_password}"

    def verify(self, plain_password: str, hashed_password: str) -> bool:
        return hashed_password == f"hashed:{plain_password}"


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
        self.fail = fail
        self.events = []

    async def write(self, event):
        if self.fail:
            raise RuntimeError("audit failed")
        self.events.append(event)
        return object()


def _identity(
    *,
    account_status: str = "active",
    user_status: str = "active",
    auth_status: str = "active",
) -> ClientAuthIdentity:
    return ClientAuthIdentity(
        user_id=uuid4(),
        client_account_id=uuid4(),
        email="client@example.test",
        email_normalized="client@example.test",
        role_code="client_admin",
        user_status=user_status,
        account_status=account_status,
        failed_login_attempts=2,
        locked_until=NOW + timedelta(minutes=1),
        password_hash="hashed:OldPassword1",
        auth_status=auth_status,
    )


def _token_record(
    identity: ClientAuthIdentity,
    *,
    contour: PortalContour = PortalContour.CLIENT_PANEL,
    expires_at: datetime | None = None,
    consumed_at: datetime | None = None,
    purpose: str | None = None,
) -> AuthHubTokenRecord:
    service = OpaqueTokenService()
    return AuthHubTokenRecord(
        id=uuid4(),
        token_hash=service.hash(RAW_TOKEN),
        contour=contour,
        subject_id=identity.user_id,
        email=identity.email,
        expires_at=expires_at or NOW + timedelta(minutes=5),
        consumed_at=consumed_at,
        purpose=purpose or ("setup" if identity.auth_status == "pending_setup" else "reset"),
    )


class PasswordRepository:
    def __init__(
        self,
        identity: ClientAuthIdentity | None,
        token: AuthHubTokenRecord | None,
    ) -> None:
        self.identity = identity
        self.token = token
        self.claim_lock = asyncio.Lock()
        self.claimed = False
        self.reset_requests: list[dict] = []
        self.revoked_sessions = 4
        self.password_replaced = False
        self.fail_reset_request = False

    async def claim_password_token(self, *, token_hash, purpose, now):
        async with self.claim_lock:
            if (
                self.token is None
                or self.token.token_hash != token_hash
                or self.token.contour != PortalContour.CLIENT_PANEL
                or self.token.purpose != purpose
                or self.token.expires_at <= now
                or self.token.consumed_at is not None
                or self.claimed
            ):
                return None
            self.claimed = True
            self.token = replace(self.token, consumed_at=now)
            return self.token

    async def get_password_token(self, token_hash, *, for_update=False):
        del for_update
        return self.token if self.token and self.token.token_hash == token_hash else None

    async def get_identity_by_user_id(self, user_id, *, for_update=False):
        if self.identity and self.identity.user_id == user_id:
            return self.identity
        return None

    async def replace_password(self, *, user_id, password_hash, now):
        assert self.identity and self.identity.user_id == user_id
        self.password_replaced = True
        self.identity = replace(
            self.identity,
            password_hash=password_hash,
            auth_status="active",
            failed_login_attempts=0,
            locked_until=None,
        )
        return self.identity

    async def revoke_subject_sessions(self, *, subject_id, now, reason):
        assert self.identity and subject_id == self.identity.user_id
        return self.revoked_sessions

    async def create_password_reset_request(self, **kwargs):
        if self.fail_reset_request:
            raise RuntimeError("reset persistence failed")
        self.reset_requests.append(kwargs)
        return self.identity is not None


def _service(
    repository: PasswordRepository,
    *,
    audit: AuditWriter | None = None,
    uow: UnitOfWork | None = None,
) -> tuple[ClientAuthService, AuditWriter, UnitOfWork]:
    audit = audit or AuditWriter()
    uow = uow or UnitOfWork()
    return (
        ClientAuthService(
            settings=Settings(cookie_secure=False),
            repository=repository,  # type: ignore[arg-type]
            unit_of_work=uow,
            audit_writer=audit,
            password_hasher=PasswordHasher(),
            clock=lambda: NOW,
        ),
        audit,
        uow,
    )


@pytest.mark.asyncio
async def test_setup_confirm_atomically_consumes_token_replaces_password_and_audits() -> None:
    identity = _identity(auth_status="pending_setup")
    repo = PasswordRepository(identity, _token_record(identity))
    service, audit, uow = _service(repo)

    await service.confirm_password_setup(
        token=RAW_TOKEN,
        new_password="NewPassword1",
        origin=ORIGIN,
        referer=None,
    )

    assert repo.claimed is True
    assert repo.identity and repo.identity.password_hash == "hashed:NewPassword1"
    assert repo.identity.failed_login_attempts == 0
    assert repo.identity.locked_until is None
    assert uow.commits == 1
    assert audit.events[0].event_type == "client.auth.password_setup_completed"
    assert audit.events[0].metadata["revoked_sessions"] == 0
    assert RAW_TOKEN not in repr(audit.events[0])
    assert "NewPassword1" not in repr(audit.events[0])


@pytest.mark.asyncio
async def test_reset_confirm_revokes_all_sessions_and_audits_only_safe_counts_and_ids() -> None:
    identity = _identity()
    repo = PasswordRepository(identity, _token_record(identity))
    service, audit, _ = _service(repo)

    revoked = await service.confirm_password_reset(
        token=RAW_TOKEN,
        new_password="NewPassword2",
        origin=ORIGIN,
        referer=None,
    )

    assert revoked == 4
    assert audit.events[0].event_type == "client.auth.password_reset_completed"
    assert audit.events[0].metadata == {
        "revoked_sessions": 4,
        "client_account_id": str(identity.client_account_id),
        "client_user_id": str(identity.user_id),
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("identity", "endpoint"),
    [
        (_identity(auth_status="active"), "setup"),
        (_identity(auth_status="pending_setup"), "reset"),
    ],
)
async def test_password_token_cross_endpoint_substitution_is_rejected_before_mutation(
    identity: ClientAuthIdentity,
    endpoint: str,
) -> None:
    repo = PasswordRepository(identity, _token_record(identity))
    service, audit, uow = _service(repo)

    with pytest.raises(ClientAuthError) as exc_info:
        if endpoint == "setup":
            await service.confirm_password_setup(
                token=RAW_TOKEN,
                new_password="NewPassword1",
                origin=ORIGIN,
                referer=None,
            )
        else:
            await service.confirm_password_reset(
                token=RAW_TOKEN,
                new_password="NewPassword1",
                origin=ORIGIN,
                referer=None,
            )

    assert exc_info.value.code == "client_password_token_invalid"
    assert repo.claimed is False
    assert repo.password_replaced is False
    assert audit.events == []
    assert uow.commits == 0
    assert uow.rollbacks == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("record_factory", "code"),
    [
        (lambda identity: None, "client_password_token_invalid"),
        (
            lambda identity: _token_record(
                identity,
                contour=PortalContour.ADMIN_PANEL,
            ),
            "client_password_token_invalid",
        ),
        (
            lambda identity: _token_record(
                identity,
                expires_at=NOW - timedelta(seconds=1),
            ),
            "client_password_token_expired",
        ),
        (
            lambda identity: _token_record(identity, consumed_at=NOW),
            "client_password_token_already_consumed",
        ),
    ],
)
async def test_password_token_stable_error_matrix(record_factory, code: str) -> None:
    identity = _identity()
    repo = PasswordRepository(identity, record_factory(identity))
    service, _, uow = _service(repo)

    with pytest.raises(ClientAuthError) as exc_info:
        await service.confirm_password_reset(
            token=RAW_TOKEN,
            new_password="NewPassword2",
            origin=ORIGIN,
            referer=None,
        )

    assert exc_info.value.code == code
    assert uow.rollbacks == 1
    assert repo.password_replaced is False


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("identity", "code"),
    [
        (None, "client_password_token_invalid"),
        (_identity(account_status="blocked"), "client_account_inactive"),
        (_identity(user_status="archived"), "client_user_inactive"),
        (_identity(auth_status="inactive"), "client_password_token_invalid"),
    ],
)
async def test_password_confirm_rejects_missing_or_inactive_identity(
    identity: ClientAuthIdentity | None,
    code: str,
) -> None:
    token_identity = identity or _identity()
    repo = PasswordRepository(
        identity,
        _token_record(token_identity, purpose="setup"),
    )
    service, _, _ = _service(repo)

    with pytest.raises(ClientAuthError) as exc_info:
        await service.confirm_password_setup(
            token=RAW_TOKEN,
            new_password="NewPassword1",
            origin=ORIGIN,
            referer=None,
        )

    assert exc_info.value.code == code


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "password",
    [
        "short",
        "alllowercase1",
        "ALLUPPERCASE1",
        "NoDigitsHere",
        "StrongPass1\n",
        "x" * 257,
    ],
)
async def test_password_policy_fails_before_token_consume(password: str) -> None:
    identity = _identity()
    repo = PasswordRepository(identity, _token_record(identity))
    service, _, _ = _service(repo)

    with pytest.raises(ClientAuthError) as exc_info:
        await service.confirm_password_reset(
            token=RAW_TOKEN,
            new_password=password,
            origin=ORIGIN,
            referer=None,
        )

    assert exc_info.value.code == "password_policy_failed"
    assert repo.claimed is False


@pytest.mark.asyncio
async def test_concurrent_token_consume_has_one_success_and_one_consumed_error() -> None:
    identity = _identity(auth_status="pending_setup")
    repo = PasswordRepository(identity, _token_record(identity))
    first, _, _ = _service(repo)
    second, _, _ = _service(repo)

    async def confirm(service: ClientAuthService):
        try:
            await service.confirm_password_setup(
                token=RAW_TOKEN,
                new_password="NewPassword1",
                origin=ORIGIN,
                referer=None,
            )
            return "success"
        except ClientAuthError as exc:
            return exc.code

    results = await asyncio.gather(confirm(first), confirm(second))

    assert sorted(results) == ["client_password_token_already_consumed", "success"]


@pytest.mark.asyncio
async def test_reset_request_is_anti_enumeration_safe_and_never_returns_raw_token() -> None:
    known_identity = _identity()
    known_repo = PasswordRepository(known_identity, None)
    unknown_repo = PasswordRepository(None, None)
    known_service, _, known_uow = _service(known_repo)
    unknown_service, _, unknown_uow = _service(unknown_repo)

    known_result = await known_service.request_password_reset(
        email="client@example.test",
        origin=ORIGIN,
        referer=None,
    )
    unknown_result = await unknown_service.request_password_reset(
        email="unknown@example.test",
        origin=ORIGIN,
        referer=None,
    )

    assert known_result is None and unknown_result is None
    assert known_uow.commits == unknown_uow.commits == 1
    assert len(known_repo.reset_requests) == len(unknown_repo.reset_requests) == 1
    for request in known_repo.reset_requests + unknown_repo.reset_requests:
        assert "token_hash" in request
        assert RAW_TOKEN not in repr(request)


@pytest.mark.asyncio
async def test_password_public_origin_audit_and_reset_persistence_failures_rollback() -> None:
    identity = _identity()
    repo = PasswordRepository(identity, _token_record(identity))
    uow = UnitOfWork()
    service, _, _ = _service(repo, audit=AuditWriter(fail=True), uow=uow)

    with pytest.raises(RuntimeError):
        await service.confirm_password_reset(
            token=RAW_TOKEN,
            new_password="NewPassword2",
            origin=ORIGIN,
            referer=None,
        )
    assert uow.rollbacks == 1

    fresh_repo = PasswordRepository(identity, None)
    fresh_repo.fail_reset_request = True
    reset_uow = UnitOfWork()
    reset_service, _, _ = _service(fresh_repo, uow=reset_uow)
    with pytest.raises(RuntimeError):
        await reset_service.request_password_reset(
            email=identity.email,
            origin=ORIGIN,
            referer=None,
        )
    assert reset_uow.rollbacks == 1

    with pytest.raises(ClientAuthError) as origin_error:
        await reset_service.request_password_reset(
            email=identity.email,
            origin="http://localhost:5173",
            referer=None,
        )
    assert origin_error.value.code == "client_public_origin_forbidden"


@pytest.fixture
def client_auth_database_url(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    source_url = make_url(Settings().database_url)
    database_name = f"otc_cpf_s4_{uuid4().hex}"
    maintenance_url = source_url.set(database="postgres")
    asyncio.run(_create_database(maintenance_url, database_name))
    database_url = source_url.set(database=database_name).render_as_string(
        hide_password=False
    )
    monkeypatch.setenv("OTC_DATABASE_URL", database_url)
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    command.upgrade(config, "0015_session_lifecycle")
    try:
        yield database_url
    finally:
        asyncio.run(_drop_database(maintenance_url, database_name))


async def _create_database(maintenance_url: URL, database_name: str) -> None:
    assert database_name.startswith("otc_cpf_s4_")
    engine = create_async_engine(maintenance_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            connection = await connection.execution_options(isolation_level="AUTOCOMMIT")
            await connection.execute(text(f'CREATE DATABASE "{database_name}"'))
    finally:
        await engine.dispose()


async def _drop_database(maintenance_url: URL, database_name: str) -> None:
    assert database_name.startswith("otc_cpf_s4_")
    engine = create_async_engine(maintenance_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            connection = await connection.execution_options(isolation_level="AUTOCOMMIT")
            await connection.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    "WHERE datname = :database_name AND pid <> pg_backend_pid()"
                ),
                {"database_name": database_name},
            )
            await connection.execute(text(f'DROP DATABASE "{database_name}"'))
    finally:
        await engine.dispose()


class _FailingAuditWriter:
    async def write(self, event):
        raise RuntimeError("audit failed")


class _FixedOpaqueTokenService(OpaqueTokenService):
    def __init__(self, raw: str) -> None:
        super().__init__()
        self.raw = raw

    def generate(self) -> GeneratedOpaqueToken:
        return GeneratedOpaqueToken(raw=self.raw, token_hash=self.hash(self.raw))


class _RefreshBarrier:
    def __init__(self, parties: int) -> None:
        self.parties = parties
        self.arrived = 0
        self.lock = asyncio.Lock()
        self.ready = asyncio.Event()

    async def wait(self) -> None:
        async with self.lock:
            self.arrived += 1
            if self.arrived == self.parties:
                self.ready.set()
        await self.ready.wait()


class _BarrierClientAuthRepository(SQLAlchemyClientAuthRepository):
    def __init__(self, session: AsyncSession, barrier: _RefreshBarrier) -> None:
        super().__init__(session)
        self.barrier = barrier

    async def get_session(self, session_id):
        session = await super().get_session(session_id)
        await self.barrier.wait()
        return session


def test_real_postgres_lockout_refresh_tokens_redaction_and_rollback(
    client_auth_database_url: str,
) -> None:
    asyncio.run(_assert_real_postgres_s4(client_auth_database_url))


def test_real_postgres_lifecycle_transitions_keep_frozen_inactive_errors(
    client_auth_database_url: str,
) -> None:
    asyncio.run(_assert_real_postgres_lifecycle_errors(client_auth_database_url))


async def _assert_real_postgres_lifecycle_errors(database_url: str) -> None:
    engine = create_async_engine(database_url, poolclass=NullPool)
    session_factory = async_sessionmaker(
        engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )
    settings = Settings(database_url=database_url, cookie_secure=False)
    context = OperatorContext(env="test", correlation_id="s4-lifecycle")

    async def create_and_login(email: str):
        async with session_factory() as session:
            bootstrap = await ClientIAMService(
                repository=SQLAlchemyClientIAMRepository(session),
                unit_of_work=SQLAlchemyUnitOfWork(session),
                audit_writer=SecurityAuditEventWriter(session),
            ).create_account(
                CreateClientAccountCommand(
                    email=email,
                    password="StrongPass1",
                    context=context,
                )
            )
        async with session_factory() as session:
            issued = await ClientAuthService(
                settings=settings,
                repository=SQLAlchemyClientAuthRepository(session),
                unit_of_work=SQLAlchemyUnitOfWork(session),
                audit_writer=SecurityAuditEventWriter(session),
            ).login(
                email=email,
                password="StrongPass1",
                origin=ORIGIN,
                referer=None,
                user_agent=None,
                ip_address=None,
            )
        return bootstrap, issued

    async def assert_current_and_refresh_fail(issued, expected_code: str) -> None:
        async with session_factory() as session:
            service = ClientAuthService(
                settings=settings,
                repository=SQLAlchemyClientAuthRepository(session),
                unit_of_work=SQLAlchemyUnitOfWork(session),
                audit_writer=SecurityAuditEventWriter(session),
            )
            with pytest.raises(ClientAuthError) as current_error:
                await service.current_principal(issued.access_token)
            assert current_error.value.code == expected_code
        async with session_factory() as session:
            service = ClientAuthService(
                settings=settings,
                repository=SQLAlchemyClientAuthRepository(session),
                unit_of_work=SQLAlchemyUnitOfWork(session),
                audit_writer=SecurityAuditEventWriter(session),
            )
            with pytest.raises(ClientAuthError) as refresh_error:
                await service.refresh(
                    refresh_token=issued.refresh_token,
                    user_agent=None,
                    ip_address=None,
                )
            assert refresh_error.value.code == expected_code

    try:
        blocked, blocked_issued = await create_and_login("blocked@example.test")
        async with session_factory() as session:
            result = await ClientIAMService(
                repository=SQLAlchemyClientIAMRepository(session),
                unit_of_work=SQLAlchemyUnitOfWork(session),
                audit_writer=SecurityAuditEventWriter(session),
            ).transition_account(
                account_id=blocked.account.id,
                action="block",
                context=context,
            )
            assert result.revoked_sessions == 1
        await assert_current_and_refresh_fail(blocked_issued, "client_account_inactive")

        archived, archived_issued = await create_and_login("archived@example.test")
        async with session_factory() as session:
            result = await ClientIAMService(
                repository=SQLAlchemyClientIAMRepository(session),
                unit_of_work=SQLAlchemyUnitOfWork(session),
                audit_writer=SecurityAuditEventWriter(session),
            ).transition_user(
                user_id=archived.first_user.id,
                action="archive",
                context=context,
            )
            assert result.revoked_sessions == 1
        await assert_current_and_refresh_fail(archived_issued, "client_user_inactive")
    finally:
        await engine.dispose()


async def _assert_real_postgres_s4(database_url: str) -> None:
    engine = create_async_engine(database_url, poolclass=NullPool)
    session_factory = async_sessionmaker(
        engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )
    settings = Settings(
        database_url=database_url,
        cookie_secure=False,
        client_login_max_failed_attempts=3,
        client_login_lock_seconds=60,
    )
    context = OperatorContext(env="test", correlation_id="s4-real-postgres")

    def service_for(
        session: AsyncSession,
        *,
        repository=None,
        audit_writer=None,
        token_service=None,
    ) -> ClientAuthService:
        return ClientAuthService(
            settings=settings,
            repository=repository or SQLAlchemyClientAuthRepository(session),
            unit_of_work=SQLAlchemyUnitOfWork(session),
            audit_writer=audit_writer or SecurityAuditEventWriter(session),
            token_service=token_service,
        )

    try:
        async with session_factory() as session:
            iam = ClientIAMService(
                repository=SQLAlchemyClientIAMRepository(session),
                unit_of_work=SQLAlchemyUnitOfWork(session),
                audit_writer=SecurityAuditEventWriter(session),
            )
            bootstrap = await iam.create_account(
                CreateClientAccountCommand(
                    email="shared@example.test",
                    password="StrongPass1",
                    context=context,
                )
            )
            session.add(
                AuthHubAccountModel(
                    email="shared@example.test",
                    email_normalized="shared@example.test",
                    contour=PortalContour.ADMIN_PANEL.value,
                    subject_id=uuid4(),
                    password_hash=ScryptPasswordHasher().hash("AdminPassword1"),
                    status="active",
                )
            )
            await session.commit()

        async def wrong_login() -> str:
            async with session_factory() as session:
                try:
                    await service_for(session).login(
                        email="shared@example.test",
                        password="wrong-password",
                        origin=ORIGIN,
                        referer=None,
                        user_agent=None,
                        ip_address=None,
                    )
                except ClientAuthError as exc:
                    return exc.code
                return "unexpected-success"

        lock_results = await asyncio.gather(wrong_login(), wrong_login(), wrong_login())
        assert lock_results == ["invalid_credentials"] * 3
        async with session_factory() as session:
            user = await session.get(ClientUserModel, bootstrap.first_user.id)
            assert user is not None
            assert user.failed_login_attempts == 3
            assert user.locked_until is not None
            user.locked_until = datetime.now(UTC) - timedelta(seconds=1)
            await session.commit()

        async with session_factory() as session:
            issued = await service_for(session).login(
                email="shared@example.test",
                password="StrongPass1",
                origin=ORIGIN,
                referer=None,
                user_agent="u" * 600,
                ip_address="1" * 80,
            )
            assert issued.identity.user_id == bootstrap.first_user.id
            principal = await service_for(session).current_principal(issued.access_token)
            assert principal.identity.client_account_id == bootstrap.account.id
            assert await service_for(session).list_sessions(principal)

        async with session_factory() as session:
            stored_session = await session.get(AuthSessionModel, issued.session.id)
            assert stored_session is not None
            assert stored_session.contour == PortalContour.CLIENT_PANEL.value
            assert len(stored_session.user_agent or "") == 512
            assert len(stored_session.ip_address or "") == 64
            user = await session.get(ClientUserModel, bootstrap.first_user.id)
            assert user is not None
            assert user.failed_login_attempts == 0
            assert user.locked_until is None
            events = (
                await session.scalars(
                    select(SecurityAuditEventModel).where(
                        SecurityAuditEventModel.event_type.like("client.auth.%")
                    )
                )
            ).all()
            serialized_events = repr(
                [(event.event_type, event.metadata_json) for event in events]
            )
            assert "StrongPass1" not in serialized_events
            assert issued.refresh_token not in serialized_events
            assert issued.csrf_token not in serialized_events

        tampered = f"{issued.refresh_token[:-1]}{'A' if issued.refresh_token[-1] != 'A' else 'B'}"
        wrong_contour = RefreshTokenService(settings).issue(
            contour=PortalContour.ADMIN_PANEL,
            session_id=issued.session.id,
        ).raw
        for invalid_refresh in (tampered, wrong_contour):
            async with session_factory() as session:
                with pytest.raises(ClientAuthError) as invalid_error:
                    await service_for(session).refresh(
                        refresh_token=invalid_refresh,
                        user_agent=None,
                        ip_address=None,
                    )
                assert invalid_error.value.code == "client_refresh_invalid"
            async with session_factory() as session:
                untouched = await session.get(AuthSessionModel, issued.session.id)
                assert untouched is not None
                assert untouched.revoked_at is None
                assert untouched.reuse_detected_at is None

        async with session_factory() as session:
            rotated = await service_for(session).refresh(
                refresh_token=issued.refresh_token,
                user_agent=None,
                ip_address=None,
            )
        async with session_factory() as session:
            with pytest.raises(ClientAuthError) as replay_error:
                await service_for(session).refresh(
                    refresh_token=issued.refresh_token,
                    user_agent=None,
                    ip_address=None,
                )
            assert replay_error.value.code == "client_refresh_reuse_detected"
        async with session_factory() as session:
            replayed = await session.get(AuthSessionModel, rotated.session.id)
            assert replayed is not None
            assert replayed.revoked_at is not None
            assert replayed.reuse_detected_at is not None

        async with session_factory() as session:
            race_issued = await service_for(session).login(
                email="shared@example.test",
                password="StrongPass1",
                origin=ORIGIN,
                referer=None,
                user_agent=None,
                ip_address=None,
            )

        barrier = _RefreshBarrier(2)

        async def rotate_once():
            async with session_factory() as session:
                try:
                    return await service_for(
                        session,
                        repository=_BarrierClientAuthRepository(session, barrier),
                    ).refresh(
                        refresh_token=race_issued.refresh_token,
                        user_agent=None,
                        ip_address=None,
                    )
                except ClientAuthError as exc:
                    return exc.code

        refresh_results = await asyncio.gather(rotate_once(), rotate_once())
        assert sum(result == "client_refresh_reuse_detected" for result in refresh_results) == 1
        assert sum(not isinstance(result, str) for result in refresh_results) == 1
        async with session_factory() as session:
            stored_session = await session.get(AuthSessionModel, race_issued.session.id)
            assert stored_session is not None
            assert stored_session.revoked_at is not None
            assert stored_session.reuse_detected_at is not None

        token_service = OpaqueTokenService()
        concurrent_raw = "concurrent-client-password-token"
        async with session_factory() as session:
            session.add(
                AuthHubPasswordSetupTokenModel(
                    purpose="reset",
                    token_hash=token_service.hash(concurrent_raw),
                    contour=PortalContour.CLIENT_PANEL.value,
                    subject_id=bootstrap.first_user.id,
                    email=bootstrap.first_user.email,
                    expires_at=datetime.now(UTC) + timedelta(minutes=5),
                )
            )
            await session.commit()

        async def consume_once():
            async with session_factory() as session:
                try:
                    await service_for(session).confirm_password_reset(
                        token=concurrent_raw,
                        new_password="ConcurrentPassword1",
                        origin=ORIGIN,
                        referer=None,
                    )
                    return "success"
                except ClientAuthError as exc:
                    return exc.code

        consume_results = await asyncio.gather(consume_once(), consume_once())
        assert sorted(consume_results) == [
            "client_password_token_already_consumed",
            "success",
        ]

        rollback_raw = "rollback-client-password-token"
        async with session_factory() as session:
            auth_account = await session.scalar(
                select(AuthHubAccountModel).where(
                    AuthHubAccountModel.contour == PortalContour.CLIENT_PANEL.value,
                    AuthHubAccountModel.subject_id == bootstrap.first_user.id,
                )
            )
            assert auth_account is not None
            password_before = auth_account.password_hash
            active_session = AuthSessionModel(
                contour=PortalContour.CLIENT_PANEL.value,
                subject_id=bootstrap.first_user.id,
                refresh_token_hash=token_service.hash("rollback-refresh"),
                csrf_token_hash=token_service.hash("rollback-csrf"),
                token_version=1,
                last_seen_at=datetime.now(UTC),
                expires_at=datetime.now(UTC) + timedelta(days=1),
                idle_expires_at=datetime.now(UTC) + timedelta(hours=1),
            )
            session.add(active_session)
            session.add(
                AuthHubPasswordSetupTokenModel(
                    purpose="reset",
                    token_hash=token_service.hash(rollback_raw),
                    contour=PortalContour.CLIENT_PANEL.value,
                    subject_id=bootstrap.first_user.id,
                    email=bootstrap.first_user.email,
                    expires_at=datetime.now(UTC) + timedelta(minutes=5),
                )
            )
            await session.commit()
            rollback_session_id = active_session.id

        async with session_factory() as session:
            with pytest.raises(RuntimeError, match="audit failed"):
                await service_for(
                    session,
                    audit_writer=_FailingAuditWriter(),
                ).confirm_password_reset(
                    token=rollback_raw,
                    new_password="MustRollback1",
                    origin=ORIGIN,
                    referer=None,
                )

        async with session_factory() as session:
            token = await session.scalar(
                select(AuthHubPasswordSetupTokenModel).where(
                    AuthHubPasswordSetupTokenModel.token_hash
                    == token_service.hash(rollback_raw)
                )
            )
            auth_account = await session.scalar(
                select(AuthHubAccountModel).where(
                    AuthHubAccountModel.contour == PortalContour.CLIENT_PANEL.value,
                    AuthHubAccountModel.subject_id == bootstrap.first_user.id,
                )
            )
            rolled_back_session = await session.get(AuthSessionModel, rollback_session_id)
            assert token is not None and token.consumed_at is None
            assert auth_account is not None and auth_account.password_hash == password_before
            assert rolled_back_session is not None and rolled_back_session.revoked_at is None

        async with session_factory() as session:
            repository = SQLAlchemyClientAuthRepository(session)
            before_tokens = len(
                (
                    await session.scalars(
                        select(AuthHubPasswordSetupTokenModel).where(
                            AuthHubPasswordSetupTokenModel.contour
                            == PortalContour.CLIENT_PANEL.value
                        )
                    )
                ).all()
            )
            service = service_for(session, repository=repository)
            assert (
                await service.request_password_reset(
                    email="unknown@example.test",
                    origin=ORIGIN,
                    referer=None,
                )
                is None
            )
            await service.request_password_reset(
                email="shared@example.test",
                origin=ORIGIN,
                referer=None,
            )
            after_tokens = len(
                (
                    await session.scalars(
                        select(AuthHubPasswordSetupTokenModel).where(
                            AuthHubPasswordSetupTokenModel.contour
                            == PortalContour.CLIENT_PANEL.value
                        )
                    )
                ).all()
            )
            outbox = (
                await session.scalars(
                    select(EmailOutboxMessageModel).where(
                        EmailOutboxMessageModel.template_key == "client_password_reset"
                    )
                )
            ).all()
            assert after_tokens == before_tokens + 1
            assert len(outbox) == 1
            assert set(outbox[0].template_context) == {"purpose"}
            assert "token" not in repr(outbox[0].template_context).lower()
            assert outbox[0].body_text is None
            assert outbox[0].password_token_id is not None
            assert outbox[0].contour == PortalContour.CLIENT_PANEL.value
            assert outbox[0].purpose == "reset"
            assert outbox[0].protected_capability is not None
            assert outbox[0].protected_capability.startswith("pd1:")
            assert outbox[0].next_attempt_at is not None

        substitution_raw = "real-reset-token-must-not-work-as-setup"
        async with session_factory() as session:
            auth_before = await session.scalar(
                select(AuthHubAccountModel).where(
                    AuthHubAccountModel.contour == PortalContour.CLIENT_PANEL.value,
                    AuthHubAccountModel.subject_id == bootstrap.first_user.id,
                )
            )
            assert auth_before is not None
            password_before_substitution = auth_before.password_hash
            sessions_before_substitution = {
                model.id: model.revoked_at
                for model in (
                    await session.scalars(
                        select(AuthSessionModel).where(
                            AuthSessionModel.contour == PortalContour.CLIENT_PANEL.value,
                            AuthSessionModel.subject_id == bootstrap.first_user.id,
                        )
                    )
                ).all()
            }
            setup_events_before = len(
                (
                    await session.scalars(
                        select(SecurityAuditEventModel).where(
                            SecurityAuditEventModel.event_type
                            == "client.auth.password_setup_completed"
                        )
                    )
                ).all()
            )
            await service_for(
                session,
                token_service=_FixedOpaqueTokenService(substitution_raw),
            ).request_password_reset(
                email="shared@example.test",
                origin=ORIGIN,
                referer=None,
            )

        async with session_factory() as session:
            with pytest.raises(ClientAuthError) as substitution_error:
                await service_for(session).confirm_password_setup(
                    token=substitution_raw,
                    new_password="MustNotReplace1",
                    origin=ORIGIN,
                    referer=None,
                )
            assert substitution_error.value.code == "client_password_token_invalid"

        async with session_factory() as session:
            token = await session.scalar(
                select(AuthHubPasswordSetupTokenModel).where(
                    AuthHubPasswordSetupTokenModel.token_hash
                    == token_service.hash(substitution_raw)
                )
            )
            auth_after = await session.scalar(
                select(AuthHubAccountModel).where(
                    AuthHubAccountModel.contour == PortalContour.CLIENT_PANEL.value,
                    AuthHubAccountModel.subject_id == bootstrap.first_user.id,
                )
            )
            sessions_after_substitution = {
                model.id: model.revoked_at
                for model in (
                    await session.scalars(
                        select(AuthSessionModel).where(
                            AuthSessionModel.contour == PortalContour.CLIENT_PANEL.value,
                            AuthSessionModel.subject_id == bootstrap.first_user.id,
                        )
                    )
                ).all()
            }
            setup_events_after = len(
                (
                    await session.scalars(
                        select(SecurityAuditEventModel).where(
                            SecurityAuditEventModel.event_type
                            == "client.auth.password_setup_completed"
                        )
                    )
                ).all()
            )
            assert token is not None and token.consumed_at is None
            assert auth_after is not None
            assert auth_after.password_hash == password_before_substitution
            assert sessions_after_substitution == sessions_before_substitution
            assert setup_events_after == setup_events_before

        async with session_factory() as session:
            admin_session = AuthSessionModel(
                contour=PortalContour.ADMIN_PANEL.value,
                subject_id=bootstrap.first_user.id,
                refresh_token_hash=token_service.hash("admin-refresh"),
                csrf_token_hash=token_service.hash("admin-csrf"),
                token_version=1,
                last_seen_at=datetime.now(UTC),
                expires_at=datetime.now(UTC) + timedelta(days=1),
                idle_expires_at=datetime.now(UTC) + timedelta(hours=1),
            )
            session.add(admin_session)
            await session.commit()
            repository = SQLAlchemyClientAuthRepository(session)
            assert await repository.get_session(admin_session.id) is None
            assert (
                await repository.revoke_session(
                    session_id=admin_session.id,
                    subject_id=bootstrap.first_user.id,
                    now=datetime.now(UTC),
                    reason=SessionRevocationReason.MANUAL_REVOKE,
                )
                == 0
            )
            await session.rollback()

        async with session_factory() as session:
            repository = SQLAlchemyClientAuthRepository(session)
            missing_id = uuid4()
            assert await repository.get_identity_by_user_id(missing_id) is None
            with pytest.raises(RuntimeError, match="identity invariant"):
                await repository.set_login_protection(
                    user_id=missing_id,
                    failed_login_attempts=1,
                    locked_until=None,
                    last_login_at=None,
                    now=datetime.now(UTC),
                )
            with pytest.raises(ValueError, match="Client contour"):
                await repository.create_session(
                    session_id=uuid4(),
                    contour=PortalContour.ADMIN_PANEL,
                    subject_id=missing_id,
                    refresh_token_hash=token_service.hash("wrong-contour-refresh"),
                    csrf_token_hash=token_service.hash("wrong-contour-csrf"),
                    user_agent=None,
                    ip_address=None,
                    now=datetime.now(UTC),
                    expires_at=datetime.now(UTC) + timedelta(minutes=5),
                    idle_expires_at=datetime.now(UTC) + timedelta(minutes=5),
                )
            assert (
                await repository.rotate_session_if_current(
                    contour=PortalContour.ADMIN_PANEL,
                    session_id=uuid4(),
                    expected_refresh_token_hash="x",
                    expected_token_version=1,
                    new_refresh_token_hash="y",
                    new_csrf_token_hash="z",
                    now=datetime.now(UTC),
                    expires_at=datetime.now(UTC) + timedelta(minutes=5),
                    idle_expires_at=datetime.now(UTC) + timedelta(minutes=5),
                )
                is None
            )
            await repository.mark_session_reuse(
                contour=PortalContour.ADMIN_PANEL,
                session_id=uuid4(),
                now=datetime.now(UTC),
                reason=SessionRevocationReason.REFRESH_REUSE,
            )
            with pytest.raises(RuntimeError, match="identity invariant"):
                await repository.replace_password(
                    user_id=missing_id,
                    password_hash="unused",
                    now=datetime.now(UTC),
                )
            await session.rollback()

        async with session_factory() as session:
            auth_account = await session.scalar(
                select(AuthHubAccountModel).where(
                    AuthHubAccountModel.contour == PortalContour.CLIENT_PANEL.value,
                    AuthHubAccountModel.subject_id == bootstrap.first_user.id,
                )
            )
            assert auth_account is not None
            auth_account.email = "mismatch@example.test"
            await session.flush()
            with pytest.raises(RuntimeError, match="identity invariant"):
                await SQLAlchemyClientAuthRepository(
                    session
                ).get_identity_by_user_id(bootstrap.first_user.id)
            await session.rollback()

        async with session_factory() as session:
            session.add(
                AuthHubAccountModel(
                    email="extra@example.test",
                    email_normalized="extra@example.test",
                    contour=PortalContour.CLIENT_PANEL.value,
                    subject_id=bootstrap.first_user.id,
                    password_hash="unused",
                    status="active",
                )
            )
            await session.flush()
            with pytest.raises(RuntimeError, match="identity invariant"):
                await SQLAlchemyClientAuthRepository(
                    session
                ).get_identity_by_user_id(bootstrap.first_user.id)
            await session.rollback()

        async with engine.connect() as connection:
            current_head = await connection.scalar(
                text("SELECT version_num FROM alembic_version")
            )
            assert current_head == "0015_session_lifecycle"
    finally:
        await engine.dispose()
