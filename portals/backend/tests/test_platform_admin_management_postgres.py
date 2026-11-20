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
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from alembic import command
from app.infrastructure.audit.security_events import SecurityAuditEventWriter
from app.infrastructure.config.settings import Settings, get_settings
from app.infrastructure.db.models.auth_session import AuthSessionModel
from app.infrastructure.db.models.security_audit_event import SecurityAuditEventModel
from app.infrastructure.db.uow import SQLAlchemyUnitOfWork
from app.infrastructure.security.contours import PortalContour
from app.infrastructure.security.secret_protector import SecretProtector
from app.modules.admin.application.management_dto import (
    CreatePlatformAdminCommand,
    OperatorContext,
    ReplacePlatformAdminPasswordCommand,
)
from app.modules.admin.application.management_service import (
    PlatformAdminManagementService,
)
from app.modules.admin.infrastructure.db.models import (
    AdminTOTPEnrollmentModel,
    AdminTOTPLoginChallengeModel,
    AdminUserModel,
)
from app.modules.admin.infrastructure.db.repository import SQLAlchemyAdminRepository
from app.modules.auth_hub.infrastructure.db.models import AuthHubAccountModel

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PASSWORD = "PostgresStrongPass1"
REPLACEMENT_PASSWORD = "PostgresReplacementPass1"
CONTEXT = OperatorContext(
    environment="test",
    correlation_id="postgres-cli-correlation",
    actor_ref="operator:postgres-suite",
)


@pytest.fixture
def platform_admin_cli_database_url(
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[str]:
    source_url = make_url(Settings().database_url)
    database_name = f"otc_admin_cli_{uuid4().hex}"
    maintenance_url = source_url.set(database="postgres")
    asyncio.run(_create_database(maintenance_url, database_name))
    database_url = source_url.set(database=database_name).render_as_string(
        hide_password=False
    )
    monkeypatch.setenv("OTC_DATABASE_URL", database_url)
    get_settings.cache_clear()
    command.upgrade(Config(str(PROJECT_ROOT / "alembic.ini")), "head")
    try:
        yield database_url
    finally:
        get_settings.cache_clear()
        asyncio.run(_drop_database(maintenance_url, database_name))


async def _create_database(maintenance_url: URL, database_name: str) -> None:
    assert database_name.startswith("otc_admin_cli_")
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
    assert database_name.startswith("otc_admin_cli_")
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


class FastHasher:
    def hash(self, value: str) -> str:
        return f"test-scrypt-digest-{len(value)}"


class FailingAuditWriter:
    async def write(self, _event):
        raise RuntimeError("audit path unavailable")


def _service(
    session: AsyncSession,
    settings: Settings,
    *,
    audit_writer=None,
) -> PlatformAdminManagementService:
    return PlatformAdminManagementService(
        repository=SQLAlchemyAdminRepository(session, settings=settings),
        unit_of_work=SQLAlchemyUnitOfWork(session),
        audit_writer=audit_writer or SecurityAuditEventWriter(session),
        password_hasher=FastHasher(),
    )


def test_platform_admin_management_persists_aggregate_and_audit_atomically(
    platform_admin_cli_database_url: str,
) -> None:
    asyncio.run(
        _assert_management_lifecycle(platform_admin_cli_database_url)
    )


async def _assert_management_lifecycle(database_url: str) -> None:
    settings = Settings(app_env="test", database_url=database_url)
    engine, factory = _factory(database_url)
    try:
        async with factory() as session:
            service = _service(session, settings)
            admin = await service.create_admin(
                CreatePlatformAdminCommand(
                    email="Admin@Example.test",
                    password=PASSWORD,
                    role="platform_admin",
                    context=CONTEXT,
                )
            )

        async with factory() as session:
            admin_model = await session.get(AdminUserModel, admin.id)
            auth_model = await session.scalar(
                select(AuthHubAccountModel).where(
                    AuthHubAccountModel.subject_id == admin.id,
                    AuthHubAccountModel.contour == PortalContour.ADMIN_PANEL.value,
                )
            )
            assert admin_model is not None and admin_model.status == "active"
            assert auth_model is not None and auth_model.status == "active"
            assert auth_model.password_hash == f"test-scrypt-digest-{len(PASSWORD)}"
            audit = await session.scalar(
                select(SecurityAuditEventModel).where(
                    SecurityAuditEventModel.event_type
                    == "operator.platform_admin.created"
                )
            )
            assert audit is not None
            assert audit.subject_id is None
            assert audit.metadata_json["actor_ref"] == CONTEXT.actor_ref
            assert audit.metadata_json["target_admin_id"] == str(admin.id)
            assert audit.metadata_json["result"] == "succeeded"
            assert audit.metadata_json["correlation_id"] == CONTEXT.correlation_id
            assert PASSWORD not in str(audit.metadata_json)
            assert "password" not in str(audit.metadata_json).lower()

        async with factory() as session:
            now = datetime.now(UTC)
            session.add(
                AuthSessionModel(
                    contour=PortalContour.ADMIN_PANEL.value,
                    subject_id=admin.id,
                    refresh_token_hash="a" * 64,
                    csrf_token_hash="b" * 64,
                    last_seen_at=now,
                    expires_at=now + timedelta(days=1),
                    idle_expires_at=now + timedelta(hours=1),
                )
            )
            session.add(
                AdminTOTPLoginChallengeModel(
                    admin_id=admin.id,
                    token_hash="c" * 64,
                    expires_at=now + timedelta(minutes=5),
                    max_attempts=5,
                )
            )
            await session.commit()

        async with factory() as session:
            replacement = await _service(session, settings).replace_password(
                ReplacePlatformAdminPasswordCommand(
                    email="admin@example.test",
                    password=REPLACEMENT_PASSWORD,
                    context=CONTEXT,
                )
            )
            assert replacement.revoked_sessions == 1

        async with factory() as session:
            auth_model = await session.scalar(
                select(AuthHubAccountModel).where(
                    AuthHubAccountModel.subject_id == admin.id,
                    AuthHubAccountModel.contour == PortalContour.ADMIN_PANEL.value,
                )
            )
            active_sessions = await session.scalar(
                select(func.count())
                .select_from(AuthSessionModel)
                .where(
                    AuthSessionModel.subject_id == admin.id,
                    AuthSessionModel.revoked_at.is_(None),
                )
            )
            active_challenges = await session.scalar(
                select(func.count())
                .select_from(AdminTOTPLoginChallengeModel)
                .where(
                    AdminTOTPLoginChallengeModel.admin_id == admin.id,
                    AdminTOTPLoginChallengeModel.invalidated_at.is_(None),
                    AdminTOTPLoginChallengeModel.consumed_at.is_(None),
                )
            )
            assert auth_model is not None
            assert auth_model.password_hash == (
                f"test-scrypt-digest-{len(REPLACEMENT_PASSWORD)}"
            )
            assert active_sessions == 0
            assert active_challenges == 0

        async with factory() as session:
            now = datetime.now(UTC)
            admin_model = await session.get(AdminUserModel, admin.id)
            assert admin_model is not None
            admin_model.totp_enabled = True
            admin_model.totp_secret = SecretProtector(settings).protect(
                "JBSWY3DPEHPK3PXP"
            )
            session.add(
                AdminTOTPEnrollmentModel(
                    admin_id=admin.id,
                    secret=SecretProtector(settings).protect(
                        "JBSWY3DPEHPK3PXP"
                    )
                    or "",
                    expires_at=now + timedelta(minutes=5),
                )
            )
            session.add(
                AdminTOTPLoginChallengeModel(
                    admin_id=admin.id,
                    token_hash="d" * 64,
                    expires_at=now + timedelta(minutes=5),
                    max_attempts=5,
                )
            )
            session.add(
                AuthSessionModel(
                    contour=PortalContour.ADMIN_PANEL.value,
                    subject_id=admin.id,
                    refresh_token_hash="e" * 64,
                    csrf_token_hash="f" * 64,
                    last_seen_at=now,
                    expires_at=now + timedelta(days=1),
                    idle_expires_at=now + timedelta(hours=1),
                )
            )
            await session.commit()

        async with factory() as session:
            reset = await _service(session, settings).reset_totp(
                email="admin@example.test",
                context=CONTEXT,
            )
            assert reset.removed_enrollments == 1
            assert reset.invalidated_challenges == 1
            assert reset.revoked_sessions == 1

        async with factory() as session:
            admin_model = await session.get(AdminUserModel, admin.id)
            enrollments = await session.scalar(
                select(func.count())
                .select_from(AdminTOTPEnrollmentModel)
                .where(AdminTOTPEnrollmentModel.admin_id == admin.id)
            )
            assert admin_model is not None
            assert admin_model.totp_enabled is False
            assert admin_model.totp_secret is None
            assert enrollments == 0

        async with factory() as session:
            blocked = await _service(session, settings).transition_status(
                email="admin@example.test",
                action="block",
                context=CONTEXT,
            )
            assert blocked.admin.status == "blocked"
        async with factory() as session:
            unblocked = await _service(session, settings).transition_status(
                email="admin@example.test",
                action="unblock",
                context=CONTEXT,
            )
            assert unblocked.admin.status == "active"
        async with factory() as session:
            revoked = await _service(session, settings).revoke_sessions(
                email="admin@example.test",
                context=CONTEXT,
            )
            assert revoked.revoked_sessions == 0
        async with factory() as session:
            archived = await _service(session, settings).transition_status(
                email="admin@example.test",
                action="archive",
                context=CONTEXT,
            )
            assert archived.admin.status == "archived"

        async with factory() as session:
            admin_model = await session.get(AdminUserModel, admin.id)
            auth_model = await session.scalar(
                select(AuthHubAccountModel).where(
                    AuthHubAccountModel.subject_id == admin.id,
                    AuthHubAccountModel.contour == PortalContour.ADMIN_PANEL.value,
                )
            )
            audit_count = await session.scalar(
                select(func.count())
                .select_from(SecurityAuditEventModel)
                .where(
                    SecurityAuditEventModel.metadata_json["target_admin_id"].as_string()
                    == str(admin.id)
                )
            )
            all_metadata = (
                await session.scalars(
                    select(SecurityAuditEventModel.metadata_json).where(
                        SecurityAuditEventModel.metadata_json[
                            "target_admin_id"
                        ].as_string()
                        == str(admin.id)
                    )
                )
            ).all()
            assert admin_model is not None and admin_model.status == "archived"
            assert auth_model is not None and auth_model.status == "inactive"
            assert audit_count == 7
            rendered_audit = str(all_metadata)
            assert PASSWORD not in rendered_audit
            assert REPLACEMENT_PASSWORD not in rendered_audit
            assert "password" not in rendered_audit.lower()
    finally:
        await engine.dispose()


def test_platform_admin_audit_failure_rolls_back_admin_and_auth_identity(
    platform_admin_cli_database_url: str,
) -> None:
    asyncio.run(
        _assert_audit_failure_rolls_back(platform_admin_cli_database_url)
    )


async def _assert_audit_failure_rolls_back(database_url: str) -> None:
    settings = Settings(app_env="test", database_url=database_url)
    engine, factory = _factory(database_url)
    try:
        async with factory() as session:
            with pytest.raises(RuntimeError, match="audit path unavailable"):
                await _service(
                    session,
                    settings,
                    audit_writer=FailingAuditWriter(),
                ).create_admin(
                    CreatePlatformAdminCommand(
                        email="rollback@example.test",
                        password=PASSWORD,
                        role="platform_admin",
                        context=CONTEXT,
                    )
                )

        async with factory() as session:
            admin_count = await session.scalar(
                select(func.count()).select_from(AdminUserModel)
            )
            auth_count = await session.scalar(
                select(func.count()).select_from(AuthHubAccountModel)
            )
            audit_count = await session.scalar(
                select(func.count()).select_from(SecurityAuditEventModel)
            )
            assert (admin_count, auth_count, audit_count) == (0, 0, 0)
    finally:
        await engine.dispose()
