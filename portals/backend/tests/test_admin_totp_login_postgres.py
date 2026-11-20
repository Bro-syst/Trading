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
from app.common.api_errors import APIError
from app.infrastructure.audit.security_events import SecurityAuditEventWriter
from app.infrastructure.config.settings import Settings, get_settings
from app.infrastructure.db.models.auth_session import AuthSessionModel
from app.infrastructure.db.models.email_outbox import EmailOutboxMessageModel
from app.infrastructure.db.models.security_audit_event import SecurityAuditEventModel
from app.infrastructure.db.uow import SQLAlchemyUnitOfWork
from app.infrastructure.security.contours import PortalContour
from app.infrastructure.security.opaque_tokens import OpaqueTokenService
from app.infrastructure.security.password_hasher import ScryptPasswordHasher
from app.infrastructure.security.secret_protector import SecretProtector
from app.infrastructure.security.totp import StandardTOTPService
from app.modules.admin.application.service import AdminService, AdminTOTPRequired
from app.modules.admin.infrastructure.db.models import (
    AdminTOTPLoginChallengeModel,
    AdminUserModel,
)
from app.modules.admin.infrastructure.db.repository import SQLAlchemyAdminRepository
from app.modules.auth_hub.application.service import AuthHubService
from app.modules.auth_hub.infrastructure.db.models import (
    AuthHubAccountModel,
    AuthHubPasswordSetupTokenModel,
)
from app.modules.auth_hub.infrastructure.db.repository import SQLAlchemyAuthHubRepository

PROJECT_ROOT = Path(__file__).resolve().parents[1]
ORIGIN = "http://localhost:5173"
SECRET = "JBSWY3DPEHPK3PXP"


@pytest.fixture
def admin_totp_database_url(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    source_url = make_url(Settings().database_url)
    database_name = f"otc_admin_totp_{uuid4().hex}"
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
    assert database_name.startswith("otc_admin_totp_")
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
    assert database_name.startswith("otc_admin_totp_")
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


class FailingAuditWriter:
    async def write(self, _event):
        raise RuntimeError("audit path unavailable")


def _service(
    session: AsyncSession,
    settings: Settings,
    *,
    audit_writer=None,
) -> AdminService:
    return AdminService(
        settings=settings,
        repository=SQLAlchemyAdminRepository(session, settings=settings),
        unit_of_work=SQLAlchemyUnitOfWork(session),
        auth_hub_service=AuthHubService(
            settings=settings,
            repository=SQLAlchemyAuthHubRepository(session),
        ),
        audit_writer=audit_writer or SecurityAuditEventWriter(session),
    )


async def _seed_admin(
    session: AsyncSession,
    settings: Settings,
    *,
    email: str = "admin@example.test",
    password: str = "StrongPass1",
    totp_enabled: bool = True,
):
    admin_id = uuid4()
    now = datetime.now(UTC)
    session.add(
        AdminUserModel(
            id=admin_id,
            email=email,
            email_normalized=email.lower(),
            role="platform_admin",
            status="active",
            totp_secret=(
                SecretProtector(settings).protect(SECRET)
                if totp_enabled
                else None
            ),
            totp_enabled=totp_enabled,
            updated_at=now,
        )
    )
    session.add(
        AuthHubAccountModel(
            email=email,
            email_normalized=email.lower(),
            contour=PortalContour.ADMIN_PANEL.value,
            subject_id=admin_id,
            password_hash=ScryptPasswordHasher().hash(password),
            status="active",
            updated_at=now,
        )
    )
    await session.commit()
    return admin_id


def _code(settings: Settings) -> str:
    service = StandardTOTPService(settings=settings)
    now = datetime.now(UTC)
    return service._generate_code(
        secret=SECRET,
        counter=int(now.timestamp()) // service.period_seconds,
    )


def test_admin_totp_challenge_replacement_and_consume_are_atomic_in_postgres(
    admin_totp_database_url: str,
) -> None:
    asyncio.run(_assert_admin_totp_concurrency(admin_totp_database_url))


def test_admin_login_audit_failure_rolls_back_challenge_in_postgres(
    admin_totp_database_url: str,
) -> None:
    asyncio.run(_assert_admin_audit_rollback(admin_totp_database_url))


def test_admin_runtime_mutations_persist_complete_safe_audit_in_postgres(
    admin_totp_database_url: str,
) -> None:
    asyncio.run(_assert_admin_runtime_audit(admin_totp_database_url))


def test_admin_password_delivery_and_audit_failure_rollback_together(
    admin_totp_database_url: str,
) -> None:
    asyncio.run(_assert_admin_password_delivery_audit_rollback(admin_totp_database_url))


def test_admin_totp_migration_refuses_data_loss_on_downgrade(
    admin_totp_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asyncio.run(_seed_challenge_for_downgrade(admin_totp_database_url))
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    monkeypatch.setenv("OTC_DATABASE_URL", admin_totp_database_url)
    get_settings.cache_clear()

    with pytest.raises(
        RuntimeError,
        match="Cannot downgrade 0013_totp_secret_aead while TOTP secrets exist",
    ):
        command.downgrade(config, "0011_client_admin_idempotency")

    asyncio.run(_disable_admin_factor_keep_challenge(admin_totp_database_url))
    command.downgrade(config, "0012_admin_totp_challenge")

    with pytest.raises(
        RuntimeError,
        match=(
            "Cannot downgrade 0012_admin_totp_challenge while Admin TOTP "
            "login challenge data exists"
        ),
    ):
        command.downgrade(config, "0011_client_admin_idempotency")

    asyncio.run(_clear_admin_challenges(admin_totp_database_url))
    command.downgrade(config, "0011_client_admin_idempotency")
    assert asyncio.run(_revision(admin_totp_database_url)) == "0011_client_admin_idempotency"
    command.upgrade(config, "head")
    assert asyncio.run(_revision(admin_totp_database_url)) == "0016_trading_workspace"


async def _seed_challenge_for_downgrade(database_url: str) -> None:
    engine, session_factory = _factory(database_url)
    settings = Settings(database_url=database_url, cookie_secure=False)
    try:
        async with session_factory() as session:
            admin_id = await _seed_admin(session, settings)
            now = datetime.now(UTC)
            await SQLAlchemyAdminRepository(
                session,
                settings=settings,
            ).replace_totp_login_challenge(
                admin_id=admin_id,
                token_hash="a" * 64,
                expires_at=now + timedelta(minutes=5),
                max_attempts=3,
                now=now,
            )
            await session.commit()
    finally:
        await engine.dispose()


async def _clear_admin_challenges(database_url: str) -> None:
    engine = create_async_engine(database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await connection.execute(text("DELETE FROM admin_totp_login_challenges"))
    finally:
        await engine.dispose()


async def _disable_admin_factor_keep_challenge(database_url: str) -> None:
    engine = create_async_engine(database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await connection.execute(text("DELETE FROM admin_totp_enrollments"))
            await connection.execute(
                text("UPDATE admin_users SET totp_enabled=false, totp_secret=NULL")
            )
    finally:
        await engine.dispose()


async def _revision(database_url: str) -> str:
    engine = create_async_engine(database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            return await connection.scalar(
                text("SELECT version_num FROM alembic_version")
            )
    finally:
        await engine.dispose()


async def _assert_admin_totp_concurrency(database_url: str) -> None:
    engine, session_factory = _factory(database_url)
    settings = Settings(
        database_url=database_url,
        cookie_secure=False,
        admin_totp_login_challenge_max_attempts=3,
    )
    try:
        async with session_factory() as session:
            admin_id = await _seed_admin(session, settings)

        async def password_step() -> AdminTOTPRequired:
            async with session_factory() as session:
                result = await _service(session, settings).login(
                    email="admin@example.test",
                    password="StrongPass1",
                    origin=ORIGIN,
                    referer=None,
                    user_agent=None,
                    ip_address=None,
                )
                assert isinstance(result, AdminTOTPRequired)
                return result

        first, second = await asyncio.gather(password_step(), password_step())
        assert first.challenge_token != second.challenge_token

        async with session_factory() as session:
            rows = (
                await session.scalars(
                    select(AdminTOTPLoginChallengeModel).where(
                        AdminTOTPLoginChallengeModel.admin_id == admin_id
                    )
                )
            ).all()
            assert len(rows) == 2
            assert sum(row.invalidated_at is None for row in rows) == 1
            live = next(row for row in rows if row.invalidated_at is None)
            token_by_hash = {
                OpaqueTokenService().hash(first.challenge_token): first.challenge_token,
                OpaqueTokenService().hash(second.challenge_token): second.challenge_token,
            }
            live_token = token_by_hash[live.token_hash]
            assert first.challenge_token not in repr(rows)
            assert second.challenge_token not in repr(rows)
            assert await session.scalar(
                select(func.count())
                .select_from(AuthSessionModel)
                .where(AuthSessionModel.contour == PortalContour.ADMIN_PANEL.value)
            ) == 0
            challenge_audits = (
                await session.scalars(
                    select(SecurityAuditEventModel).where(
                        SecurityAuditEventModel.event_type
                        == "admin.auth.login_challenge_created"
                    )
                )
            ).all()
            assert len(challenge_audits) == 2
            assert all(row.subject_id == admin_id for row in challenge_audits)
            assert all(
                row.metadata_json["target_admin_id"] == str(admin_id)
                and row.metadata_json["result"] == "challenge_required"
                for row in challenge_audits
            )

        async def verify_once():
            async with session_factory() as session:
                try:
                    return await _service(session, settings).verify_totp_login_challenge(
                        challenge_token=live_token,
                        code=_code(settings),
                        origin=ORIGIN,
                        referer=None,
                        user_agent=None,
                        ip_address=None,
                    )
                except APIError as exc:
                    return exc.code

        outcomes = await asyncio.gather(verify_once(), verify_once())
        assert sum(not isinstance(item, str) for item in outcomes) == 1
        assert sum(item == "admin_login_challenge_consumed" for item in outcomes) == 1

        async with session_factory() as session:
            live = await session.scalar(
                select(AdminTOTPLoginChallengeModel).where(
                    AdminTOTPLoginChallengeModel.token_hash
                    == OpaqueTokenService().hash(live_token)
                )
            )
            assert live is not None and live.consumed_at is not None
            assert await session.scalar(
                select(func.count())
                .select_from(AuthSessionModel)
                .where(AuthSessionModel.contour == PortalContour.ADMIN_PANEL.value)
            ) == 1
            audits = (
                await session.scalars(
                    select(SecurityAuditEventModel).order_by(
                        SecurityAuditEventModel.created_at,
                        SecurityAuditEventModel.id,
                    )
                )
            ).all()
            assert [row.event_type for row in audits].count(
                "admin.auth.totp_login_succeeded"
            ) == 1
            rendered = repr(
                [(row.event_type, row.metadata_json) for row in audits]
            )
            assert first.challenge_token not in rendered
            assert second.challenge_token not in rendered
            assert _code(settings) not in rendered
    finally:
        await engine.dispose()


async def _assert_admin_audit_rollback(database_url: str) -> None:
    engine, session_factory = _factory(database_url)
    settings = Settings(database_url=database_url, cookie_secure=False)
    try:
        async with session_factory() as session:
            admin_id = await _seed_admin(session, settings)

        async with session_factory() as session:
            with pytest.raises(RuntimeError, match="audit path unavailable"):
                await _service(
                    session,
                    settings,
                    audit_writer=FailingAuditWriter(),
                ).login(
                    email="admin@example.test",
                    password="StrongPass1",
                    origin=ORIGIN,
                    referer=None,
                    user_agent="rollback-agent",
                    ip_address="127.0.0.1",
                )

        async with session_factory() as session:
            challenge_count = await session.scalar(
                select(func.count())
                .select_from(AdminTOTPLoginChallengeModel)
                .where(AdminTOTPLoginChallengeModel.admin_id == admin_id)
            )
            audit_count = await session.scalar(
                select(func.count()).select_from(SecurityAuditEventModel)
            )
            admin = await session.get(AdminUserModel, admin_id)
            assert challenge_count == 0
            assert audit_count == 0
            assert admin is not None and admin.last_login_at is None
    finally:
        await engine.dispose()


async def _assert_admin_runtime_audit(database_url: str) -> None:
    engine, session_factory = _factory(database_url)
    settings = Settings(database_url=database_url, cookie_secure=False)
    reset_token = "admin-runtime-reset-capability"
    replacement_password = "ReplacementStrongPass1"
    try:
        async with session_factory() as session:
            actor_id = await _seed_admin(
                session,
                settings,
                totp_enabled=False,
            )

        async with session_factory() as session:
            service = _service(session, settings)
            issued = await service.login(
                email="admin@example.test",
                password="StrongPass1",
                origin=ORIGIN,
                referer=None,
                user_agent="runtime-audit-agent",
                ip_address="127.0.0.1",
            )
            principal = await service.current_principal(issued.access_token)
            refreshed = await service.refresh(
                refresh_token=issued.refresh_token,
                user_agent="runtime-audit-agent",
                ip_address="127.0.0.1",
            )
            principal = await service.current_principal(refreshed.access_token)

        async with session_factory() as session:
            extra_session = AuthSessionModel(
                contour=PortalContour.ADMIN_PANEL.value,
                subject_id=actor_id,
                refresh_token_hash="1" * 64,
                csrf_token_hash="2" * 64,
                last_seen_at=datetime.now(UTC),
                expires_at=datetime.now(UTC) + timedelta(days=1),
                idle_expires_at=datetime.now(UTC) + timedelta(hours=1),
            )
            session.add(extra_session)
            await session.commit()
            extra_session_id = extra_session.id

        async with session_factory() as session:
            service = _service(session, settings)
            assert await service.revoke_session(principal, extra_session_id) == 1
            revoked_extra = await session.get(AuthSessionModel, extra_session_id)
            assert revoked_extra is not None
            assert revoked_extra.revocation_reason == "manual_revoke"
            await service.request_password_reset(
                email="admin@example.test",
                origin=ORIGIN,
                referer=None,
            )
            secret, enrollment = await service.begin_totp_enrollment(principal)
            assert await service.confirm_totp_enrollment(
                principal=principal,
                enrollment_id=enrollment.id,
                code=_code_for_secret(settings, secret),
            ) == "enabled"
            assert await service.disable_totp(
                principal=principal,
                code=_code_for_secret(settings, secret),
            ) == "disabled"
            target = await service.create_admin(
                principal=principal,
                email="target-admin@example.test",
                password="TargetStrongPass1",
                role="platform_admin",
            )

        async with session_factory() as session:
            session.add(
                AuthSessionModel(
                    contour=PortalContour.ADMIN_PANEL.value,
                    subject_id=target.id,
                    refresh_token_hash="3" * 64,
                    csrf_token_hash="4" * 64,
                    last_seen_at=datetime.now(UTC),
                    expires_at=datetime.now(UTC) + timedelta(days=1),
                    idle_expires_at=datetime.now(UTC) + timedelta(hours=1),
                )
            )
            await session.commit()

        async with session_factory() as session:
            service = _service(session, settings)
            blocked = await service.block_admin(
                principal=principal,
                admin_id=target.id,
            )
            assert blocked.status == "blocked"
            assert await service.logout_all(principal) >= 1

        async with session_factory() as session:
            generated = OpaqueTokenService()
            session.add(
                AuthHubPasswordSetupTokenModel(
                    token_hash=generated.hash(reset_token),
                    contour=PortalContour.ADMIN_PANEL.value,
                    purpose="reset",
                    subject_id=actor_id,
                    email="admin@example.test",
                    expires_at=datetime.now(UTC) + timedelta(minutes=5),
                )
            )
            await session.commit()

        async with session_factory() as session:
            revoked = await _service(session, settings).confirm_password_reset(
                token=reset_token,
                new_password=replacement_password,
                origin=ORIGIN,
                referer=None,
            )
            assert revoked == 0

        async with session_factory() as session:
            audits = (
                await session.scalars(
                    select(SecurityAuditEventModel).order_by(
                        SecurityAuditEventModel.created_at,
                        SecurityAuditEventModel.id,
                    )
                )
            ).all()
            event_types = [row.event_type for row in audits]
            assert event_types == [
                "admin.auth.login_succeeded",
                "admin.auth.session_refreshed",
                "admin.auth.session_revoked",
                "admin.auth.password_reset_enqueued",
                "admin.auth.totp_enrollment_started",
                "admin.auth.totp_enabled",
                "admin.auth.totp_disabled",
                "admin.platform_admin.created",
                "admin.platform_admin.blocked",
                "admin.auth.logout_all",
                "admin.auth.password_reset_completed",
            ]
            by_type = {row.event_type: row for row in audits}
            assert by_type["admin.platform_admin.created"].subject_id == actor_id
            assert (
                by_type["admin.platform_admin.created"].metadata_json[
                    "target_admin_id"
                ]
                == str(target.id)
            )
            assert (
                by_type["admin.platform_admin.blocked"].metadata_json[
                    "previous_status"
                ]
                == "active"
            )
            assert (
                by_type["admin.platform_admin.blocked"].metadata_json[
                    "revoked_sessions"
                ]
                == 1
            )
            assert all(
                row.metadata_json["result"]
                in {"succeeded", "accepted", "started"}
                for row in audits
            )
            rendered = repr(
                [(row.event_type, row.metadata_json) for row in audits]
            )
            for secret_value in (
                "StrongPass1",
                "TargetStrongPass1",
                replacement_password,
                reset_token,
                secret,
                _code_for_secret(settings, secret),
            ):
                assert secret_value not in rendered
            assert "password" not in repr(
                [row.metadata_json for row in audits]
            ).lower()
    finally:
        await engine.dispose()


async def _assert_admin_password_delivery_audit_rollback(database_url: str) -> None:
    engine, session_factory = _factory(database_url)
    settings = Settings(database_url=database_url, cookie_secure=False)
    try:
        async with session_factory() as session:
            await _seed_admin(session, settings, totp_enabled=False)

        async with session_factory() as session:
            with pytest.raises(RuntimeError, match="audit path unavailable"):
                await _service(
                    session,
                    settings,
                    audit_writer=FailingAuditWriter(),
                ).request_password_reset(
                    email="admin@example.test",
                    origin=ORIGIN,
                    referer=None,
                )

        async with session_factory() as session:
            token_count = await session.scalar(
                select(func.count()).select_from(AuthHubPasswordSetupTokenModel)
            )
            outbox_count = await session.scalar(
                select(func.count()).select_from(EmailOutboxMessageModel)
            )
            audit_count = await session.scalar(
                select(func.count()).select_from(SecurityAuditEventModel)
            )
            assert (token_count, outbox_count, audit_count) == (0, 0, 0)
    finally:
        await engine.dispose()


def _code_for_secret(settings: Settings, secret: str) -> str:
    service = StandardTOTPService(settings=settings)
    now = datetime.now(UTC)
    return service._generate_code(
        secret=secret,
        counter=int(now.timestamp()) // service.period_seconds,
    )
