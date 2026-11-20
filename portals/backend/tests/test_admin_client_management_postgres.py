from __future__ import annotations

import asyncio
import hashlib
import importlib.util
import inspect
import sys
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from alembic.config import Config
from sqlalchemy import func, select, text, update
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
from app.infrastructure.security.secret_protector import SecretProtector
from app.modules.admin.infrastructure.db.models import AdminUserModel
from app.modules.auth_hub.infrastructure.db.models import AuthHubAccountModel
from app.modules.client_iam.api.admin_schemas import (
    AdminClientCreationResponseValidator,
)
from app.modules.client_iam.application.admin_management_dto import (
    AddAdminClientUserCommand,
    AdminClientUser,
    CreateAdminClientAccountCommand,
    ReplaceAdminClientPasswordCommand,
)
from app.modules.client_iam.application.admin_management_service import (
    AdminClientManagementService,
)
from app.modules.client_iam.application.errors import (
    ClientManagementError,
    ClientUserEmailConflict,
)
from app.modules.client_iam.infrastructure.db.admin_management_repository import (
    SQLAlchemyAdminClientManagementRepository,
)
from app.modules.client_iam.infrastructure.db.models import (
    ClientAccountModel,
    ClientAdminIdempotencyRecordModel,
    ClientTOTPEnrollmentModel,
    ClientTOTPLoginChallengeModel,
    ClientUserModel,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
ACTOR_ID = uuid4()
KEY = "postgres-key-0001"


@pytest.fixture
def admin_client_database_url(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    source_url = make_url(Settings().database_url)
    database_name = f"otc_cpf_s6_{uuid4().hex}"
    maintenance_url = source_url.set(database="postgres")
    database_created = False
    try:
        asyncio.run(_create_database(maintenance_url, database_name))
        database_created = True
        database_url = source_url.set(database=database_name).render_as_string(
            hide_password=False
        )
        monkeypatch.setenv("OTC_DATABASE_URL", database_url)
        get_settings.cache_clear()
        command.upgrade(Config(str(PROJECT_ROOT / "alembic.ini")), "0015_session_lifecycle")
        asyncio.run(_create_actor(database_url))
        yield database_url
    finally:
        get_settings.cache_clear()
        if database_created:
            asyncio.run(_drop_database(maintenance_url, database_name))


async def _create_database(maintenance_url: URL, database_name: str) -> None:
    assert database_name.startswith("otc_cpf_s6_")
    engine = create_async_engine(maintenance_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            connection = await connection.execution_options(isolation_level="AUTOCOMMIT")
            await connection.execute(text(f'CREATE DATABASE "{database_name}"'))
    finally:
        await engine.dispose()


def test_admin_client_database_fixture_cleans_up_when_setup_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events = []

    async def create_database(_maintenance_url, database_name):
        events.append(("created", database_name))

    async def fail_create_actor(_database_url):
        raise RuntimeError("fixture setup failed")

    async def drop_database(_maintenance_url, database_name):
        events.append(("dropped", database_name))

    module = sys.modules[__name__]
    monkeypatch.setattr(module, "_create_database", create_database)
    monkeypatch.setattr(module, "_create_actor", fail_create_actor)
    monkeypatch.setattr(module, "_drop_database", drop_database)
    monkeypatch.setattr(command, "upgrade", lambda *_args, **_kwargs: None)

    fixture = admin_client_database_url.__wrapped__(monkeypatch)
    with pytest.raises(RuntimeError, match="fixture setup failed"):
        next(fixture)

    assert [event[0] for event in events] == ["created", "dropped"]
    assert events[0][1] == events[1][1]


async def _drop_database(maintenance_url: URL, database_name: str) -> None:
    assert database_name.startswith("otc_cpf_s6_")
    engine = create_async_engine(maintenance_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            connection = await connection.execution_options(isolation_level="AUTOCOMMIT")
            await connection.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    "WHERE datname = :name AND pid <> pg_backend_pid()"
                ),
                {"name": database_name},
            )
            await connection.execute(text(f'DROP DATABASE "{database_name}"'))
    finally:
        await engine.dispose()


def _factory(database_url: str):
    engine = create_async_engine(database_url, poolclass=NullPool)
    return engine, async_sessionmaker(
        engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )


async def _create_actor(database_url: str) -> None:
    engine, factory = _factory(database_url)
    try:
        async with factory() as session:
            session.add(
                AdminUserModel(
                    id=ACTOR_ID,
                    email="operator@example.test",
                    email_normalized="operator@example.test",
                    role="platform_admin",
                    status="active",
                )
            )
            await session.commit()
    finally:
        await engine.dispose()


class FastHasher:
    def hash(self, value: str) -> str:
        return f"s6-hash:{value}"


def _service(session: AsyncSession, *, repository=None, audit_writer=None):
    return AdminClientManagementService(
        settings=Settings(app_env="test"),
        repository=repository or SQLAlchemyAdminClientManagementRepository(session),
        unit_of_work=SQLAlchemyUnitOfWork(session),
        audit_writer=audit_writer or SecurityAuditEventWriter(session),
        response_validator=AdminClientCreationResponseValidator(),
        password_hasher=FastHasher(),
    )


def _command(
    email: str,
    *,
    password: str = "StrongPass1",
    key: str = KEY,
) -> CreateAdminClientAccountCommand:
    return CreateAdminClientAccountCommand(ACTOR_ID, key, email, password)


async def _counts(database_url: str) -> dict[str, int]:
    engine, factory = _factory(database_url)
    try:
        async with factory() as session:
            models = {
                "accounts": ClientAccountModel,
                "users": ClientUserModel,
                "auth": AuthHubAccountModel,
                "audit": SecurityAuditEventModel,
                "idempotency": ClientAdminIdempotencyRecordModel,
            }
            return {
                name: int(await session.scalar(select(func.count()).select_from(model)) or 0)
                for name, model in models.items()
            }
    finally:
        await engine.dispose()


def test_repository_is_commit_free_and_uses_exact_postgres_claim_algorithm() -> None:
    source = inspect.getsource(SQLAlchemyAdminClientManagementRepository)

    assert ".commit(" not in source
    assert ".rollback(" not in source
    assert "postgresql_insert" in source
    assert ".on_conflict_do_nothing(" in source
    assert ".returning(ClientAdminIdempotencyRecordModel.id)" in source
    assert ".with_for_update()" in source
    assert "func.clock_timestamp()" in source


def test_migration_constraints_downgrade_refusal_and_model_drift(
    admin_client_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asyncio.run(_assert_migration_constraints(admin_client_database_url))
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    monkeypatch.setenv("OTC_DATABASE_URL", admin_client_database_url)
    get_settings.cache_clear()

    with pytest.raises(RuntimeError, match="while Client Admin idempotency records exist"):
        command.downgrade(config, "0010_client_totp_challenge")
    asyncio.run(_clear_idempotency(admin_client_database_url))
    command.downgrade(config, "0010_client_totp_challenge")
    assert asyncio.run(_revision(admin_client_database_url)) == "0010_client_totp_challenge"
    command.upgrade(config, "head")
    assert asyncio.run(_revision(admin_client_database_url)) == "0016_trading_workspace"
    asyncio.run(_assert_client_cli_accepts_fresh_head(admin_client_database_url))
    command.check(config)


async def _assert_client_cli_accepts_fresh_head(database_url: str) -> None:
    script_path = PROJECT_ROOT / "scripts/client_user_cli.py"
    spec = importlib.util.spec_from_file_location("s6_client_user_cli", script_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    engine, factory = _factory(database_url)
    try:
        async with factory() as session:
            await module.ensure_client_schema(session)
    finally:
        await engine.dispose()


async def _assert_migration_constraints(database_url: str) -> None:
    engine, factory = _factory(database_url)
    try:
        async with factory() as session:
            now = datetime.now(UTC)
            valid = ClientAdminIdempotencyRecordModel(
                admin_actor_id=ACTOR_ID,
                operation_code="create_client_account",
                idempotency_key_hash="a" * 64,
                request_fingerprint="b" * 64,
                success_http_status=201,
                response_json={"account": {}, "primary_user": {}},
                created_at=now,
                expires_at=now + timedelta(days=1),
            )
            session.add(valid)
            await session.commit()

        invalid_values = [
            {"operation_code": "unknown"},
            {"idempotency_key_hash": "not-sha256"},
            {"request_fingerprint": "not-hmac"},
            {"success_http_status": 200},
            {"response_json": []},
            {"expires_at": now},
        ]
        for index, overrides in enumerate(invalid_values):
            async with factory() as session:
                values = {
                    "admin_actor_id": ACTOR_ID,
                    "operation_code": "add_client_user",
                    "idempotency_key_hash": f"{index + 1:064x}",
                    "request_fingerprint": "c" * 64,
                    "success_http_status": 201,
                    "response_json": {"user": {}},
                    "created_at": now,
                    "expires_at": now + timedelta(days=1),
                    **overrides,
                }
                session.add(ClientAdminIdempotencyRecordModel(**values))
                with pytest.raises(IntegrityError):
                    await session.commit()
                await session.rollback()
    finally:
        await engine.dispose()


async def _clear_idempotency(database_url: str) -> None:
    engine, factory = _factory(database_url)
    try:
        async with factory() as session:
            await session.execute(text("DELETE FROM client_admin_idempotency_records"))
            await session.commit()
    finally:
        await engine.dispose()


async def _revision(database_url: str) -> str:
    engine, factory = _factory(database_url)
    try:
        async with factory() as session:
            return str(await session.scalar(text("SELECT version_num FROM alembic_version")))
    finally:
        await engine.dispose()


def test_first_use_replay_conflict_and_safe_persistence(
    admin_client_database_url: str,
) -> None:
    asyncio.run(_assert_first_replay_conflict(admin_client_database_url))


async def _assert_first_replay_conflict(database_url: str) -> None:
    engine, factory = _factory(database_url)
    try:
        async with factory() as session:
            first = await _service(session).create_account(_command("first@example.test"))
        async with factory() as session:
            replay = await _service(session).create_account(_command("first@example.test"))
        assert replay == first
        async with factory() as session:
            with pytest.raises(ClientManagementError, match="idempotency_key_conflict"):
                await _service(session).create_account(
                    _command("changed@example.test", password="ChangedPass1")
                )
        assert await _counts(database_url) == {
            "accounts": 1,
            "users": 1,
            "auth": 1,
            "audit": 1,
            "idempotency": 1,
        }
        async with factory() as session:
            record = await session.scalar(select(ClientAdminIdempotencyRecordModel))
            assert record is not None
            persisted = str(
                {
                    "key_hash": record.idempotency_key_hash,
                    "fingerprint": record.request_fingerprint,
                    "response": record.response_json,
                }
            )
            assert KEY not in persisted
            assert "StrongPass1" not in persisted
            assert "password" not in persisted.lower()
            assert record.expires_at - record.created_at == timedelta(hours=24)
    finally:
        await engine.dispose()


def test_concurrent_first_use_same_and_changed_intent_serializes(
    admin_client_database_url: str,
) -> None:
    asyncio.run(_assert_concurrent_first_use(admin_client_database_url))


async def _assert_concurrent_first_use(database_url: str) -> None:
    engine, factory = _factory(database_url)
    try:
        async def execute(command_value):
            async with factory() as session:
                return await _service(session).create_account(command_value)

        same = await asyncio.gather(
            execute(_command("same@example.test", key="same-key-0000001")),
            execute(_command("same@example.test", key="same-key-0000001")),
        )
        assert same[0] == same[1]
        assert (await _counts(database_url))["accounts"] == 1

        outcomes = await asyncio.gather(
            execute(_command("winner-a@example.test", key="race-key-0000001")),
            execute(_command("winner-b@example.test", key="race-key-0000001")),
            return_exceptions=True,
        )
        assert sum(not isinstance(item, Exception) for item in outcomes) == 1
        loser = next(item for item in outcomes if isinstance(item, Exception))
        assert isinstance(loser, ClientManagementError)
        assert loser.code == "idempotency_key_conflict"
        counts = await _counts(database_url)
        assert counts["accounts"] == 2
        assert counts["idempotency"] == 2
        assert counts["audit"] == 2
    finally:
        await engine.dispose()


class FailingTargetRepository(SQLAlchemyAdminClientManagementRepository):
    def __init__(self, session, *, reached: asyncio.Event, release: asyncio.Event) -> None:
        super().__init__(session)
        self.reached = reached
        self.release = release

    async def create_account_with_primary_user(self, **kwargs) -> None:
        self.reached.set()
        await self.release.wait()
        raise RuntimeError("injected target failure")


def test_first_claim_winner_rollback_promotes_waiter(
    admin_client_database_url: str,
) -> None:
    asyncio.run(_assert_winner_rollback(admin_client_database_url))


async def _assert_winner_rollback(database_url: str) -> None:
    engine, factory = _factory(database_url)
    reached = asyncio.Event()
    release = asyncio.Event()
    try:
        async def failing():
            async with factory() as session:
                repository = FailingTargetRepository(
                    session,
                    reached=reached,
                    release=release,
                )
                return await _service(session, repository=repository).create_account(
                    _command("rollback@example.test")
                )

        async def waiter():
            async with factory() as session:
                return await _service(session).create_account(
                    _command("rollback@example.test")
                )

        first = asyncio.create_task(failing())
        await asyncio.wait_for(reached.wait(), timeout=5)
        second = asyncio.create_task(waiter())
        await asyncio.sleep(0.1)
        assert not second.done()
        release.set()
        outcomes = await asyncio.gather(first, second, return_exceptions=True)
        assert isinstance(outcomes[0], RuntimeError)
        assert not isinstance(outcomes[1], Exception)
        assert await _counts(database_url) == {
            "accounts": 1,
            "users": 1,
            "auth": 1,
            "audit": 1,
            "idempotency": 1,
        }
    finally:
        await engine.dispose()


def test_expired_key_same_and_different_intent_races(
    admin_client_database_url: str,
) -> None:
    asyncio.run(_assert_expired_races(admin_client_database_url))


async def _assert_expired_races(database_url: str) -> None:
    engine, factory = _factory(database_url)
    try:
        async with factory() as session:
            await _service(session).create_account(_command("old@example.test"))
        await _expire_key(factory, KEY)

        async def execute(command_value):
            async with factory() as session:
                return await _service(session).create_account(command_value)

        same = await asyncio.gather(
            execute(_command("fresh@example.test")),
            execute(_command("fresh@example.test")),
        )
        assert same[0] == same[1]
        assert (await _counts(database_url))["accounts"] == 2

        await _expire_key(factory, KEY)
        different = await asyncio.gather(
            execute(_command("expired-a@example.test", password="ExpiredPass1")),
            execute(_command("expired-b@example.test", password="ExpiredPass2")),
            return_exceptions=True,
        )
        assert sum(not isinstance(item, Exception) for item in different) == 1
        conflict = next(item for item in different if isinstance(item, Exception))
        assert isinstance(conflict, ClientManagementError)
        assert conflict.code == "idempotency_key_conflict"
        counts = await _counts(database_url)
        assert counts["accounts"] == 3
        assert counts["idempotency"] == 1
        assert counts["audit"] == 3
    finally:
        await engine.dispose()


async def _expire_key(factory, raw_key: str) -> None:
    key_hash = hashlib.sha256(raw_key.encode("ascii")).hexdigest()
    async with factory() as session:
        await session.execute(
            update(ClientAdminIdempotencyRecordModel)
            .where(
                ClientAdminIdempotencyRecordModel.idempotency_key_hash == key_hash
            )
            .values(
                created_at=func.clock_timestamp() - text("INTERVAL '25 hours'"),
                expires_at=func.clock_timestamp() - text("INTERVAL '1 second'"),
            )
        )
        await session.commit()


def test_lifecycle_password_totp_and_audit_rollback_real_postgres(
    admin_client_database_url: str,
) -> None:
    asyncio.run(_assert_real_commands(admin_client_database_url))


def test_real_repository_query_add_and_lifecycle_matrix(
    admin_client_database_url: str,
) -> None:
    asyncio.run(_assert_repository_matrix(admin_client_database_url))


async def _assert_repository_matrix(database_url: str) -> None:
    engine, factory = _factory(database_url)
    try:
        async with factory() as session:
            empty = await _service(session).list_accounts(limit=50, offset=0)
            assert empty.items == [] and empty.total == 0
        async with factory() as session:
            service = _service(session)
            created = await service.create_account(
                _command("matrix-admin@example.test", key="matrix-account-0001")
            )
            account_id = created.account.id
            primary_user_id = created.primary_user.id
        async with factory() as session:
            second = await _service(session).create_account(
                _command("matrix-second@example.test", key="matrix-account-0002")
            )
        async with factory() as session:
            service = _service(session)
            added = await service.add_user(
                AddAdminClientUserCommand(
                    ACTOR_ID,
                    account_id,
                    "matrix-user-key-001",
                    "matrix-user@example.test",
                    "MatrixPass1",
                    "client_user",
                )
            )
            added_user_id = added.user.id

        async with factory() as session:
            service = _service(session)
            accounts = await service.list_accounts(limit=2, offset=0)
            users = await service.list_users(account_id=account_id, limit=2, offset=0)
            empty_users = await service.list_users(
                account_id=account_id,
                limit=50,
                offset=100,
            )
            assert accounts.total == 2
            assert [item.id for item in accounts.items] == [second.account.id, account_id]
            assert users.total == 2
            assert [item.id for item in users.items] == [added_user_id, primary_user_id]
            assert empty_users.items == [] and empty_users.total == 2
            assert (await service.get_account(account_id)).id == account_id
            assert (await service.get_user(primary_user_id)).id == primary_user_id

        async with factory() as session:
            service = _service(session)
            blocked = await service.transition_user(
                actor_id=ACTOR_ID, user_id=added_user_id, action="block"
            )
            repeated = await service.transition_user(
                actor_id=ACTOR_ID, user_id=added_user_id, action="block"
            )
            unblocked = await service.transition_user(
                actor_id=ACTOR_ID, user_id=added_user_id, action="unblock"
            )
            revoked = await service.revoke_user_sessions(
                actor_id=ACTOR_ID, user_id=added_user_id
            )
            assert blocked.status == repeated.status == "blocked"
            assert repeated.revoked_sessions == 0
            assert unblocked.status == revoked.status == "active"

        async with factory() as session:
            service = _service(session)
            blocked = await service.transition_account(
                actor_id=ACTOR_ID, account_id=account_id, action="block"
            )
            repeated = await service.transition_account(
                actor_id=ACTOR_ID, account_id=account_id, action="block"
            )
            unblocked = await service.transition_account(
                actor_id=ACTOR_ID, account_id=account_id, action="unblock"
            )
            revoked = await service.revoke_account_sessions(
                actor_id=ACTOR_ID, account_id=account_id
            )
            archived = await service.transition_account(
                actor_id=ACTOR_ID, account_id=account_id, action="archive"
            )
            assert blocked.status == repeated.status == "blocked"
            assert repeated.revoked_sessions == 0
            assert unblocked.status == revoked.status == "active"
            assert archived.status == "archived"
    finally:
        await engine.dispose()


def test_repository_invariant_guards_and_duplicate_mapping(
    admin_client_database_url: str,
) -> None:
    asyncio.run(_assert_repository_guards(admin_client_database_url))


class _NoopIdentity:
    async def set_account_status(self, **_kwargs) -> None:
        return None

    async def set_user_status_and_auth(self, **_kwargs) -> None:
        return None

    async def replace_user_password(self, **_kwargs) -> None:
        return None


class _NullClockSession:
    async def scalar(self, _statement):
        return None


async def _assert_repository_guards(database_url: str) -> None:
    null_clock = SQLAlchemyAdminClientManagementRepository(_NullClockSession())
    with pytest.raises(RuntimeError, match="persistence invariant"):
        await null_clock.database_now()

    engine, factory = _factory(database_url)
    missing_id = uuid4()
    try:
        async with factory() as session:
            service = _service(session)
            created = await service.create_account(
                _command("guard@example.test", key="guard-account-0001")
            )

        async with factory() as session:
            repository = SQLAlchemyAdminClientManagementRepository(session)
            assert await repository.get_account(uuid4(), for_update=True) is None
            assert (
                await repository.get_user(
                    created.primary_user.id,
                    account_id=uuid4(),
                    for_update=True,
                )
                is None
            )
            with pytest.raises(RuntimeError, match="persistence invariant"):
                await repository.replace_idempotency_record(
                    record_id=missing_id,
                    request_fingerprint="d" * 64,
                    response_json={"account": {}, "primary_user": {}},
                    created_at=datetime.now(UTC),
                    expires_at=datetime.now(UTC) + timedelta(days=1),
                )
            with pytest.raises(RuntimeError, match="persistence invariant"):
                await repository.reset_user_totp(
                    user_id=missing_id,
                    now=datetime.now(UTC),
                )
            await session.rollback()

        async with factory() as session:
            repository = SQLAlchemyAdminClientManagementRepository(session)
            repository.identity = _NoopIdentity()
            with pytest.raises(RuntimeError, match="persistence invariant"):
                await repository.set_account_status(
                    account_id=missing_id,
                    status="blocked",
                    now=datetime.now(UTC),
                )
            with pytest.raises(RuntimeError, match="persistence invariant"):
                await repository.set_user_status_and_auth(
                    user_id=missing_id,
                    status="blocked",
                    auth_active=False,
                    now=datetime.now(UTC),
                )
            with pytest.raises(RuntimeError, match="persistence invariant"):
                await repository.replace_user_password(
                    user_id=missing_id,
                    password_hash="guard-hash",
                    now=datetime.now(UTC),
                )

        async with factory() as session:
            repository = SQLAlchemyAdminClientManagementRepository(session)
            duplicate = AdminClientUser(
                uuid4(),
                created.account.id,
                created.primary_user.email,
                "client_user",
                "active",
                False,
                None,
                datetime.now(UTC),
                datetime.now(UTC),
            )
            with pytest.raises(ClientUserEmailConflict):
                await repository.create_user(
                    user=duplicate,
                    email_normalized=duplicate.email.lower(),
                    password_hash="duplicate-hash",
                )
            await session.rollback()
    finally:
        await engine.dispose()


class FailingAudit:
    async def write(self, _event):
        raise RuntimeError("audit failure")


async def _assert_real_commands(database_url: str) -> None:
    engine, factory = _factory(database_url)
    protector = SecretProtector(Settings(app_env="test", database_url=database_url))
    user_secret = protector.protect("JBSWY3DPEHPK3PXP")
    enrollment_secret = protector.protect("KRSXG5DSNFXGOIDB")
    assert user_secret is not None
    assert enrollment_secret is not None
    try:
        async with factory() as session:
            created = await _service(session).create_account(_command("secure@example.test"))
            user_id = created.primary_user.id
            account_id = created.account.id
            now = datetime.now(UTC)
            session.add(
                AuthSessionModel(
                    contour="client_panel",
                    subject_id=user_id,
                    refresh_token_hash="a" * 64,
                    csrf_token_hash="b" * 64,
                    token_version=1,
                    last_seen_at=now,
                    expires_at=now + timedelta(days=1),
                    idle_expires_at=now + timedelta(hours=1),
                )
            )
            await session.execute(
                update(ClientUserModel)
                .where(ClientUserModel.id == user_id)
                .values(totp_secret=user_secret, totp_enabled=True)
            )
            session.add(
                ClientTOTPEnrollmentModel(
                    client_user_id=user_id,
                    secret=enrollment_secret,
                    expires_at=now + timedelta(minutes=5),
                )
            )
            session.add(
                ClientTOTPLoginChallengeModel(
                    client_user_id=user_id,
                    token_hash="c" * 64,
                    expires_at=now + timedelta(minutes=5),
                    max_attempts=5,
                )
            )
            await session.commit()

        async with factory() as session:
            reset = await _service(session).reset_totp(actor_id=ACTOR_ID, user_id=user_id)
            assert reset.revoked_sessions == 1
        async with factory() as session:
            user = await session.get(ClientUserModel, user_id)
            assert user is not None and user.totp_enabled is False and user.totp_secret is None
            enrollment = await session.scalar(select(ClientTOTPEnrollmentModel))
            challenge = await session.scalar(select(ClientTOTPLoginChallengeModel))
            auth_session = await session.scalar(select(AuthSessionModel))
            assert enrollment.invalidated_at is not None
            assert challenge.invalidated_at is not None
            assert auth_session.revoked_at is not None

        async with factory() as session:
            password = await _service(session).replace_password(
                ReplaceAdminClientPasswordCommand(
                    ACTOR_ID,
                    user_id,
                    "ReplacementPass1",
                )
            )
            assert password.revoked_sessions == 0
        async with factory() as session:
            auth = await session.scalar(
                select(AuthHubAccountModel).where(AuthHubAccountModel.subject_id == user_id)
            )
            assert auth.password_hash == "s6-hash:ReplacementPass1"

        async with factory() as session:
            service = _service(session, audit_writer=FailingAudit())
            with pytest.raises(RuntimeError, match="audit failure"):
                await service.transition_account(
                    actor_id=ACTOR_ID,
                    account_id=account_id,
                    action="block",
                )
        async with factory() as session:
            account = await session.get(ClientAccountModel, account_id)
            auth = await session.scalar(
                select(AuthHubAccountModel).where(AuthHubAccountModel.subject_id == user_id)
            )
            assert account.status == "active"
            assert auth.status == "active"

        async with factory() as session:
            blocked = await _service(session).transition_account(
                actor_id=ACTOR_ID,
                account_id=account_id,
                action="block",
            )
            assert blocked.status == "blocked"
        async with factory() as session:
            auth = await session.scalar(
                select(AuthHubAccountModel).where(AuthHubAccountModel.subject_id == user_id)
            )
            assert auth.status == "inactive"
            event_types = list(
                await session.scalars(
                    select(SecurityAuditEventModel.event_type).order_by(
                        SecurityAuditEventModel.created_at
                    )
                )
            )
            assert "admin.client_user.totp_reset" in event_types
            assert "admin.client_user.password_replaced" in event_types
            assert "admin.client_account.blocked" in event_types
            metadata = list(
                await session.scalars(select(SecurityAuditEventModel.metadata_json))
            )
            assert "ReplacementPass1" not in str(metadata)
    finally:
        await engine.dispose()
