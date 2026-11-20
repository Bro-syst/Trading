from __future__ import annotations

import asyncio
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from alembic.config import Config
from sqlalchemy import func, select, text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from alembic import command
from app.infrastructure.config.settings import Settings, get_settings
from app.infrastructure.db.auth_retention import SQLAlchemyAuthRetentionRepository
from app.infrastructure.db.models.auth_session import AuthSessionModel
from app.infrastructure.db.models.email_outbox import EmailOutboxMessageModel
from app.infrastructure.security.contours import PortalContour
from app.infrastructure.security.secret_protector import SecretProtector
from app.modules.admin.infrastructure.db.models import (
    AdminTOTPEnrollmentModel,
    AdminTOTPLoginChallengeModel,
    AdminUserModel,
)
from app.modules.auth_hub.infrastructure.db.models import (
    AuthHubPasswordSetupTokenModel,
)
from app.modules.client_iam.infrastructure.db.models import (
    ClientAccountModel,
    ClientTOTPEnrollmentModel,
    ClientTOTPLoginChallengeModel,
    ClientUserModel,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def session_lifecycle_database_url() -> Iterator[str]:
    source_url = make_url(Settings().database_url)
    database_name = f"otc_sl_{uuid4().hex}"
    maintenance_url = source_url.set(database="postgres")
    asyncio.run(_create_database(maintenance_url, database_name))
    try:
        yield source_url.set(database=database_name).render_as_string(
            hide_password=False
        )
    finally:
        get_settings.cache_clear()
        asyncio.run(_drop_database(maintenance_url, database_name))


def _alembic_config(
    database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> Config:
    monkeypatch.setenv("OTC_APP_ENV", "test")
    monkeypatch.setenv("OTC_MIGRATION_ENVIRONMENT", "test")
    monkeypatch.setenv("OTC_DATABASE_URL", database_url)
    get_settings.cache_clear()
    return Config(str(PROJECT_ROOT / "alembic.ini"))


async def _create_database(maintenance_url: URL, database_name: str) -> None:
    assert database_name.startswith("otc_sl_")
    engine = create_async_engine(maintenance_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            connection = await connection.execution_options(
                isolation_level="AUTOCOMMIT"
            )
            await connection.execute(text(f'CREATE DATABASE "{database_name}"'))
    finally:
        await engine.dispose()


async def _drop_database(maintenance_url: URL, database_name: str) -> None:
    assert database_name.startswith("otc_sl_")
    engine = create_async_engine(maintenance_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            connection = await connection.execution_options(
                isolation_level="AUTOCOMMIT"
            )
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


def test_0015_backfills_existing_sessions_and_enforces_reason_pair(
    session_lifecycle_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = _alembic_config(session_lifecycle_database_url, monkeypatch)
    command.upgrade(config, "0014_password_delivery")
    session_id = uuid4()
    now = datetime.now(UTC)
    asyncio.run(
        _seed_pre_0015_session(
            session_lifecycle_database_url,
            session_id=session_id,
            now=now,
        )
    )

    command.upgrade(config, "head")
    row = asyncio.run(_session_lifecycle_row(session_lifecycle_database_url, session_id))
    assert row["last_seen_at"] == row["created_at"]
    assert row["idle_expires_at"] == row["expires_at"]
    assert row["revocation_reason"] == "legacy_revoked"
    assert asyncio.run(_revision(session_lifecycle_database_url)) == (
        "0016_trading_workspace"
    )

    asyncio.run(
        _assert_reason_constraint(session_lifecycle_database_url, session_id)
    )
    command.downgrade(config, "0014_password_delivery")
    assert asyncio.run(_revision(session_lifecycle_database_url)) == (
        "0014_password_delivery"
    )


async def _seed_pre_0015_session(
    database_url: str,
    *,
    session_id,
    now: datetime,
) -> None:
    engine = create_async_engine(database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO auth_sessions "
                    "(id, contour, subject_id, refresh_token_hash, csrf_token_hash, "
                    "token_version, created_at, last_seen_at, expires_at, revoked_at) "
                    "VALUES (:id, 'admin_panel', :subject_id, :refresh_hash, "
                    ":csrf_hash, 1, :created_at, NULL, :expires_at, :revoked_at)"
                ),
                {
                    "id": session_id,
                    "subject_id": uuid4(),
                    "refresh_hash": "a" * 64,
                    "csrf_hash": "b" * 64,
                    "created_at": now - timedelta(days=2),
                    "expires_at": now + timedelta(days=2),
                    "revoked_at": now - timedelta(days=1),
                },
            )
    finally:
        await engine.dispose()


async def _session_lifecycle_row(database_url: str, session_id):
    engine = create_async_engine(database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            return (
                await connection.execute(
                    text(
                        "SELECT created_at, last_seen_at, expires_at, "
                        "idle_expires_at, revocation_reason FROM auth_sessions "
                        "WHERE id = :id"
                    ),
                    {"id": session_id},
                )
            ).mappings().one()
    finally:
        await engine.dispose()


async def _assert_reason_constraint(database_url: str, session_id) -> None:
    engine = create_async_engine(database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            transaction = await connection.begin()
            with pytest.raises(IntegrityError):
                await connection.execute(
                    text(
                        "UPDATE auth_sessions SET revocation_reason = NULL "
                        "WHERE id = :id"
                    ),
                    {"id": session_id},
                )
            await transaction.rollback()
    finally:
        await engine.dispose()


async def _revision(database_url: str) -> str:
    engine = create_async_engine(database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            return (
                await connection.execute(text("SELECT version_num FROM alembic_version"))
            ).scalar_one()
    finally:
        await engine.dispose()


def test_retention_is_bounded_idempotent_and_preserves_outbox_history(
    session_lifecycle_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = _alembic_config(session_lifecycle_database_url, monkeypatch)
    command.upgrade(config, "head")
    asyncio.run(_assert_retention(session_lifecycle_database_url))


def test_concurrent_retention_workers_do_not_double_delete_locked_rows(
    session_lifecycle_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = _alembic_config(session_lifecycle_database_url, monkeypatch)
    command.upgrade(config, "head")
    asyncio.run(_assert_concurrent_retention(session_lifecycle_database_url))


async def _assert_retention(database_url: str) -> None:
    engine, session_factory = _factory(database_url)
    now = datetime.now(UTC)
    old = now - timedelta(days=40)
    cutoff = now - timedelta(days=30)
    recent = now - timedelta(days=1)
    try:
        async with session_factory() as session:
            admin = AdminUserModel(
                email="retention-admin@example.test",
                email_normalized="retention-admin@example.test",
                role="platform_admin",
                status="active",
                totp_enabled=False,
            )
            account = (await session.scalars(select(ClientAccountModel))).one()
            session.add(admin)
            await session.flush()
            user = ClientUserModel(
                client_account_id=account.id,
                email="retention-client@example.test",
                email_normalized="retention-client@example.test",
                role_code="client_admin",
                status="active",
                failed_login_attempts=0,
                totp_enabled=False,
                updated_at=now,
            )
            session.add(user)
            await session.flush()
            protected_secret = SecretProtector(
                Settings(database_url=database_url, cookie_secure=False)
            ).protect("JBSWY3DPEHPK3PXP")
            assert protected_secret is not None

            terminal_token = AuthHubPasswordSetupTokenModel(
                token_hash="1" * 64,
                contour=PortalContour.ADMIN_PANEL.value,
                purpose="reset",
                subject_id=admin.id,
                email=admin.email,
                created_at=old - timedelta(hours=1),
                expires_at=old,
                consumed_at=old,
            )
            blocked_token = AuthHubPasswordSetupTokenModel(
                token_hash="2" * 64,
                contour=PortalContour.CLIENT_PANEL.value,
                purpose="reset",
                subject_id=user.id,
                email=user.email,
                created_at=old - timedelta(hours=1),
                expires_at=old,
            )
            recent_token = AuthHubPasswordSetupTokenModel(
                token_hash="3" * 64,
                contour=PortalContour.CLIENT_PANEL.value,
                purpose="reset",
                subject_id=user.id,
                email=user.email,
                created_at=recent,
                expires_at=now + timedelta(days=1),
            )
            session.add_all((terminal_token, blocked_token, recent_token))
            await session.flush()
            terminal_outbox = EmailOutboxMessageModel(
                recipient_email=admin.email,
                subject="terminal",
                template_context={},
                status="sent",
                dispatch_attempts=1,
                password_token_id=terminal_token.id,
                sent_at=old,
            )
            pending_outbox = EmailOutboxMessageModel(
                recipient_email=user.email,
                subject="pending",
                template_key="client_password_reset",
                template_context={},
                status="pending",
                dispatch_attempts=0,
                next_attempt_at=now,
                password_token_id=blocked_token.id,
                contour=PortalContour.CLIENT_PANEL.value,
                purpose="reset",
                protected_capability="pd1:0000000000000000:A",
            )
            session.add_all(
                (
                    AuthSessionModel(
                        contour=PortalContour.ADMIN_PANEL.value,
                        subject_id=admin.id,
                        refresh_token_hash="4" * 64,
                        csrf_token_hash="5" * 64,
                        token_version=1,
                        created_at=old - timedelta(days=1),
                        last_seen_at=old,
                        expires_at=old,
                        idle_expires_at=old,
                        revoked_at=old,
                        revocation_reason="logout",
                    ),
                    AuthSessionModel(
                        contour=PortalContour.CLIENT_PANEL.value,
                        subject_id=user.id,
                        refresh_token_hash="6" * 64,
                        csrf_token_hash="7" * 64,
                        token_version=1,
                        created_at=recent,
                        last_seen_at=recent,
                        expires_at=now + timedelta(days=1),
                        idle_expires_at=now + timedelta(hours=1),
                    ),
                    AdminTOTPEnrollmentModel(
                        admin_id=admin.id,
                        secret=protected_secret,
                        created_at=old - timedelta(hours=1),
                        expires_at=old,
                    ),
                    AdminTOTPLoginChallengeModel(
                        admin_id=admin.id,
                        token_hash="8" * 64,
                        created_at=old - timedelta(hours=1),
                        expires_at=old,
                        attempt_count=0,
                        max_attempts=5,
                        consumed_at=old,
                    ),
                    ClientTOTPEnrollmentModel(
                        client_user_id=user.id,
                        secret=protected_secret,
                        created_at=old - timedelta(hours=1),
                        expires_at=old,
                        invalidated_at=old,
                    ),
                    ClientTOTPLoginChallengeModel(
                        client_user_id=user.id,
                        token_hash="9" * 64,
                        created_at=old - timedelta(hours=1),
                        expires_at=old,
                        attempt_count=0,
                        max_attempts=5,
                        invalidated_at=old,
                    ),
                    terminal_outbox,
                    pending_outbox,
                )
            )
            await session.commit()
            terminal_outbox_id = terminal_outbox.id
            pending_outbox_id = pending_outbox.id
            blocked_token_id = blocked_token.id

        async with session_factory() as session:
            repository = SQLAlchemyAuthRetentionRepository(session)
            counts = await repository.count_eligible(cutoff=cutoff)
            assert counts.as_dict() == {
                "auth_sessions": 1,
                "password_tokens": 1,
                "admin_totp_enrollments": 1,
                "admin_totp_challenges": 1,
                "client_totp_enrollments": 1,
                "client_totp_challenges": 1,
            }

        async with session_factory() as session:
            async with session.begin():
                first = await SQLAlchemyAuthRetentionRepository(session).prune_batch(
                    cutoff=cutoff,
                    batch_size=10,
                )
        assert first == counts
        async with session_factory() as session:
            async with session.begin():
                second = await SQLAlchemyAuthRetentionRepository(session).prune_batch(
                    cutoff=cutoff,
                    batch_size=10,
                )
        assert second.total == 0

        async with session_factory() as session:
            terminal = await session.get(EmailOutboxMessageModel, terminal_outbox_id)
            pending = await session.get(EmailOutboxMessageModel, pending_outbox_id)
            assert terminal is not None and terminal.password_token_id is None
            assert pending is not None and pending.password_token_id == blocked_token_id
            assert await session.get(AuthHubPasswordSetupTokenModel, blocked_token_id)
            assert await session.scalar(select(func.count()).select_from(AuthSessionModel)) == 1
    finally:
        await engine.dispose()


async def _assert_concurrent_retention(database_url: str) -> None:
    engine, session_factory = _factory(database_url)
    now = datetime.now(UTC)
    old = now - timedelta(days=40)
    cutoff = now - timedelta(days=30)
    try:
        async with session_factory() as session:
            session.add_all(
                AuthSessionModel(
                    contour=PortalContour.ADMIN_PANEL.value,
                    subject_id=uuid4(),
                    refresh_token_hash=f"{index:x}" * 64,
                    csrf_token_hash=f"{index + 8:x}" * 64,
                    token_version=1,
                    created_at=old - timedelta(days=1),
                    last_seen_at=old,
                    expires_at=old,
                    idle_expires_at=old,
                    revoked_at=old,
                    revocation_reason="logout",
                )
                for index in range(1, 6)
            )
            await session.commit()

        ready = asyncio.Event()
        started = 0
        start_lock = asyncio.Lock()

        async def prune_once():
            nonlocal started
            async with session_factory() as session:
                async with session.begin():
                    async with start_lock:
                        started += 1
                        if started == 2:
                            ready.set()
                    await ready.wait()
                    return await SQLAlchemyAuthRetentionRepository(
                        session
                    ).prune_batch(
                        cutoff=cutoff,
                        batch_size=2,
                    )

        first, second = await asyncio.gather(prune_once(), prune_once())
        assert first.auth_sessions == 2
        assert second.auth_sessions == 2
        assert first.total + second.total == 4

        async with session_factory() as session:
            remaining = await session.scalar(
                select(func.count()).select_from(AuthSessionModel)
            )
            assert remaining == 1
    finally:
        await engine.dispose()
