from __future__ import annotations

import asyncio
import inspect
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from alembic.config import Config
from sqlalchemy import delete, select, text, update
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from alembic import command
from app.infrastructure.audit.security_events import SecurityAuditEventWriter
from app.infrastructure.config.settings import Settings, get_settings
from app.infrastructure.db.models.auth_session import AuthSessionModel
from app.infrastructure.db.models.security_audit_event import SecurityAuditEventModel
from app.infrastructure.db.uow import SQLAlchemyUnitOfWork
from app.infrastructure.security.contours import PortalContour
from app.modules.auth_hub.infrastructure.db.models import AuthHubAccountModel
from app.modules.client_iam.application.dto import (
    AddClientUserCommand,
    CreateClientAccountCommand,
    OperatorContext,
    ReplaceClientPasswordCommand,
)
from app.modules.client_iam.application.errors import (
    ClientIAMError,
    ClientUserEmailConflict,
)
from app.modules.client_iam.application.service import ClientIAMService
from app.modules.client_iam.infrastructure.db.models import (
    ClientAccountModel,
    ClientUserModel,
)
from app.modules.client_iam.infrastructure.db.repository import (
    SQLAlchemyClientIAMRepository,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
CONTEXT = OperatorContext(env="test", correlation_id="postgres-scenario")


@pytest.fixture
def client_iam_database_url(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    source_url = make_url(Settings().database_url)
    database_name = f"otc_cpf_s3_{uuid4().hex}"
    maintenance_url = source_url.set(database="postgres")
    asyncio.run(_create_database(maintenance_url, database_name))
    database_url = source_url.set(database=database_name).render_as_string(
        hide_password=False
    )
    monkeypatch.setenv("OTC_DATABASE_URL", database_url)
    get_settings.cache_clear()
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    command.upgrade(config, "0015_session_lifecycle")
    try:
        yield database_url
    finally:
        get_settings.cache_clear()
        asyncio.run(_drop_database(maintenance_url, database_name))


async def _create_database(maintenance_url: URL, database_name: str) -> None:
    assert database_name.startswith("otc_cpf_s3_")
    engine = create_async_engine(maintenance_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            connection = await connection.execution_options(isolation_level="AUTOCOMMIT")
            await connection.execute(text(f'CREATE DATABASE "{database_name}"'))
    finally:
        await engine.dispose()


async def _drop_database(maintenance_url: URL, database_name: str) -> None:
    assert database_name.startswith("otc_cpf_s3_")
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


async def _rows(database_url: str, statement: str):
    engine = create_async_engine(database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            return (await connection.execute(text(statement))).mappings().all()
    finally:
        await engine.dispose()


def _service(session: AsyncSession, *, repository=None, audit_writer=None):
    return ClientIAMService(
        repository=repository or SQLAlchemyClientIAMRepository(session),
        unit_of_work=SQLAlchemyUnitOfWork(session),
        audit_writer=audit_writer or SecurityAuditEventWriter(session),
    )


def test_repository_source_is_commit_free_and_contour_scoped() -> None:
    source = inspect.getsource(SQLAlchemyClientIAMRepository)

    assert ".commit(" not in source
    assert ".rollback(" not in source
    assert source.count("PortalContour.CLIENT_PANEL.value") >= 6
    assert "AuthSessionModel.subject_id.in_(user_ids)" in source
    assert "ClientUserModel.client_account_id == account_id" in source


def test_real_postgres_constraints_cross_contour_and_on_delete_restrict(
    client_iam_database_url: str,
) -> None:
    asyncio.run(_assert_real_constraints(client_iam_database_url))


async def _assert_real_constraints(database_url: str) -> None:
    engine = create_async_engine(database_url, poolclass=NullPool)
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    try:
        async with session_factory() as session:
            service = _service(session)
            bootstrap = await service.create_account(
                CreateClientAccountCommand(
                    "shared@example.test",
                    "StrongPass1",
                    CONTEXT,
                )
            )
            client_auth = await _auth_account(session, bootstrap.first_user.id)
            assert client_auth.email == bootstrap.first_user.email
            assert client_auth.email_normalized == bootstrap.first_user.email_normalized
            assert client_auth.contour == PortalContour.CLIENT_PANEL.value
            assert client_auth.status == "active"
            session.add(
                AuthHubAccountModel(
                    email="shared@example.test",
                    email_normalized="shared@example.test",
                    contour=PortalContour.ADMIN_PANEL.value,
                    subject_id=uuid4(),
                    password_hash="admin-hash",
                    status="active",
                )
            )
            await session.commit()

            repository = SQLAlchemyClientIAMRepository(session)
            with pytest.raises(RuntimeError, match="already has an Auth Hub"):
                await repository.create_auth_account(
                    user=bootstrap.first_user,
                    password_hash="second-hash",
                    now=datetime.now(UTC),
                )
            with pytest.raises(ClientUserEmailConflict):
                await repository.create_auth_account(
                    user=replace(bootstrap.first_user, id=uuid4()),
                    password_hash="duplicate-email-hash",
                    now=datetime.now(UTC),
                )
            await session.rollback()

        async with engine.connect() as connection:
            transaction = await connection.begin()
            with pytest.raises(IntegrityError):
                await connection.execute(
                    text(
                        "INSERT INTO client_accounts (status) VALUES ('invalid')"
                    )
                )
            await transaction.rollback()

        async with engine.connect() as connection:
            transaction = await connection.begin()
            with pytest.raises(IntegrityError):
                await connection.execute(
                    text(
                        "INSERT INTO client_users "
                        "(client_account_id, email, email_normalized, role_code, status, "
                        "failed_login_attempts) VALUES "
                        "(:account_id, 'bad-status@example.test', "
                        "'bad-status@example.test', 'client_user', 'invalid', 0)"
                    ),
                    {"account_id": bootstrap.account.id},
                )
            await transaction.rollback()

        async with engine.connect() as connection:
            transaction = await connection.begin()
            with pytest.raises(IntegrityError):
                await connection.execute(
                    text(
                        "INSERT INTO client_users "
                        "(client_account_id, email, email_normalized, role_code, status, "
                        "failed_login_attempts) VALUES "
                        "(:account_id, 'negative-attempts@example.test', "
                        "'negative-attempts@example.test', 'client_user', 'active', -1)"
                    ),
                    {"account_id": bootstrap.account.id},
                )
            await transaction.rollback()

        async with engine.connect() as connection:
            transaction = await connection.begin()
            with pytest.raises(IntegrityError):
                await connection.execute(
                    text(
                        "INSERT INTO client_users "
                        "(client_account_id, email, email_normalized, role_code, status, "
                        "failed_login_attempts) VALUES "
                        "(:account_id, 'bad@example.test', 'bad@example.test', "
                        "'owner', 'active', 0)"
                    ),
                    {"account_id": bootstrap.account.id},
                )
            await transaction.rollback()

        async with engine.connect() as connection:
            transaction = await connection.begin()
            with pytest.raises(IntegrityError):
                await connection.execute(
                    delete(ClientAccountModel).where(
                        ClientAccountModel.id == bootstrap.account.id
                    )
                )
            await transaction.rollback()

        async with engine.connect() as connection:
            transaction = await connection.begin()
            with pytest.raises(IntegrityError):
                await connection.execute(
                    text(
                        "INSERT INTO client_users "
                        "(client_account_id, email, email_normalized, role_code, status, "
                        "failed_login_attempts) VALUES "
                        "(:account_id, 'SHARED@example.test', 'shared@example.test', "
                        "'client_user', 'active', 0)"
                    ),
                    {"account_id": bootstrap.account.id},
                )
            await transaction.rollback()
    finally:
        await engine.dispose()


class _FailAfterRepository:
    def __init__(self, delegate: SQLAlchemyClientIAMRepository, fail_after: str) -> None:
        self.delegate = delegate
        self.fail_after = fail_after

    def __getattr__(self, name: str):
        return getattr(self.delegate, name)

    async def create_account(self, **kwargs):
        result = await self.delegate.create_account(**kwargs)
        if self.fail_after == "account":
            raise RuntimeError("injected account failure")
        return result

    async def create_user(self, **kwargs):
        result = await self.delegate.create_user(**kwargs)
        if self.fail_after == "user":
            raise RuntimeError("injected user failure")
        return result

    async def create_auth_account(self, **kwargs):
        result = await self.delegate.create_auth_account(**kwargs)
        if self.fail_after == "auth":
            raise RuntimeError("injected auth failure")
        return result


class _FailingAuditWriter:
    async def write(self, event):
        raise RuntimeError("injected audit failure")


@pytest.mark.parametrize("failure", ["account", "user", "auth", "audit"])
def test_real_postgres_create_rolls_back_every_persisted_step(
    client_iam_database_url: str,
    failure: str,
) -> None:
    asyncio.run(_assert_create_rollback(client_iam_database_url, failure))


async def _assert_create_rollback(database_url: str, failure: str) -> None:
    engine = create_async_engine(database_url, poolclass=NullPool)
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    try:
        async with session_factory() as session:
            repository = SQLAlchemyClientIAMRepository(session)
            service = _service(
                session,
                repository=(
                    repository
                    if failure == "audit"
                    else _FailAfterRepository(repository, failure)
                ),
                audit_writer=(
                    _FailingAuditWriter()
                    if failure == "audit"
                    else SecurityAuditEventWriter(session)
                ),
            )
            with pytest.raises(RuntimeError, match="injected"):
                await service.create_account(
                    CreateClientAccountCommand(
                        f"rollback-{failure}@example.test",
                        "StrongPass1",
                        CONTEXT,
                    )
                )

        for table_name in (
            "client_accounts",
            "client_users",
            "auth_hub_accounts",
            "security_audit_events",
        ):
            rows = await _rows(database_url, f"SELECT * FROM {table_name}")
            assert rows == []
    finally:
        await engine.dispose()


class _AsyncBarrier:
    def __init__(self, parties: int) -> None:
        self.parties = parties
        self.arrived = 0
        self.ready = asyncio.Event()
        self.lock = asyncio.Lock()

    async def wait(self) -> None:
        async with self.lock:
            self.arrived += 1
            if self.arrived == self.parties:
                self.ready.set()
        await self.ready.wait()


class _BarrierRepository(SQLAlchemyClientIAMRepository):
    def __init__(self, session: AsyncSession, barrier: _AsyncBarrier) -> None:
        super().__init__(session)
        self.barrier = barrier

    async def get_user_by_email(self, email_normalized: str):
        result = await super().get_user_by_email(email_normalized)
        await self.barrier.wait()
        return result


def test_real_postgres_duplicate_create_race_leaves_one_complete_aggregate(
    client_iam_database_url: str,
) -> None:
    asyncio.run(_assert_duplicate_race(client_iam_database_url))


async def _assert_duplicate_race(database_url: str) -> None:
    engine = create_async_engine(database_url, poolclass=NullPool)
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    barrier = _AsyncBarrier(2)

    async def create_once(marker: str):
        async with session_factory() as session:
            service = _service(
                session,
                repository=_BarrierRepository(session, barrier),
            )
            try:
                return await service.create_account(
                    CreateClientAccountCommand(
                        " RACE@Example.Test ",
                        f"StrongPass{marker}",
                        OperatorContext(env="test", correlation_id=f"race-{marker}"),
                    )
                )
            except ClientIAMError as exc:
                return exc

    try:
        results = await asyncio.gather(create_once("1"), create_once("2"))
        assert sum(not isinstance(result, ClientIAMError) for result in results) == 1
        loser = next(result for result in results if isinstance(result, ClientIAMError))
        assert loser.code == "client_user_email_exists"
        assert len(await _rows(database_url, "SELECT id FROM client_accounts")) == 1
        assert len(await _rows(database_url, "SELECT id FROM client_users")) == 1
        assert len(
            await _rows(
                database_url,
                "SELECT id FROM auth_hub_accounts WHERE contour = 'client_panel'",
            )
        ) == 1
        assert len(
            await _rows(
                database_url,
                "SELECT id FROM security_audit_events "
                "WHERE event_type = 'ops.client_account.created'",
            )
        ) == 1
    finally:
        await engine.dispose()


def test_real_postgres_lifecycle_auth_session_and_password_effects(
    client_iam_database_url: str,
) -> None:
    asyncio.run(_assert_lifecycle_and_password(client_iam_database_url))


@pytest.mark.parametrize(
    "corruption",
    ["missing", "missing_user", "email_mismatch", "wrong_contour", "duplicate"],
)
def test_real_postgres_account_lifecycle_rejects_broken_auth_aggregate(
    client_iam_database_url: str,
    corruption: str,
) -> None:
    asyncio.run(
        _assert_account_auth_aggregate_rejected(
            client_iam_database_url,
            corruption,
        )
    )


async def _assert_account_auth_aggregate_rejected(
    database_url: str,
    corruption: str,
) -> None:
    engine = create_async_engine(database_url, poolclass=NullPool)
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    now = datetime.now(UTC)
    try:
        async with session_factory() as session:
            service = _service(session)
            bootstrap = await service.create_account(
                CreateClientAccountCommand("owner@example.test", "StrongPass1", CONTEXT)
            )
            active_session = _session(bootstrap.first_user.id, "8", now)
            session.add(active_session)
            await session.commit()
            active_session_id = active_session.id

            auth_account = await _auth_account(session, bootstrap.first_user.id)
            if corruption == "missing":
                await session.delete(auth_account)
            elif corruption == "missing_user":
                await session.delete(
                    await session.get(ClientUserModel, bootstrap.first_user.id)
                )
            elif corruption == "email_mismatch":
                auth_account.email = "mismatch@example.test"
                auth_account.email_normalized = "mismatch@example.test"
            elif corruption == "wrong_contour":
                auth_account.contour = PortalContour.ADMIN_PANEL.value
            else:
                session.add(
                    AuthHubAccountModel(
                        email="duplicate-subject@example.test",
                        email_normalized="duplicate-subject@example.test",
                        contour=PortalContour.CLIENT_PANEL.value,
                        subject_id=bootstrap.first_user.id,
                        password_hash="duplicate-hash",
                        status="active",
                    )
                )
            await session.commit()

            with pytest.raises(
                RuntimeError,
                match="Client Auth Hub account invariant is broken",
            ):
                await service.transition_account(
                    account_id=bootstrap.account.id,
                    action="block",
                    context=CONTEXT,
                )

            account = await session.get(ClientAccountModel, bootstrap.account.id)
            user = await session.get(ClientUserModel, bootstrap.first_user.id)
            persisted_session = await session.get(AuthSessionModel, active_session_id)
            events = (
                await session.scalars(
                    select(SecurityAuditEventModel.event_type).order_by(
                        SecurityAuditEventModel.created_at,
                        SecurityAuditEventModel.id,
                    )
                )
            ).all()
            assert account is not None and account.status == "active"
            if corruption == "missing_user":
                assert user is None
            else:
                assert user is not None and user.status == "active"
            assert persisted_session is not None
            assert persisted_session.revoked_at is None
            assert events == ["ops.client_account.created"]
    finally:
        await engine.dispose()


def test_real_postgres_account_replay_rejects_auth_status_corruption(
    client_iam_database_url: str,
) -> None:
    asyncio.run(_assert_account_replay_status_corruption(client_iam_database_url))


async def _assert_account_replay_status_corruption(database_url: str) -> None:
    engine = create_async_engine(database_url, poolclass=NullPool)
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    now = datetime.now(UTC)
    try:
        async with session_factory() as session:
            service = _service(session)
            bootstrap = await service.create_account(
                CreateClientAccountCommand("owner@example.test", "StrongPass1", CONTEXT)
            )
            active_session = _session(bootstrap.first_user.id, "7", now)
            session.add(active_session)
            auth_account = await _auth_account(session, bootstrap.first_user.id)
            auth_account.status = "inactive"
            await session.commit()
            active_session_id = active_session.id

            with pytest.raises(
                RuntimeError,
                match="Client Auth Hub account invariant is broken",
            ):
                await service.transition_account(
                    account_id=bootstrap.account.id,
                    action="unblock",
                    context=CONTEXT,
                )

            account = await session.get(ClientAccountModel, bootstrap.account.id)
            persisted_session = await session.get(AuthSessionModel, active_session_id)
            persisted_auth = await _auth_account(session, bootstrap.first_user.id)
            events = (
                await session.scalars(select(SecurityAuditEventModel.event_type))
            ).all()
            assert account is not None and account.status == "active"
            assert persisted_session is not None
            assert persisted_session.revoked_at is None
            assert persisted_auth.status == "inactive"
            assert events == ["ops.client_account.created"]
    finally:
        await engine.dispose()


@pytest.mark.parametrize(
    ("action", "corruption"),
    [
        pytest.param("unblock", "status", id="same-state-status"),
        pytest.param("block", "email", id="changing-email"),
        pytest.param("block", "status", id="changing-status"),
    ],
)
def test_real_postgres_user_lifecycle_rejects_auth_aggregate_corruption(
    client_iam_database_url: str,
    action: str,
    corruption: str,
) -> None:
    asyncio.run(
        _assert_user_lifecycle_auth_corruption(
            client_iam_database_url,
            action=action,
            corruption=corruption,
        )
    )


async def _assert_user_lifecycle_auth_corruption(
    database_url: str,
    *,
    action: str,
    corruption: str,
) -> None:
    engine = create_async_engine(database_url, poolclass=NullPool)
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    now = datetime.now(UTC)
    try:
        async with session_factory() as session:
            service = _service(session)
            bootstrap = await service.create_account(
                CreateClientAccountCommand("owner@example.test", "StrongPass1", CONTEXT)
            )
            active_session = _session(bootstrap.first_user.id, "6", now)
            session.add(active_session)
            auth_account = await _auth_account(session, bootstrap.first_user.id)
            if corruption == "email":
                auth_account.email = "mismatched-identity@example.test"
                auth_account.email_normalized = "mismatched-identity@example.test"
            else:
                auth_account.status = "inactive"
            await session.commit()
            active_session_id = active_session.id
            auth_before = await _auth_snapshot(session)

            with pytest.raises(
                RuntimeError,
                match="Client Auth Hub account invariant is broken",
            ):
                await service.transition_user(
                    user_id=bootstrap.first_user.id,
                    action=action,
                    context=CONTEXT,
                )

            user = await session.get(ClientUserModel, bootstrap.first_user.id)
            persisted_session = await session.get(AuthSessionModel, active_session_id)
            events = (
                await session.scalars(select(SecurityAuditEventModel.event_type))
            ).all()
            assert user is not None and user.status == "active"
            assert persisted_session is not None
            assert persisted_session.revoked_at is None
            assert await _auth_snapshot(session) == auth_before
            assert events == ["ops.client_account.created"]
    finally:
        await engine.dispose()


@pytest.mark.parametrize(
    "corruption",
    [
        "missing",
        "wrong_contour",
        "duplicate",
        "subject_mismatch",
        "email_mismatch",
        "status_mismatch",
    ],
)
def test_real_postgres_password_replacement_rejects_auth_aggregate_corruption(
    client_iam_database_url: str,
    corruption: str,
) -> None:
    asyncio.run(
        _assert_password_auth_aggregate_corruption(
            client_iam_database_url,
            corruption,
        )
    )


async def _assert_password_auth_aggregate_corruption(
    database_url: str,
    corruption: str,
) -> None:
    engine = create_async_engine(database_url, poolclass=NullPool)
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    now = datetime.now(UTC)
    locked_until = now + timedelta(minutes=5)
    try:
        async with session_factory() as session:
            service = _service(session)
            bootstrap = await service.create_account(
                CreateClientAccountCommand("owner@example.test", "StrongPass1", CONTEXT)
            )
            active_session = _session(bootstrap.first_user.id, "5", now)
            session.add(active_session)
            await session.execute(
                update(ClientUserModel)
                .where(ClientUserModel.id == bootstrap.first_user.id)
                .values(failed_login_attempts=4, locked_until=locked_until)
            )
            auth_account = await _auth_account(session, bootstrap.first_user.id)
            if corruption == "missing":
                await session.delete(auth_account)
            elif corruption == "wrong_contour":
                auth_account.contour = PortalContour.ADMIN_PANEL.value
            elif corruption == "duplicate":
                session.add(
                    AuthHubAccountModel(
                        email="duplicate-password-subject@example.test",
                        email_normalized="duplicate-password-subject@example.test",
                        contour=PortalContour.CLIENT_PANEL.value,
                        subject_id=bootstrap.first_user.id,
                        password_hash="duplicate-password-hash",
                        status="active",
                    )
                )
            elif corruption == "subject_mismatch":
                auth_account.subject_id = uuid4()
            elif corruption == "email_mismatch":
                auth_account.email = "password-mismatch@example.test"
                auth_account.email_normalized = "password-mismatch@example.test"
            else:
                auth_account.status = "inactive"
            await session.commit()
            active_session_id = active_session.id
            auth_before = await _auth_snapshot(session)

            with pytest.raises(
                RuntimeError,
                match="Client Auth Hub account invariant is broken",
            ):
                await service.replace_password(
                    ReplaceClientPasswordCommand(
                        bootstrap.first_user.id,
                        "Replacement1",
                        CONTEXT,
                    )
                )

            user = await session.get(ClientUserModel, bootstrap.first_user.id)
            persisted_session = await session.get(AuthSessionModel, active_session_id)
            events = (
                await session.scalars(select(SecurityAuditEventModel.event_type))
            ).all()
            assert user is not None
            assert user.failed_login_attempts == 4
            assert user.locked_until == locked_until
            assert persisted_session is not None
            assert persisted_session.revoked_at is None
            assert await _auth_snapshot(session) == auth_before
            assert events == ["ops.client_account.created"]
    finally:
        await engine.dispose()


def test_real_postgres_add_lifecycle_and_password_audit_failures_roll_back(
    client_iam_database_url: str,
) -> None:
    asyncio.run(_assert_sensitive_mutation_rollbacks(client_iam_database_url))


async def _assert_sensitive_mutation_rollbacks(database_url: str) -> None:
    engine = create_async_engine(database_url, poolclass=NullPool)
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    now = datetime.now(UTC)
    try:
        async with session_factory() as session:
            service = _service(session)
            bootstrap = await service.create_account(
                CreateClientAccountCommand("owner@example.test", "StrongPass1", CONTEXT)
            )
            failing_service = _service(session, audit_writer=_FailingAuditWriter())

            with pytest.raises(RuntimeError, match="injected audit"):
                await failing_service.add_user(
                    AddClientUserCommand(
                        bootstrap.account.id,
                        "rollback-user@example.test",
                        "client_user",
                        "StrongPass2",
                        CONTEXT,
                    )
                )
            users = (
                await session.scalars(select(ClientUserModel).order_by(ClientUserModel.id))
            ).all()
            assert [user.id for user in users] == [bootstrap.first_user.id]
            client_auth_rows = (
                await session.scalars(
                    select(AuthHubAccountModel).where(
                        AuthHubAccountModel.contour
                        == PortalContour.CLIENT_PANEL.value
                    )
                )
            ).all()
            assert [row.subject_id for row in client_auth_rows] == [bootstrap.first_user.id]

            session_row = _session(bootstrap.first_user.id, "9", now)
            session.add(session_row)
            await session.execute(
                update(ClientUserModel)
                .where(ClientUserModel.id == bootstrap.first_user.id)
                .values(failed_login_attempts=4, locked_until=now + timedelta(minutes=5))
            )
            await session.commit()
            session_row_id = session_row.id
            original_hash = (await _auth_account(session, bootstrap.first_user.id)).password_hash

            with pytest.raises(RuntimeError, match="injected audit"):
                await failing_service.transition_user(
                    user_id=bootstrap.first_user.id,
                    action="block",
                    context=CONTEXT,
                )
            restored_user = await session.get(ClientUserModel, bootstrap.first_user.id)
            restored_session = await session.get(AuthSessionModel, session_row_id)
            assert restored_user is not None and restored_user.status == "active"
            assert restored_session is not None and restored_session.revoked_at is None
            assert (await _auth_account(session, bootstrap.first_user.id)).status == "active"

            with pytest.raises(RuntimeError, match="injected audit"):
                await failing_service.transition_account(
                    account_id=bootstrap.account.id,
                    action="block",
                    context=CONTEXT,
                )
            restored_account = await session.get(ClientAccountModel, bootstrap.account.id)
            restored_session = await session.get(AuthSessionModel, session_row_id)
            assert restored_account is not None and restored_account.status == "active"
            assert restored_session is not None and restored_session.revoked_at is None
            assert (await _auth_account(session, bootstrap.first_user.id)).status == "active"

            with pytest.raises(RuntimeError, match="injected audit"):
                await failing_service.replace_password(
                    ReplaceClientPasswordCommand(
                        bootstrap.first_user.id,
                        "Replacement1",
                        CONTEXT,
                    )
                )
            restored_user = await session.get(ClientUserModel, bootstrap.first_user.id)
            restored_session = await session.get(AuthSessionModel, session_row_id)
            restored_auth = await _auth_account(session, bootstrap.first_user.id)
            assert restored_user is not None
            assert restored_user.failed_login_attempts == 4
            assert restored_user.locked_until is not None
            assert restored_session is not None and restored_session.revoked_at is None
            assert restored_auth.password_hash == original_hash

            with pytest.raises(RuntimeError, match="injected audit"):
                await failing_service.revoke_account_sessions(
                    account_id=bootstrap.account.id,
                    context=CONTEXT,
                )
            restored_session = await session.get(AuthSessionModel, session_row_id)
            account_revoke_events = (
                await session.scalars(select(SecurityAuditEventModel.event_type))
            ).all()
            assert restored_session is not None and restored_session.revoked_at is None
            assert account_revoke_events == ["ops.client_account.created"]

            with pytest.raises(RuntimeError, match="injected audit"):
                await failing_service.revoke_user_sessions(
                    user_id=bootstrap.first_user.id,
                    context=CONTEXT,
                )
            restored_session = await session.get(AuthSessionModel, session_row_id)
            user_revoke_events = (
                await session.scalars(select(SecurityAuditEventModel.event_type))
            ).all()
            assert restored_session is not None and restored_session.revoked_at is None
            assert user_revoke_events == ["ops.client_account.created"]

            events = (
                await session.scalars(select(SecurityAuditEventModel.event_type))
            ).all()
            assert events == ["ops.client_account.created"]
    finally:
        await engine.dispose()


async def _assert_lifecycle_and_password(database_url: str) -> None:
    engine = create_async_engine(database_url, poolclass=NullPool)
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    now = datetime.now(UTC)
    try:
        async with session_factory() as session:
            service = _service(session)
            bootstrap = await service.create_account(
                CreateClientAccountCommand("owner@example.test", "StrongPass1", CONTEXT)
            )
            second = await service.add_user(
                AddClientUserCommand(
                    bootstrap.account.id,
                    "staff@example.test",
                    "client_user",
                    "StrongPass2",
                    CONTEXT,
                )
            )
            repository = SQLAlchemyClientIAMRepository(session)
            assert [item.id for item in await repository.list_accounts()] == [
                bootstrap.account.id
            ]
            assert {item.id for item in await repository.list_users(bootstrap.account.id)} == {
                bootstrap.first_user.id,
                second.id,
            }
            first_session = _session(bootstrap.first_user.id, "1", now)
            second_session = _session(second.id, "2", now)
            session.add_all([first_session, second_session])
            await session.commit()

            blocked_user = await service.transition_user(
                user_id=bootstrap.first_user.id,
                action="block",
                context=CONTEXT,
            )
            assert blocked_user.revoked_sessions == 1
            first_auth = await _auth_account(session, bootstrap.first_user.id)
            second_auth = await _auth_account(session, second.id)
            assert first_auth.status == "inactive"
            assert second_auth.status == "active"

            blocked_account = await service.transition_account(
                account_id=bootstrap.account.id,
                action="block",
                context=CONTEXT,
            )
            assert blocked_account.revoked_sessions == 1
            assert (await _auth_account(session, second.id)).status == "inactive"

            blocked_account_hash = (await _auth_account(session, second.id)).password_hash
            blocked_account_replacement = await service.replace_password(
                ReplaceClientPasswordCommand(
                    second.id,
                    "BlockedAccountReplacement1",
                    CONTEXT,
                )
            )
            blocked_account_auth = await _auth_account(session, second.id)
            assert blocked_account_replacement.revoked_sessions == 0
            assert blocked_account_auth.status == "inactive"
            assert blocked_account_auth.password_hash != blocked_account_hash

            await service.transition_account(
                account_id=bootstrap.account.id,
                action="unblock",
                context=CONTEXT,
            )
            assert (await _auth_account(session, bootstrap.first_user.id)).status == "inactive"
            assert (await _auth_account(session, second.id)).status == "active"
            await service.transition_user(
                user_id=bootstrap.first_user.id,
                action="unblock",
                context=CONTEXT,
            )
            assert (await _auth_account(session, bootstrap.first_user.id)).status == "active"

            await session.execute(
                update(ClientUserModel)
                .where(ClientUserModel.id == bootstrap.first_user.id)
                .values(failed_login_attempts=5, locked_until=now + timedelta(minutes=10))
            )
            replacement_session = _session(bootstrap.first_user.id, "3", now)
            session.add(replacement_session)
            await session.commit()
            old_hash = (await _auth_account(session, bootstrap.first_user.id)).password_hash
            result = await service.replace_password(
                ReplaceClientPasswordCommand(
                    bootstrap.first_user.id,
                    "Replacement1",
                    CONTEXT,
                )
            )
            assert result.revoked_sessions == 1
            assert result.user.failed_login_attempts == 0
            assert result.user.locked_until is None
            new_hash = (await _auth_account(session, bootstrap.first_user.id)).password_hash
            assert new_hash != old_hash
            assert new_hash != "Replacement1"

            events = (
                await session.scalars(
                    select(SecurityAuditEventModel).order_by(
                        SecurityAuditEventModel.created_at,
                        SecurityAuditEventModel.id,
                    )
                )
            ).all()
            serialized = repr([(event.event_type, event.metadata_json) for event in events])
            assert "Replacement1" not in serialized
            assert "BlockedAccountReplacement1" not in serialized
            assert "owner@example.test" not in serialized
            assert "staff@example.test" not in serialized
    finally:
        await engine.dispose()


def _session(subject_id, marker: str, now: datetime) -> AuthSessionModel:
    return AuthSessionModel(
        contour=PortalContour.CLIENT_PANEL.value,
        subject_id=subject_id,
        refresh_token_hash=marker * 64,
        csrf_token_hash=marker.upper() * 64,
        token_version=1,
        last_seen_at=now,
        expires_at=now + timedelta(hours=1),
        idle_expires_at=now + timedelta(minutes=30),
    )


async def _auth_account(session: AsyncSession, subject_id):
    return (
        await session.scalars(
            select(AuthHubAccountModel).where(
                AuthHubAccountModel.contour == PortalContour.CLIENT_PANEL.value,
                AuthHubAccountModel.subject_id == subject_id,
            )
        )
    ).one()


async def _auth_snapshot(session: AsyncSession):
    return (
        await session.execute(
            select(
                AuthHubAccountModel.id,
                AuthHubAccountModel.subject_id,
                AuthHubAccountModel.email,
                AuthHubAccountModel.email_normalized,
                AuthHubAccountModel.contour,
                AuthHubAccountModel.status,
                AuthHubAccountModel.password_hash,
            ).order_by(AuthHubAccountModel.id)
        )
    ).all()


def test_0009_downgrade_refuses_data_and_clean_downgrade_preserves_shared_tables(
    client_iam_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asyncio.run(
        _insert_account_without_user(client_iam_database_url)
    )
    monkeypatch.setenv("OTC_DATABASE_URL", client_iam_database_url)
    get_settings.cache_clear()
    config = Config(str(PROJECT_ROOT / "alembic.ini"))

    with pytest.raises(
        RuntimeError,
        match="Cannot downgrade 0009_client_identity while client account data exists",
    ):
        command.downgrade(config, "0008_client_contour_foundation")

    revision = asyncio.run(
        _rows(client_iam_database_url, "SELECT version_num FROM alembic_version")
    )
    assert revision == [{"version_num": "0015_session_lifecycle"}]
    asyncio.run(_delete_all_client_identity(client_iam_database_url))
    command.downgrade(config, "0008_client_contour_foundation")
    tables = asyncio.run(
        _rows(
            client_iam_database_url,
            "SELECT tablename FROM pg_tables WHERE schemaname = 'public'",
        )
    )
    table_names = {row["tablename"] for row in tables}
    assert "client_accounts" not in table_names
    assert "client_users" not in table_names
    assert "auth_hub_accounts" in table_names
    assert "auth_sessions" in table_names
    assert "security_audit_events" in table_names


async def _insert_account_without_user(database_url: str) -> None:
    engine = create_async_engine(database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await connection.execute(text("INSERT INTO client_accounts DEFAULT VALUES"))
    finally:
        await engine.dispose()


async def _delete_all_client_identity(database_url: str) -> None:
    engine = create_async_engine(database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await connection.execute(text("DELETE FROM client_users"))
            await connection.execute(text("DELETE FROM client_accounts"))
    finally:
        await engine.dispose()
