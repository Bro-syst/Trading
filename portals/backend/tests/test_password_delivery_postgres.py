from __future__ import annotations

import asyncio
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from alembic.config import Config
from sqlalchemy import select, text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

from alembic import command
from app.infrastructure.config.settings import Settings, get_settings
from app.infrastructure.db.models.email_outbox import EmailOutboxMessageModel
from app.infrastructure.db.models.security_audit_event import SecurityAuditEventModel
from app.infrastructure.email.capability_protector import (
    PasswordDeliveryCapabilityProtector,
)
from app.infrastructure.email.repository import SQLAlchemyEmailDeliveryRepository
from app.infrastructure.email.runner import PasswordDeliveryRunner
from app.infrastructure.security.contours import PortalContour
from app.infrastructure.security.opaque_tokens import OpaqueTokenService
from app.modules.auth_hub.infrastructure.db.models import (
    AuthHubPasswordSetupTokenModel,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DELIVERY_KEY = "postgres-password-delivery-key-0123456789abcdef"


@pytest.fixture
def password_delivery_database_url() -> Iterator[str]:
    source_url = make_url(Settings().database_url)
    database_name = f"otc_pd_{uuid4().hex}"
    maintenance_url = source_url.set(database="postgres")
    asyncio.run(_create_database(maintenance_url, database_name))
    try:
        yield source_url.set(database=database_name).render_as_string(hide_password=False)
    finally:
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
    assert database_name.startswith("otc_pd_")
    engine = create_async_engine(maintenance_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            connection = await connection.execution_options(isolation_level="AUTOCOMMIT")
            await connection.execute(text(f'CREATE DATABASE "{database_name}"'))
    finally:
        await engine.dispose()


async def _drop_database(maintenance_url: URL, database_name: str) -> None:
    assert database_name.startswith("otc_pd_")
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


def test_0014_migrates_legacy_rows_enforces_invariants_and_guards_downgrade(
    password_delivery_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = _alembic_config(password_delivery_database_url, monkeypatch)
    command.upgrade(config, "0013_totp_secret_aead")
    token_id = uuid4()
    legacy_outbox_id = uuid4()
    asyncio.run(
        _insert_legacy_delivery(
            password_delivery_database_url,
            token_id=token_id,
            outbox_id=legacy_outbox_id,
        )
    )

    command.upgrade(config, "head")
    migrated = asyncio.run(
        _read_migrated_rows(
            password_delivery_database_url,
            token_id=token_id,
            outbox_id=legacy_outbox_id,
        )
    )
    assert migrated == {
        "purpose": "reset",
        "status": "dead_letter",
        "last_error_code": "LEGACY_CAPABILITY_UNAVAILABLE",
        "dead_lettered": True,
        "revision": "0016_trading_workspace",
    }

    protected_outbox_id = asyncio.run(
        _assert_database_delivery_constraints(
            password_delivery_database_url,
            token_id=token_id,
        )
    )
    assert protected_outbox_id != legacy_outbox_id

    with pytest.raises(
        RuntimeError,
        match="Cannot downgrade 0014_password_delivery while protected deliveries exist",
    ):
        command.downgrade(config, "0013_totp_secret_aead")
    assert asyncio.run(_current_revision(password_delivery_database_url)) == (
        "0016_trading_workspace"
    )


async def _insert_legacy_delivery(
    database_url: str,
    *,
    token_id: UUID,
    outbox_id: UUID,
) -> None:
    engine = create_async_engine(database_url, poolclass=NullPool)
    now = datetime.now(UTC)
    try:
        async with engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO auth_hub_password_setup_tokens "
                    "(id, token_hash, contour, subject_id, email, expires_at) "
                    "VALUES (:id, :token_hash, 'client_panel', :subject_id, "
                    "'legacy@example.test', :expires_at)"
                ),
                {
                    "id": token_id,
                    "token_hash": "1" * 64,
                    "subject_id": uuid4(),
                    "expires_at": now + timedelta(hours=1),
                },
            )
            await connection.execute(
                text(
                    "INSERT INTO email_outbox_messages "
                    "(id, recipient_email, subject, template_context, status, "
                    "dispatch_attempts, next_attempt_at) VALUES "
                    "(:id, 'legacy@example.test', 'Legacy reset', CAST('{}' AS json), "
                    "'pending', 0, :next_attempt_at)"
                ),
                {"id": outbox_id, "next_attempt_at": now},
            )
    finally:
        await engine.dispose()


async def _read_migrated_rows(
    database_url: str,
    *,
    token_id: UUID,
    outbox_id: UUID,
) -> dict[str, object]:
    engine = create_async_engine(database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            token_purpose = await connection.scalar(
                text(
                    "SELECT purpose FROM auth_hub_password_setup_tokens WHERE id = :id"
                ),
                {"id": token_id},
            )
            row = (
                await connection.execute(
                    text(
                        "SELECT status, last_error_code, dead_lettered_at "
                        "FROM email_outbox_messages WHERE id = :id"
                    ),
                    {"id": outbox_id},
                )
            ).mappings().one()
            revision = await connection.scalar(text("SELECT version_num FROM alembic_version"))
        return {
            "purpose": token_purpose,
            "status": row["status"],
            "last_error_code": row["last_error_code"],
            "dead_lettered": row["dead_lettered_at"] is not None,
            "revision": revision,
        }
    finally:
        await engine.dispose()


async def _assert_database_delivery_constraints(
    database_url: str,
    *,
    token_id: UUID,
) -> UUID:
    engine = create_async_engine(database_url, poolclass=NullPool)
    protected_outbox_id = uuid4()
    try:
        async with engine.connect() as connection:
            transaction = await connection.begin()
            with pytest.raises(IntegrityError):
                await connection.execute(
                    text(
                        "INSERT INTO email_outbox_messages "
                        "(id, recipient_email, subject, template_context, status, "
                        "dispatch_attempts, next_attempt_at) VALUES "
                        "(:id, 'invalid@example.test', 'Invalid', CAST('{}' AS json), "
                        "'pending', 0, CURRENT_TIMESTAMP)"
                    ),
                    {"id": uuid4()},
                )
            await transaction.rollback()

        async with engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO email_outbox_messages "
                    "(id, recipient_email, subject, template_key, template_context, "
                    "status, dispatch_attempts, next_attempt_at, password_token_id, "
                    "contour, purpose, protected_capability) VALUES "
                    "(:id, 'legacy@example.test', 'Reset', 'client_password_reset', "
                    "CAST('{}' AS json), 'pending', 0, CURRENT_TIMESTAMP, :token_id, "
                    "'client_panel', 'reset', 'pd1:0000000000000000:AA')"
                ),
                {"id": protected_outbox_id, "token_id": token_id},
            )

        async with engine.connect() as connection:
            transaction = await connection.begin()
            with pytest.raises(IntegrityError):
                await connection.execute(
                    text(
                        "UPDATE email_outbox_messages SET claim_token = :claim_token "
                        "WHERE id = :id"
                    ),
                    {"claim_token": uuid4(), "id": protected_outbox_id},
                )
            await transaction.rollback()
        return protected_outbox_id
    finally:
        await engine.dispose()


async def _current_revision(database_url: str) -> str:
    engine = create_async_engine(database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            return await connection.scalar(text("SELECT version_num FROM alembic_version"))
    finally:
        await engine.dispose()


def test_repository_claims_once_retries_bounded_and_terminalizes_invalid_tokens(
    password_delivery_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = _alembic_config(password_delivery_database_url, monkeypatch)
    command.upgrade(config, "head")
    asyncio.run(_assert_repository_lifecycle(password_delivery_database_url))


async def _assert_repository_lifecycle(database_url: str) -> None:
    settings = Settings(
        database_url=database_url,
        cookie_secure=False,
        password_delivery_wrap_key=DELIVERY_KEY,
    )
    engine = create_async_engine(database_url, poolclass=NullPool)
    session_factory = async_sessionmaker(
        engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )
    try:
        outbox_id, _raw_token = await _enqueue_delivery(
            session_factory,
            settings=settings,
            contour=PortalContour.CLIENT_PANEL,
            purpose="reset",
            email="claim@example.test",
        )

        async def claim(worker_id: str):
            async with session_factory() as session, session.begin():
                return await SQLAlchemyEmailDeliveryRepository(session).claim_batch(
                    worker_id=worker_id,
                    batch_size=1,
                    lease_seconds=60,
                )

        first_results = await asyncio.gather(claim("worker-a"), claim("worker-b"))
        claims = [item for batch in first_results for item in batch]
        assert len(claims) == 1
        assert claims[0].outbox_id == outbox_id
        assert claims[0].dispatch_attempts == 1

        async with session_factory() as session, session.begin():
            status = await SQLAlchemyEmailDeliveryRepository(session).mark_failed(
                claims[0],
                error_code="provider secret\nmarker",
                retryable=True,
                max_attempts=2,
                retry_after_seconds=1,
            )
        assert status == "retry"
        async with session_factory() as session, session.begin():
            model = await session.get(EmailOutboxMessageModel, outbox_id)
            assert model is not None
            assert model.last_error_code == "DELIVERY_FAILED"
            assert model.claim_token is None
            model.next_attempt_at = datetime.now(UTC) - timedelta(seconds=1)

        second_claims = await claim("worker-c")
        assert len(second_claims) == 1
        assert second_claims[0].dispatch_attempts == 2
        async with session_factory() as session, session.begin():
            status = await SQLAlchemyEmailDeliveryRepository(session).mark_failed(
                second_claims[0],
                error_code="PROVIDER_TIMEOUT",
                retryable=True,
                max_attempts=2,
                retry_after_seconds=1,
            )
        assert status == "dead_letter"

        invalid_ids = []
        for purpose, expires_at, email in (
            ("reset", datetime.now(UTC) - timedelta(seconds=1), "expired@example.test"),
            ("setup", datetime.now(UTC) + timedelta(minutes=5), "mismatch@example.test"),
        ):
            invalid_id, _ = await _enqueue_delivery(
                session_factory,
                settings=settings,
                contour=PortalContour.CLIENT_PANEL,
                purpose="reset",
                token_purpose=purpose,
                email=email,
                expires_at=expires_at,
            )
            invalid_ids.append(invalid_id)
        assert await claim("worker-d") == []

        async with session_factory() as session:
            terminal = [
                await session.get(EmailOutboxMessageModel, invalid_id)
                for invalid_id in invalid_ids
            ]
            completed = await session.get(EmailOutboxMessageModel, outbox_id)
        assert all(model is not None for model in terminal)
        assert all(model.status == "dead_letter" for model in terminal if model)
        assert all(model.last_error_code == "TOKEN_UNAVAILABLE" for model in terminal if model)
        assert completed is not None and completed.status == "dead_letter"
        assert completed.dead_lettered_at is not None
        assert completed.claim_token is None
        assert completed.claimed_by is None
        assert completed.claimed_at is None
        assert completed.claim_until is None
    finally:
        await engine.dispose()


async def _enqueue_delivery(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    settings: Settings,
    contour: PortalContour,
    purpose: str,
    email: str,
    token_purpose: str | None = None,
    expires_at: datetime | None = None,
) -> tuple[UUID, str]:
    token = OpaqueTokenService().generate()
    token_id = uuid4()
    outbox_id = uuid4()
    template_key = f"{contour.value}_{purpose}"
    protected = PasswordDeliveryCapabilityProtector(settings).protect(
        token=token.raw,
        recipient_email=email,
        outbox_id=outbox_id,
        token_id=token_id,
        contour=contour,
        purpose=purpose,
        template_key=template_key,
    )
    async with session_factory() as session, session.begin():
        session.add(
            AuthHubPasswordSetupTokenModel(
                id=token_id,
                token_hash=token.token_hash,
                contour=contour.value,
                purpose=token_purpose or purpose,
                subject_id=uuid4(),
                email=email,
                expires_at=expires_at or datetime.now(UTC) + timedelta(minutes=5),
            )
        )
        await session.flush()
        session.add(
            EmailOutboxMessageModel(
                id=outbox_id,
                recipient_email=email,
                subject="Password action",
                body_text=None,
                template_key=template_key,
                template_context={"purpose": purpose},
                status="pending",
                dispatch_attempts=0,
                next_attempt_at=datetime.now(UTC),
                password_token_id=token_id,
                contour=contour.value,
                purpose=purpose,
                protected_capability=protected,
            )
        )
    return outbox_id, token.raw


class _CapturingProvider:
    def __init__(self) -> None:
        self.messages = []

    async def send(self, message) -> None:
        self.messages.append(message)


def test_runner_delivers_both_contours_and_persists_only_safe_results(
    password_delivery_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = _alembic_config(password_delivery_database_url, monkeypatch)
    command.upgrade(config, "head")
    asyncio.run(_assert_runner_delivery(password_delivery_database_url))


async def _assert_runner_delivery(database_url: str) -> None:
    settings = Settings(
        database_url=database_url,
        cookie_secure=False,
        password_delivery_wrap_key=DELIVERY_KEY,
        email_delivery_batch_size=10,
    )
    engine = create_async_engine(database_url, poolclass=NullPool)
    session_factory = async_sessionmaker(
        engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )
    provider = _CapturingProvider()
    try:
        records = []
        for contour, email in (
            (PortalContour.ADMIN_PANEL, "admin-delivery@example.test"),
            (PortalContour.CLIENT_PANEL, "client-delivery@example.test"),
        ):
            records.append(
                await _enqueue_delivery(
                    session_factory,
                    settings=settings,
                    contour=contour,
                    purpose="reset",
                    email=email,
                )
            )

        result = await PasswordDeliveryRunner(
            settings=settings,
            session_factory=session_factory,
            provider=provider,
            worker_id="integration-worker",
        ).run_once()
        assert (result.claimed, result.sent, result.retried, result.dead_lettered) == (
            2,
            2,
            0,
            0,
        )
        assert len(provider.messages) == 2
        bodies = "\n".join(message.body_text for message in provider.messages)
        assert "http://localhost:5173/password-reset/confirm#reset_token=" in bodies
        assert "http://localhost:5174/password/reset/confirm#reset_token=" in bodies
        for _outbox_id, raw_token in records:
            assert raw_token in bodies

        async with session_factory() as session:
            outbox_rows = (
                await session.scalars(
                    select(EmailOutboxMessageModel).order_by(
                        EmailOutboxMessageModel.recipient_email
                    )
                )
            ).all()
            audit_rows = (
                await session.scalars(
                    select(SecurityAuditEventModel).where(
                        SecurityAuditEventModel.event_type == "password_delivery.sent"
                    )
                )
            ).all()
        assert len(outbox_rows) == len(audit_rows) == 2
        assert all(row.status == "sent" for row in outbox_rows)
        assert all(row.sent_at is not None for row in outbox_rows)
        stored = repr(
            [
                (
                    row.recipient_email,
                    row.body_text,
                    row.template_context,
                    row.protected_capability,
                    row.last_error,
                    row.last_error_code,
                )
                for row in outbox_rows
            ]
            + [(row.event_type, row.metadata_json) for row in audit_rows]
        )
        for _outbox_id, raw_token in records:
            assert raw_token not in stored
    finally:
        await engine.dispose()
